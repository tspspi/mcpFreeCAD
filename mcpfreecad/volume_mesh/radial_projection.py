"""Bounded ray queries over a tagged star-shaped CAD surface triangulation."""

from math import hypot

from .sweep import MeshError, _point


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _relative(point, center):
    return tuple(value - origin for value, origin in zip(point, center))


def _bounds(points):
    coordinates = list(zip(*points))
    return tuple(map(min, coordinates)), tuple(map(max, coordinates))


def _plane(a, b):
    cross = _cross(a, b)
    norm = hypot(*cross)
    if not norm:
        raise MeshError("The sampled curved shell contains a collapsed radial edge.")
    return tuple(value / norm for value in cross)


def _tree(facets):
    low = tuple(min(facet[0][i][0] for facet in facets) for i in range(3))
    high = tuple(max(facet[0][i][1] for facet in facets) for i in range(3))
    if len(facets) <= 8:
        return low, high, None, tuple(facets)
    axis = max(range(3), key=lambda i: high[i]-low[i])
    facets.sort(key=lambda facet: sum(facet[0][axis]))
    middle = len(facets) // 2
    return low, high, (_tree(facets[:middle]), _tree(facets[middle:])), ()


def _hits_box(low, high, ray, length, tolerance):
    start, stop = 0.0, length
    for a, b, d in zip(low, high, ray):
        a -= tolerance
        b += tolerance
        if d == 0:
            if a > 0 or b < 0:
                return False
            continue
        first, last = sorted((a/d, b/d))
        start, stop = max(start, first), min(stop, last)
        if start > stop:
            return False
    return True


def surface_projector(surface, center, tolerance, limits):
    origin = tuple(center)
    count = sum(len(indices) for indices in surface.faces.values()) // 3
    if not count:
        raise MeshError("The sampled curved shell has no triangles.")
    limits.check(len(surface.points) // 3, count, count * 2_400)
    facets = []
    for indices in surface.faces.values():
        for offset in range(0, len(indices), 3):
            a, b, c = (_relative(_point(surface.points, node), origin)
                       for node in indices[offset:offset+3])
            cone = (_plane(a,b), _plane(b,c), _plane(c,a))
            normal = _cross(_relative(b,a), _relative(c,a))
            offset = _dot(normal, a)
            low, high = _bounds((a,b,c))
            facets.append((tuple(zip(low,high)), cone, normal, offset))
    tree = _tree(facets)

    def project(target):
        delta = _relative(target, origin)
        length = hypot(*delta)
        if not length:
            raise MeshError("A radial ray needs a target away from the cavity center.")
        ray = [value / length for value in delta]
        hits = []
        pending = [tree]
        while pending:
            low, high, branches, leaves = pending.pop()
            if not _hits_box(low, high, ray, length, tolerance):
                continue
            if branches is not None:
                pending.extend(branches)
                continue
            for _, normals, normal, offset in leaves:
                if all(_dot(unit, ray) >= -1e-11 for unit in normals):
                    projection = _dot(normal, ray)
                    if projection > 0:
                        radius = offset / projection
                        if 0 < radius < length:
                            hits.append(radius)
        if not hits or max(hits)-min(hits) > 4*tolerance:
            raise MeshError("The triangulated cavity has an ambiguous radial intersection.")
        radius = sum(hits) / len(hits)
        return tuple(start + radius * direction for start,direction in zip(origin,ray))
    return project
