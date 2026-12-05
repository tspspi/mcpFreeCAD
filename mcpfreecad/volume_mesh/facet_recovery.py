"""Recover a sampled CAD boundary on a bounded ambient tetrahedral mesh."""

from array import array
from math import dist, fsum, isclose

from .ambient_delaunay import tetrahedralize
from .cad_surface import CadSurface, _validate_surface
from .sweep import (
    Limits, MeshBudgetError, MeshError, TET_EDGES, TET_FACES, _edge, _face_key, _jacobian, _point, _subdivision,
)
from .tetra_flips import _boundary, _closed_link, _geometry


_MAX_CROSSING_RING = 12
_MAX_LOCAL_SPLITS = 6
_MAX_AMBIENT_REBUILDS = 2


class FacetRecoveryError(MeshError):
    """Some sampled segments or facets could not be recovered."""


def _missing_constraints(surface, ambient, limits):
    count = sum(map(len, surface.faces.values())) // 3
    nodes, cells = len(surface.points)//3, len(ambient)//4
    node_bits = (nodes-1).bit_length()
    node_mask = (1 << node_bits)-1
    facet_storage = count*176
    limits.check(nodes, cells, facet_storage)
    facets = {_face_key(indices[offset:offset+3], node_bits)
              for indices in surface.faces.values() for offset in range(0, len(indices), 3)}
    for offset in range(0, len(ambient), 4):
        cell = ambient[offset:offset+4]
        for i, j, k in TET_FACES:
            facets.discard(_face_key((cell[i], cell[j], cell[k]), node_bits))
        if not facets:
            return set(), set()

    # Every edge on a recovered triangle is present. Inspect edges only on
    # the missing triangles, and decode only the remaining constraints.
    limits.check(nodes, cells, facet_storage+240*len(facets))
    missing_faces = {(key >> (2*node_bits), (key >> node_bits) & node_mask, key & node_mask)
                     for key in facets}
    del facets
    limits.check(nodes, cells, 850*len(missing_faces))
    segments = {edge for face in missing_faces for edge in _triangle_edges(face)}
    for offset in range(0, len(ambient), 4):
        cell = ambient[offset:offset+4]
        for i, j in TET_EDGES:
            segments.discard(_edge(cell[i], cell[j]))
        if not segments:
            break
    return segments, missing_faces


def _triangle_edges(triangle):
    a, b, c = triangle
    return (_edge(a, b), _edge(b, c), _edge(c, a))


def _opposite_edges(tet):
    a, b, c, d = tet
    for left, right in ((_edge(a, b), _edge(c, d)), (_edge(a, c), _edge(b, d)),
                        (_edge(a, d), _edge(b, c))):
        yield left, right
        yield right, left


def _triangulate_ring(loop):
    if len(loop) < 3:
        yield ()
        return
    for middle in range(1, len(loop)-1):
        triangle = loop[0], loop[middle], loop[-1]
        for left in _triangulate_ring(loop[:middle+1]):
            for right in _triangulate_ring(loop[middle:]):
                yield (triangle, *left, *right)


def _ring_replacements(loop, poles, segments, facets, fits_size):
    u, v = poles
    perimeter = {_edge(a, b) for a, b in zip(loop, (*loop[1:], loop[0]))}
    for triangles in _triangulate_ring(loop):
        diagonals = {edge for tri in triangles for edge in _triangle_edges(tri)} - perimeter
        if not all(map(fits_size, diagonals)):
            continue
        faces = {tuple(sorted(tri)) for tri in triangles}
        faces.update(tuple(sorted((pole, a, b))) for pole in poles for a, b in diagonals)
        recovered = len(segments & diagonals) + len(facets & faces)
        if recovered:
            yield recovered, tuple(tet for a, b, c in triangles
                                   for tet in ((u, a, b, c), (v, a, c, b)))


