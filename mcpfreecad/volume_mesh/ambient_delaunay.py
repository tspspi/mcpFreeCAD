"""Bounded ambient tetrahedralization for CAD facet recovery."""

from array import array
from math import isfinite

from .sweep import Limits, MeshError, TET_FACES, _face_key, _point


class DelaunayRecoveryError(MeshError):
    """The reference ambient triangulation cannot recover this point set."""


def _triple(a, b, c):
    return (a[0]*(b[1]*c[2] - b[2]*c[1])
            - a[1]*(b[0]*c[2] - b[2]*c[0])
            + a[2]*(b[0]*c[1] - b[1]*c[0]))


def _differences(vertices, origin):
    ox, oy, oz = origin
    return [(x - ox, y - oy, z - oz) for x, y, z in vertices]


def _orientation(rows):
    return _triple(*rows)


def _sphere(rows):
    a, b, c, d = rows
    sa, sb, sc, sd = (x*x + y*y + z*z for x, y, z in rows)
    return (-sa * _triple(b, c, d) + sb * _triple(a, c, d)
            - sc * _triple(a, b, d) + sd * _triple(a, b, c))


def _sign(predicate, vertices, origin, power):
    rows = _differences(vertices, origin)
    extent = max(abs(x) for row in rows for x in row)
    if 1e-50 <= extent <= 1e50:
        value = predicate(rows)
        if abs(value) > 1e-12 * extent**power:
            return (value > 0) - (value < 0)
    # All finite float coordinates are dyadic. Scale them to a common integer
    # grid so the fallback tests the CAD coordinates before any rounding.
    ratios = [tuple(value.as_integer_ratio() for value in point) for point in (*vertices, origin)]
    denominator = max(den for point in ratios for _, den in point)
    exact = [tuple(num * (denominator // den) for num, den in point) for point in ratios]
    value = predicate(_differences(exact[:-1], exact[-1]))
    return (value > 0) - (value < 0)


def _faces(cell, node_bits):
    for side in TET_FACES:
        face = tuple(cell[i] for i in side)
        yield _face_key(face, node_bits), face


def _other_owner(packed, current, owner_bits, owner_mask):
    first = (packed & owner_mask)-1
    return (packed >> owner_bits)-1 if first == current else first


def _locate(node, start, cells, incidence, sign, node_bits, owner_bits, owner_mask):
    def exit_face(cell):
        for i, j, k in TET_FACES:
            a, b, c = cell[i], cell[j], cell[k]
            if sign(_orientation, (b, c, node), a, 3) > 0:
                return _face_key((a, b, c), node_bits)
        return None

    visited = set()
    current = start
    while current >= 0 and current not in visited:
        visited.add(current)
        face = exit_face(cells[current])
        if face is None:
            return current
        current = _other_owner(incidence[face], current, owner_bits, owner_mask)
    # A straight walk across arbitrary violated faces can cycle.
    for index, cell in cells.items():
        if index not in visited and exit_face(cell) is None:
            return index
    raise DelaunayRecoveryError('The Delaunay point is outside the ambient triangulation.')


def _boundary_faces(cells, incidence, count, node_bits, owner_bits, owner_mask):
    for index, cell in cells.items():
        if max(cell) < count:
            for key, face in _faces(cell, node_bits):
                other = _other_owner(incidence[key], index, owner_bits, owner_mask)
                if other < 0 or max(cells[other]) >= count:
                    yield face


def _closed_convex_boundary(faces, sign):
    # The retained cells are part of an embedded tetrahedralization. Check
    # that their boundary is one closed component with convex dihedral angles.
    edges = {}
    parent = array('I')
    unseen = object()
    components = 0

    def root(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for index, (i, j, k) in enumerate(faces):
        parent.append(index)
        components += 1
        for a, b, c in ((i, j, k), (j, k, i), (k, i, j)):
            edge = (a, b) if a < b else (b, a)
            owner = edges.get(edge, unseen)
            if owner is unseen:
                edges[edge] = (index, c, a < b)
                continue
            if owner is None:
                return False
            neighbor, opposite, forward = owner
            if forward == (a < b) or sign(_orientation, (b, c, opposite), a, 3) > 0:
                return False
            edges[edge] = None
            first, second = root(index), root(neighbor)
            if first != second:
                parent[first] = second
                components -= 1
    return components == 1 and all(owner is None for owner in edges.values())


def _triangulate(count, limits, sign, owner_bits):
    node_bits = (count+3).bit_length()
    owner_mask = (1 << owner_bits)-1
    # Allow for four packed face keys and owner pairs per cell,
    # dictionary growth, and the live tetrahedron records.
    cell_bytes = 1024 + 16*((owner_bits+7)//8)
    cells = {0: (count, count + 1, count + 2, count + 3)}
    incidence = {key: 1 for key, _ in _faces(cells[0], node_bits)}
    latest = 0

    for node in range(count):
        seed = _locate(node, latest, cells, incidence, sign, node_bits, owner_bits, owner_mask)
        pending, visited, cavity = [seed], {seed}, set()
        while pending:
            index = pending.pop()
            if sign(_sphere, cells[index], node, 5) > 0:
                continue
            cavity.add(index)
            for key, _ in _faces(cells[index], node_bits):
                other = _other_owner(incidence[key], index, owner_bits, owner_mask)
                if other >= 0 and other not in visited:
                    visited.add(other)
                    pending.append(other)
        boundary = []
        for index in sorted(cavity):
            for key, face in _faces(cells[index], node_bits):
                other = _other_owner(incidence[key], index, owner_bits, owner_mask)
                if other not in cavity:
                    boundary.append(face)
        estimate = len(cells) - len(cavity) + len(boundary)
        limits.check(count + 4, estimate,
                     count * 250 + max(len(cells), estimate) * cell_bytes + len(visited) * 150)
        for index in cavity:
            for key, _ in _faces(cells.pop(index), node_bits):
                other = _other_owner(incidence[key], index, owner_bits, owner_mask)
                if other < 0:
                    del incidence[key]
                else:
                    incidence[key] = other+1
        previous = latest
        for a, b, c in boundary:
            orientation = sign(_orientation, (b, c, node), a, 3)
            if orientation:
                latest += 1
                cell = (a, b, c, node) if orientation > 0 else (a, c, b, node)
                cells[latest] = cell
                for key, _ in _faces(cell, node_bits):
                    owners = incidence.get(key, 0)
                    if owners >> owner_bits:
                        raise DelaunayRecoveryError('The Delaunay insertion formed a non-manifold facet.')
                    incidence[key] = ((latest+1) << owner_bits) | owners if owners else latest+1
        if latest == previous:
            raise DelaunayRecoveryError('The reference Delaunay insertion formed no positive cells.')
    ambient = array('I', (node for cell in cells.values() if max(cell) < count for node in cell))
    if not ambient or len(set(ambient)) != count:
        return None
    hull_args = cells, incidence, count, node_bits, owner_bits, owner_mask
    hull_count = sum(1 for _ in _boundary_faces(*hull_args))
    limits.check(count+4, len(cells), count*250 + len(cells)*(cell_bytes+16) + hull_count*720)
    if not _closed_convex_boundary(_boundary_faces(*hull_args), sign):
        return None
    return ambient


def tetrahedralize(points, *, max_predicates=250_000, limits=Limits()):
    """Return positively oriented ambient cells as an array of four node IDs."""
    if len(points) < 12 or len(points) % 3 or not all(map(isfinite, points)):
        raise MeshError('Delaunay triangulation needs at least four finite 3D points.')
    if type(max_predicates) is not int or max_predicates <= 0:
        raise MeshError('The Delaunay predicate budget must be positive.')
    count = len(points) // 3
    limits.check(count + 4, 1, count * 250)
    original = [_point(points, i) for i in range(count)]
    if len(set(original)) != count:
        raise MeshError('Deduplicate the Delaunay input points before triangulation.')
    lo = [min(v[i] for v in original) for i in range(3)]
    hi = [max(v[i] for v in original) for i in range(3)]
    extent = max(b - a for a, b in zip(lo, hi))
    if not isfinite(extent) or not extent:
        raise MeshError('The Delaunay input has no finite spatial extent.')
    mid = [a + (b-a)*.5 for a, b in zip(lo, hi)]
    spent = 0

    def sign(predicate, nodes, origin, power):
        nonlocal spent
        spent += 1
        if spent > max_predicates:
            raise DelaunayRecoveryError('The reference Delaunay predicate budget was exceeded.')
        return _sign(predicate, [vertices[node] for node in nodes], vertices[origin], power)

    # Build each enclosing tetrahedron in the original coordinate frame.
    # A finite enclosure can suppress real hull cells on nearly planar input.
    frame = ((-16., -16., -16.), (48., -16., -16.), (-16., 48., -16.), (-16., -16., 48.))
    # A new owner ID consumes a predicate, so the shared budget bounds
    # both nonzero owner codes in each packed pair across insertions.
    owner_bits = (max_predicates+1).bit_length()
    for exponent in range(0, 49, 8):
        scale = 2**exponent
        corners = [tuple(origin + scale*extent*factor for origin, factor in zip(mid, corner))
                   for corner in frame]
        if not all(isfinite(x) for corner in corners for x in corner):
            raise DelaunayRecoveryError('The Delaunay input exceeds the supported coordinate range.')
        vertices = original + corners
        ambient = _triangulate(count, limits, sign, owner_bits)
        if ambient is not None:
            return ambient
    raise DelaunayRecoveryError('The reference Delaunay case has no complete convex hull '
                                'within its enclosure budget.')
