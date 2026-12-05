"""Conforming overlays of CAD surface patches along a common family of rays."""

from array import array
from math import dist, hypot

from .cad_surface import weld_point
from .sweep import MeshError, _edge, _jacobian, _point, _subdivision


class RadialGeometryError(MeshError):
    """The sampled geometry requires a nonradial mesher."""


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _difference(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _mix(a, b, weight):
    return tuple(x+weight*(y-x) for x, y in zip(a, b))


def star_center(surface, seed, tolerance, limits):
    """Find a bounded, strictly interior witness for a star-shaped shell."""
    count = sum(len(indices) for indices in surface.faces.values()) // 3
    limits.check(len(surface.points)//3, count, count*320)
    planes = []
    for indices in surface.faces.values():
        for offset in range(0, len(indices), 3):
            a,b,c = (_difference(_point(surface.points, node), seed)
                     for node in indices[offset:offset+3])
            u,v = _difference(b,a), _difference(c,a)
            normal = (u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0])
            length = hypot(*normal)
            if not length:
                raise MeshError("The sampled CAD shell has a degenerate triangle.")
            unit = tuple(value/length for value in normal)
            planes.append((unit, _dot(unit,a)))
    if not planes:
        raise MeshError("A radial shell has no bounded kernel.")
    if min(offset for _, offset in planes) > 4*tolerance:
        return seed

    radius = max(hypot(*_difference(_point(surface.points,i),seed))
                 for i in range(len(surface.points)//3))
    for margin in (max(8*tolerance, radius*.01), 8*tolerance):
        x = y = z = 0.
        for _ in range(128):
            violation = float('-inf')
            normal = (0., 0., 0.)
            for unit, offset in planes:
                nx, ny, nz = unit
                excess = nx*x + ny*y + nz*z - offset + margin
                if excess > violation or (excess == violation and unit > normal):
                    violation, normal = excess, unit
            if violation <= tolerance:
                return seed[0]+x, seed[1]+y, seed[2]+z
            step = violation+tolerance
            x -= step*normal[0]
            y -= step*normal[1]
            z -= step*normal[2]
    raise RadialGeometryError("The sampled CAD shell is not star-shaped from any certified radial center.")


def _clip(polygon, normal, origin, tolerance):
    if not polygon:
        return []
    distances = [_dot(_difference(point, origin), normal) for point in polygon]
    distances = [0.0 if abs(value) <= tolerance else value for value in distances]
    output = []
    for i, current in enumerate(polygon):
        before, after = distances[i-1], distances[i]
        if (before < 0 < after) or (after < 0 < before):
            output.append(_mix(polygon[i-1], current, before/(before-after)))
        if after >= 0:
            output.append(current)
    return output


def overlay_planar_enclosure(surface, center, planes, tolerance, limits):
    """Split an inner tagged triangle wherever its rays cross an outer CAD edge.

    Each outer plane holds n·(p-center) = h, with outward n and positive h.
    The ray hits the plane whose normalized n/h has the largest dot product.
    """
    partitions = {}
    for name, normal, height in planes:
        if height <= tolerance:
            raise MeshError("The radial center is too close to an enclosure plane.")
        partitions[name] = tuple(value/height for value in normal)
    cones = {}
    for name, primary in partitions.items():
        cuts = []
        for other, competitor in partitions.items():
            if name == other:
                continue
            normal = _difference(primary, competitor)
            norm = hypot(*normal)
            if norm <= 1e-12:
                raise MeshError("Separate coplanar enclosure patches need general facet recovery.")
            cuts.append(tuple(value/norm for value in normal))
        cones[name] = cuts

    count = sum(len(indices) for indices in surface.faces.values()) // 3
    if count * len(cones) ** 2 > 4_000_000:
        raise MeshError("The radial CAD patch overlay exceeds its work budget.")
    limits.check(len(surface.points)//3, count*3, count*640)

    def candidates():
        for group, indices in surface.faces.items():
            for offset in range(0, len(indices), 3):
                original = [_point(surface.points, node) for node in indices[offset:offset+3]]
                for name, cuts in cones.items():
                    yield group, name, original, cuts, partitions[name]

    return _recover_sectors(candidates(), surface.faces, partitions, center, tolerance, limits)


def _unit(vector):
    length = hypot(*vector)
    if not length:
        raise MeshError("A CAD triangle collapses in the radial projection.")
    return tuple(value/length for value in vector)


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _angular_box(rays):
    vertices = [_unit(ray) for ray in rays]
    axis = _unit(tuple(sum(coords) for coords in zip(*vertices)))
    minimum_dot = min(_dot(axis, vertex) for vertex in vertices)
    if minimum_dot <= 0:
        return (-1.,)*3, (1.,)*3
    # Positive combinations of the vertex rays remain in this spherical
    # cap. Its chord radius gives a conservative Cartesian direction box.
    radius = (2 * max(0., 1 - minimum_dot)) ** .5 + 1e-10
    return tuple(value-radius for value in axis), tuple(value+radius for value in axis)


def _angular_tree(records):
    low = tuple(min(record[0][i] for record in records) for i in range(3))
    high = tuple(max(record[1][i] for record in records) for i in range(3))
    if len(records) <= 8:
        return low, high, None, records
    axis = max(range(3), key=lambda i: high[i]-low[i])
    records.sort(key=lambda record: record[0][axis] + record[1][axis])
    split = len(records)//2
    return low, high, (_angular_tree(records[:split]), _angular_tree(records[split:])), ()


def _overlap(a, b, low, high):
    return all(a[i] <= high[i] and low[i] <= b[i] for i in range(3))


def _angular_matches(tree, low, high):
    todo = [tree]
    while todo:
        a, b, children, records = todo.pop()
        if _overlap(a, b, low, high):
            if children is not None:
                todo.extend(children)
            else:
                for record in records:
                    if _overlap(record[0], record[1], low, high):
                        yield record[2:]


def overlay_sampled_shells(inner, outer, center, tolerance, limits):
    """Recover both tagged star-shaped samples on a common angular partition."""
    count = sum(len(indices) for indices in outer.faces.values()) // 3
    samples = sum(len(indices) for indices in inner.faces.values()) // 3
    limits.check((len(inner.points) + len(outer.points))//3, 3*samples, 1750*count + 640*samples)
    records = []
    for group, indices in outer.faces.items():
        for offset in range(0, len(indices), 3):
            a,b,c = (_difference(_point(outer.points, node), center) for node in indices[offset:offset+3])
            cone = (_unit(_cross(a,b)), _unit(_cross(b,c)), _unit(_cross(c,a)))
            normal = _unit(_cross(_difference(b,a), _difference(c,a)))
            height = _dot(normal, a)
            if height <= tolerance:
                raise MeshError("The sampled enclosure triangle does not face away from its radial center.")
            records.append((*_angular_box((a,b,c)), group, cone, tuple(value/height for value in normal)))
    tree = _angular_tree(records)

    def candidates():
        comparisons = 0
        for group, indices in inner.faces.items():
            for offset in range(0, len(indices), 3):
                triangle = [_point(inner.points, node) for node in indices[offset:offset+3]]
                bounds = _angular_box([_difference(point,center) for point in triangle])
                for name, cone, plane in _angular_matches(tree, *bounds):
                    comparisons += 1
                    if comparisons > 2_000_000:
                        raise MeshError("The curved shell overlay exceeds its angular query budget.")
                    yield group, name, triangle, cone, plane

    return _recover_sectors(candidates(), inner.faces, outer.faces, center, tolerance, limits,
                            scratch=count*1750 + samples*640)


def _triangulate_polygon(polygon, center, tolerance):
    if len(polygon) == 3:
        return [polygon]
    radius = max(hypot(*_difference(point, center)) for point in polygon)
    threshold = tolerance**2 * radius
    for offset in range(len(polygon)):
        ring = polygon[offset:] + polygon[:offset]
        triangles = [(ring[0], a, b) for a,b in zip(ring[1:], ring[2:])]
        if all(_jacobian(center, *triangle) > threshold for triangle in triangles):
            return triangles
    # A fan from an interior point preserves collinear vertices on shared edges.
    middle = tuple(sum(axis)/len(axis) for axis in zip(*polygon))
    return [(middle, polygon[i-1], p) for i, p in enumerate(polygon)]


def _recover_sectors(candidates, inner_groups, outer_groups, center, tolerance, limits, scratch=0):
    inner, outside = array('d'), array('d')
    sectors = {}
    buckets = {}
    triangles = 0
    for group, name, polygon, cuts, plane in candidates:
        for cut in cuts:
            polygon = _clip(polygon, cut, center, tolerance)
            if len(polygon) < 3:
                break
        if len(polygon) < 3:
            continue
        for triangle in _triangulate_polygon(polygon, center, tolerance):
            orientation = _jacobian(center, *triangle)
            radius = max(hypot(*_difference(point, center)) for point in triangle)
            # Ignore clipping remnants below the vertex-weld tolerance. The
            # closed shell and per-patch audits reject any real gap.
            if abs(orientation) <= tolerance**2 * radius or any(
                dist(triangle[i-1], point) <= tolerance for i, point in enumerate(triangle)
            ):
                continue
            if orientation < 0:
                raise MeshError("A projected CAD patch reversed its orientation.")
            ids = []
            for point in triangle:
                node = weld_point(inner, buckets, point, tolerance)
                ray = _difference(point, center)
                divisor = _dot(plane, ray)
                if not 0 < divisor < 1:
                    raise MeshError("The cavity ray does not lie inside its enclosure.")
                target = tuple(a + b/divisor for a,b in zip(center,ray))
                if node == len(outside)//3:
                    outside.extend(target)
                elif dist(_point(outside, node), target) > 4*tolerance:
                    raise MeshError("Enclosure faces disagree about a radial seam vertex.")
                ids.append(node)
            if len(set(ids)) != 3:
                raise MeshError("The radial CAD patch has a collapsed sector.")
            sectors.setdefault((group,name), array('I')).extend(ids)
            triangles += 1
            limits.check(len(inner)//3, triangles*3, scratch + triangles*640)
    if {inner_name for inner_name, _ in sectors} != set(inner_groups):
        raise MeshError("The radial overlay failed to recover a cavity face.")
    if {outer_name for _, outer_name in sectors} != set(outer_groups):
        raise MeshError("The radial overlay failed to recover an enclosure face.")
    return inner, outside, sectors


def group_sectors(sectors, index):
    groups = {}
    for key, triangles in sectors.items():
        groups.setdefault(key[index], array('I')).extend(triangles)
    return groups


def _refinement_growth(sectors, marked, weights, tags):
    triangles = cells = 0
    for group, indices in sectors.items():
        added = 0
        for offset in range(0, len(indices), 3):
            a, b, c = indices[offset:offset+3]
            for key in (_edge(a, b), _edge(b, c), _edge(c, a)):
                if key in marked:
                    added += 1
                    if tags is not None:
                        tags[key].add(group[0])
        triangles += added
        cells += added*weights[group]
    return triangles, cells


def refine_constraint_edges(sectors, surfaces, targets, limits, *, project=None, weights=None):
    """Refine the same indexed edges on all constrained shells."""
    if project is not None and len(surfaces) != 1:
        raise MeshError("CAD midpoint projection requires a single constrained surface.")
    if weights is None:
        weights = dict.fromkeys(sectors, 3 if len(surfaces) > 1 else 1)
    for iteration in range(limits.max_refinements + 1):
        marked = {}
        count = sum(len(indices) for indices in sectors.values()) // 3
        cells = sum(len(indices)//3 * weights[group] for group, indices in sectors.items())
        limits.check(len(surfaces[0])//3, cells, count*500)
        for groups, indices in sectors.items():
            sizes = [function(group) for function, group in zip(targets, groups)]
            for offset in range(0, len(indices), 3):
                nodes = indices[offset:offset+3]
                for i,j in ((0,1),(1,2),(2,0)):
                    key = _edge(nodes[i], nodes[j])
                    if key not in marked and any(
                        size is not None and dist(_point(points,key[0]), _point(points,key[1])) > size
                        for points,size in zip(surfaces,sizes)
                    ):
                        marked[key] = None
        if not marked:
            return sectors, iteration
        if iteration == limits.max_refinements:
            raise MeshError("Tagged surface sizing exceeds the radial refinement limit.")
        nodes = len(surfaces[0])//3 + len(marked)
        tag_bytes = len(marked)*320 if project is not None else 0
        limits.check(nodes, cells, count*500 + tag_bytes)
        tags = {key: set() for key in marked} if project is not None else None
        added_triangles, added_cells = _refinement_growth(sectors, marked, weights, tags)
        limits.check(nodes, cells + added_cells, (count + added_triangles)*500 + tag_bytes)
        for a,b in marked:
            marked[a,b] = len(surfaces[0])//3
            for points in surfaces:
                midpoint = _mix(_point(points,a), _point(points,b), .5)
                points.extend(project(midpoint, tags[a,b]) if tags is not None else midpoint)
        refined = {}
        for group, indices in sectors.items():
            refined[group] = children = array('I')
            for offset in range(0, len(indices), 3):
                for triangle in _subdivision(tuple(indices[offset:offset+3]), marked):
                    children.extend(triangle)
        sectors = refined
    raise AssertionError("unreachable tagged refinement state")