def _ring_flips(ambient, segments, facets, protected, fits_size, growth):
    rims = {edge for facet in facets for edge in _triangle_edges(facet)}
    endpoints = {node for edge in segments for node in edge}
    rings = {}
    for i in range(0, len(ambient), 4):
        for edge, rim in _opposite_edges(ambient[i:i+4]):
            if edge not in protected and (rim in rims or rim[0] in endpoints or rim[1] in endpoints):
                rings.setdefault(edge, [])
    largest_ring = min(6, 4+growth)
    for i in range(0, len(ambient), 4):
        for edge, rim in _opposite_edges(ambient[i:i+4]):
            owners = rings.get(edge)
            if owners is not None and len(owners) <= largest_ring:
                owners.append((i, rim))
    for poles, owners in rings.items():
        if not 3 <= len(owners) <= largest_ring:
            continue
        loop = _closed_link(owners)
        if not loop:
            continue
        old = [i for i, _ in owners]
        trials = _ring_replacements(loop, poles, segments, facets, fits_size)
        for _, new in sorted(trials, key=lambda trial: trial[0], reverse=True):
            yield old, new


def _segment_flips(ambient, segments, protected):
    endpoints = {node for edge in segments for node in edge}
    owners = {}
    for offset in range(0, len(ambient), 4):
        cell = ambient[offset:offset+4]
        for i, pole in enumerate(cell):
            if pole not in endpoints:
                continue
            face = tuple(sorted(cell[:i] + cell[i+1:]))
            if face in protected:
                continue
            other = owners.pop(face, None)
            if other is None:
                owners[face] = (offset, pole)
                continue
            neighbor, opposite = other
            if _edge(pole, opposite) in segments:
                a, b, c = face
                yield (neighbor, offset), ((pole, opposite, a, b), (pole, opposite, b, c),
                                           (pole, opposite, c, a))


def _apply_flips(points, ambient, candidates, growth):
    removed, added = set(), array('I')
    for old_ids, new in candidates:
        if not removed.isdisjoint(old_ids) or len(added)//4-len(removed)+len(new)-len(old_ids) > growth:
            continue
        old = [ambient[i:i+4] for i in old_ids]
        vertices = {node: _point(points, node) for tet in new for node in tet}
        before = [_geometry(tet, vertices) for tet in old]
        after = [_geometry(tet, vertices) for tet in new]
        if not all(quality >= 1e-10 for quality, _ in after):
            continue
        if not isclose(sum(det for _, det in before), sum(abs(det) for _, det in after),
                       rel_tol=1e-10):
            continue
        boundary = _boundary(old, before)
        if boundary is None or boundary != _boundary(new, after):
            continue
        removed.update(old_ids)
        for (i, j, k, l), (_, det) in zip(new, after):
            added.extend((i, j, k, l) if det > 0 else (j, i, k, l))
    if not removed:
        return ambient
    repaired = array('I', (node for i in range(0, len(ambient), 4) if i not in removed
                           for node in ambient[i:i+4]))
    repaired.extend(added)
    return repaired


def _flip_missing_constraints(surface, ambient, segments, facets, limits, min_size, max_size):
    def fits_size(edge):
        if min_size is None and max_size is None:
            return True
        a, b = edge
        length = dist(_point(surface.points, a), _point(surface.points, b))
        return ((min_size is None or length >= min_size*(1-1e-10))
                and (max_size is None or length <= max_size*(1+1e-10)))

    count = len(ambient)//4
    facet_count = sum(len(indices)//3 for indices in surface.faces.values())
    growth = min(2*(len(segments)+len(facets)), count//2, limits.max_elements-count)
    scratch = 2600*count + 1000*facet_count
    try:
        limits.check(len(surface.points)//3, count, scratch)
    except MeshError:
        return ambient
    try:
        limits.check(len(surface.points)//3, count+growth, scratch)
    except MeshError:
        growth = 0
    faces = {tuple(sorted(indices[i:i+3])) for indices in surface.faces.values()
             for i in range(0, len(indices), 3)}
    if segments and growth:
        candidates = _segment_flips(ambient, set(filter(fits_size, segments)), faces)
        repaired = _apply_flips(surface.points, ambient, candidates, growth)
        if repaired is not ambient:
            return repaired
    protected = {edge for face in faces for edge in _triangle_edges(face)}
    candidates = _ring_flips(ambient, segments, facets, protected, fits_size, growth)
    return _apply_flips(surface.points, ambient, candidates, growth)


def _split_segments(surface, segments, ambient_count, limits):
    node_count = len(surface.points) // 3
    facet_count = sum(map(len, surface.faces.values())) // 3
    estimate = facet_count + 2 * len(segments)
    limits.check(node_count + len(segments), max(ambient_count, estimate), estimate * 850)
    points = surface.points[:]
    occupied = {_point(points, i) for i in range(node_count)}
    marked = {}
    for edge in sorted(segments):
        a, b = (_point(points, node) for node in edge)
        midpoint = tuple(x + (y-x)*.5 for x, y in zip(a, b))
        if midpoint in occupied:
            raise MeshError('The sampled CAD segment cannot be split without duplicate nodes.')
        occupied.add(midpoint)
        marked[edge] = len(points) // 3
        points.extend(midpoint)
    return _segment_subdivision(surface, points, marked)


def _segment_subdivision(surface, points, marked, *, crossing_face_splits=0):
    groups = {}
    for group, indices in surface.faces.items():
        triangles = groups[group] = array('I')
        for offset in range(0, len(indices), 3):
            for triangle in _subdivision(indices[offset:offset+3], marked):
                triangles.extend(triangle)
    return _checked_subdivision(surface, points, groups, crossing_face_splits=crossing_face_splits)


def _split_facets(surface, facets, ambient_count, limits, min_size):
    node_count = len(surface.points)//3
    facet_count = sum(len(indices)//3 for indices in surface.faces.values())
    estimate = facet_count + 2*len(facets)
    limits.check(node_count+len(facets), max(ambient_count, estimate),
                 140*node_count + 850*estimate)
    points = surface.points[:]
    occupied = {_point(points, i) for i in range(node_count)}
    groups = {}
    for group, indices in surface.faces.items():
        triangles = groups[group] = array('I')
        for offset in range(0, len(indices), 3):
            a, b, c = indices[offset:offset+3]
            if tuple(sorted((a, b, c))) in facets:
                corners = [_point(points, node) for node in (a, b, c)]
                center = tuple(fsum(value/3 for value in axis) for axis in zip(*corners))
                if center not in occupied and (min_size is None or all(
                        dist(center, corner) >= min_size*(1-1e-10) for corner in corners)):
                    node = len(points)//3
                    points.extend(center)
                    occupied.add(center)
                    triangles.extend((a, b, node, b, c, node, c, a, node))
                    continue
            triangles.extend((a, b, c))
    splits = len(points)//3 - node_count
    if not splits:
        return surface
    return _checked_subdivision(surface, points, groups, facet_splits=splits)


def _interior_crossing(u, v, a, b, c):
    start, end = _jacobian(a, b, c, u), _jacobian(a, b, c, v)
    if not (start < 0 < end or end < 0 < start):
        return None
    if min(abs(start), abs(end)) <= 1e-9*max(abs(start), abs(end)):
        return None
    weights = (_jacobian(u, v, a, b), _jacobian(u, v, b, c), _jacobian(u, v, c, a))
    if not (min(weights) > 0 or max(weights) < 0):
        return None
    if min(map(abs, weights)) <= 1e-9*max(map(abs, weights)):
        return None
    position = start/(start-end)
    return tuple(x+position*(y-x) for x, y in zip(u, v))


def _fits_inserted_point(point, points, nodes, min_size, max_size):
    lengths = [dist(point, _point(points, i)) for i in nodes]
    shortest, longest = min(lengths), max(lengths)
    return (shortest > 0
            and (min_size is None or shortest >= min_size*(1-1e-10))
            and (max_size is None or longest <= max_size*(1+1e-10)))


def _split_crossing_face(surface, ambient, segments, limits, work_limit, min_size, max_size):
    """Split the first ambient face crossed by a missing CAD segment."""
    count = len(ambient)//4
    if 4*count*len(segments) > work_limit:
        return surface, ambient
    node = len(surface.points)//3
    facet_count = sum(len(indices)//3 for indices in surface.faces.values())
    scratch = 2600*count + 1000*facet_count
    try:
        limits.check(node+1, count+4, scratch)
    except MeshBudgetError:
        return surface, ambient

    protected = set()
    segment_nodes = {edge: set(edge) for edge in segments}
    for indices in surface.faces.values():
        for offset in range(0, len(indices), 3):
            triangle = tuple(sorted(indices[offset:offset+3]))
            protected.add(triangle)
            for edge in _triangle_edges(triangle):
                if edge in segment_nodes:
                    segment_nodes[edge].update(triangle)

    endpoints = {i for edge in segments for i in edge}
    owners = {}
    for offset in range(0, len(ambient), 4):
        tet = ambient[offset:offset+4]
        for i, pole in enumerate(tet):
            if pole in endpoints:
                face = tuple(sorted(tet[:i]+tet[i+1:]))
                if face not in protected:
                    owners.setdefault(face, [])
    for offset in range(0, len(ambient), 4):
        tet = ambient[offset:offset+4]
        for i, pole in enumerate(tet):
            face = tuple(sorted(tet[:i]+tet[i+1:]))
            incident = owners.get(face)
            if incident is not None and len(incident) < 3:
                incident.append((offset, pole))

    trials = 0
    for edge in sorted(segments):
        segment = tuple(_point(surface.points, i) for i in edge)
        for face, incident in owners.items():
            if len(incident) != 2 or any(i in face for i in edge):
                continue
            poles = {pole for _, pole in incident}
            if poles.isdisjoint(edge):
                continue
            triangle = tuple(_point(surface.points, i) for i in face)
            point = _interior_crossing(*segment, *triangle)
            if point is None or not _fits_inserted_point(
                    point, surface.points, segment_nodes[edge] | poles | set(face), min_size, max_size):
                continue
            if trials == 12:
                return surface, ambient
            trials += 1
            inserted = surface.points[:]
            inserted.extend(point)
            a, b, c = face
            new = [(p, u, v, node) for _, p in incident for u, v in ((a, b), (b, c), (c, a))]
            repaired = _apply_flips(inserted, ambient, [([i for i, _ in incident], new)], 4)
            if repaired is ambient:
                continue
            try:
                refined = _segment_subdivision(surface, inserted, {edge: node}, crossing_face_splits=1)
            except MeshError:
                continue
            return refined, repaired
    return surface, ambient


def _split_crossing_edge(surface, ambient, facets, limits, work_limit, min_size, max_size):
    """Insert a facet vertex in a crossing ambient edge's complete interior ring."""
    count = len(ambient)//4
    if 6*count*len(facets) > work_limit:
        return surface, ambient
    node = len(surface.points)//3
    facet_count = sum(len(indices)//3 for indices in surface.faces.values())
    scratch = 2600*count + 1000*facet_count
    try:
        limits.check(node+1, count, scratch)
    except MeshBudgetError:
        return surface, ambient
    # Splitting a ring can replace its internal triangles that contain the edge.
    # A CAD constraint on any of those triangles must keep its original edge.
    protected = {edge for indices in surface.faces.values() for i in range(0, len(indices), 3)
                 for edge in _triangle_edges(indices[i:i+3])}
    rings = {}
    for offset in range(0, len(ambient), 4):
        for edge, rim in _opposite_edges(ambient[offset:offset+4]):
            if edge not in protected:
                owners = rings.setdefault(edge, [])
                if len(owners) <= _MAX_CROSSING_RING:
                    owners.append((offset, rim))
    trials = 0
    for facet in sorted(facets):
        triangle = tuple(_point(surface.points, i) for i in facet)
        for edge, owners in rings.items():
            if not 3 <= len(owners) <= _MAX_CROSSING_RING or any(i in facet for i in edge):
                continue
            endpoints = tuple(_point(surface.points, i) for i in edge)
            point = _interior_crossing(*endpoints, *triangle)
            if point is None:
                continue
            loop = _closed_link(owners)
            if not loop:
                continue
            nodes = set((*edge, *loop, *facet))
            if not _fits_inserted_point(point, surface.points, nodes, min_size, max_size):
                continue
            try:
                limits.check(node+1, count+len(owners), scratch)
            except MeshBudgetError:
                continue
            if trials == 12:
                return surface, ambient
            trials += 1
            inserted = surface.points[:]
            inserted.extend(point)
            x, y = edge
            replacements = [cell for _, (u, v) in owners
                            for cell in ((x, node, u, v), (node, y, u, v))]
            candidates = [([offset for offset, _ in owners], replacements)]
            repaired = _apply_flips(inserted, ambient, candidates, len(owners))
            if repaired is ambient:
                continue
            groups = {}
            for name, old in surface.faces.items():
                new = groups[name] = array('I')
                for i in range(0, len(old), 3):
                    a, b, c = old[i:i+3]
                    if tuple(sorted((a, b, c))) == facet:
                        new.extend((a, b, node, b, c, node, c, a, node))
                    else:
                        new.extend((a, b, c))
            try:
                refined = _checked_subdivision(surface, inserted, groups,
                                               facet_splits=1, crossing_edge_splits=1)
            except MeshError:
                continue
            return refined, repaired
    return surface, ambient


def _checked_subdivision(surface, points, groups, *, facet_splits=0, crossing_edge_splits=0,
                         crossing_face_splits=0):
    volume = _validate_surface(points, groups)
    if not isclose(volume, surface.signed_volume, rel_tol=1e-8):
        raise MeshError('Subdividing CAD constraints changed the sampled boundary volume.')
    return CadSurface(points, groups, volume, surface.facet_splits+facet_splits,
                      surface.crossing_edge_splits+crossing_edge_splits,
                      surface.crossing_face_splits+crossing_face_splits)


def recover_sampled_boundary(surface, *, ambient=None, limits=Limits(), max_predicates=250_000,
                             min_size=None, max_size=None):
    """Recover sampled constraints by local swaps and conforming subdivision."""
    remaining = max(0, limits.max_refinements)
    local_splits = _MAX_LOCAL_SPLITS
    rebuilds = _MAX_AMBIENT_REBUILDS
    if ambient is None:
        ambient = tetrahedralize(surface.points, limits=limits, max_predicates=max_predicates)
    while True:
        segments, facets = _missing_constraints(surface, ambient, limits)
        for _ in range(3):
            if not segments and not facets:
                break
            repaired = _flip_missing_constraints(surface, ambient, segments, facets, limits,
                                                 min_size, max_size)
            if repaired is ambient:
                break
            ambient = repaired
            segments, facets = _missing_constraints(surface, ambient, limits)
        if not segments and not facets:
            return surface, ambient
        if not remaining:
            break
        if local_splits:
            split = _split_crossing_face if segments else _split_crossing_edge
            refined, repaired = split(surface, ambient, segments or facets, limits,
                                      max_predicates, min_size, max_size)
            if repaired is not ambient:
                surface, ambient = refined, repaired
                local_splits -= 1
                remaining -= 1
                continue
        if not rebuilds:
            break
        if segments:
            refined = _split_segments(surface, segments, len(ambient)//4, limits)
        else:
            refined = _split_facets(surface, facets, len(ambient)//4, limits, min_size)
        if refined is surface:
            break
        surface = refined
        del ambient, segments, facets
        ambient = tetrahedralize(surface.points, limits=limits, max_predicates=max_predicates)
        rebuilds -= 1
        remaining -= 1
    raise FacetRecoveryError(f'Could not recover {len(segments)} sampled CAD segments and '
                             f'{len(facets)} facets in the ambient tetrahedralization.')
