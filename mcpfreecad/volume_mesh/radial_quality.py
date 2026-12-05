"""Improve the worst tetrahedron of a radial fan without moving its boundary."""

from math import hypot

from .cad_surface import triangle_normal
from .sweep import _point


def improve_fan_center(surface, seed, tolerance, limits):
    """Search the sampled kernel and accept only a measurable quality gain."""
    count = sum(len(indices)//3 for indices in surface.faces.values())
    limits.check(len(surface.points)//3, count, count*350)
    sx, sy, sz = seed
    constraints = []
    reach = 0.
    for facets in surface.faces.values():
        for offset in range(0, len(facets), 3):
            a, b, c = (_point(surface.points, node) for node in facets[offset:offset+3])
            ax, ay, az = a[0]-sx, a[1]-sy, a[2]-sz
            nx, ny, nz = triangle_normal(a, b, c)
            height = nx*ax + ny*ay + nz*az
            bx, by, bz = b[0]-sx, b[1]-sy, b[2]-sz
            cx, cy, cz = c[0]-sx, c[1]-sy, c[2]-sz
            u, v, w = (ax+bx+cx)/3, (ay+by+cy)/3, (az+bz+cz)/3
            size = 4/3 * ((ax-bx)**2+(ay-by)**2+(az-bz)**2
                          +(bx-cx)**2+(by-cy)**2+(bz-cz)**2
                          +(cx-ax)**2+(cy-ay)**2+(cz-az)**2)
            constraints.append((nx, ny, nz, height, tolerance*hypot(nx, ny, nz), u, v, w, size))
            reach = max(reach, abs(u), abs(v), abs(w))

    def initial_score(record):
        _, _, _, height, _, u, v, w, size = record
        edges = size + 3*(u*u+v*v+w*w)
        return (height/edges)**2 / edges

    constraints.sort(key=initial_score)

    def score(position, floor=0.):
        x, y, z = position
        worst = float('inf')
        for nx, ny, nz, height, margin, u, v, w, size in constraints:
            jacobian = height-nx*x-ny*y-nz*z
            if jacobian <= margin:
                return 0.
            # The cube of mean ratio is proportional to J² divided by the
            # cube of the sum of all six squared edge lengths.
            edges = size + 3*((x-u)**2+(y-v)**2+(z-w)**2)
            worst = min(worst, (jacobian/edges)**2 / edges)
            if worst <= floor:
                return worst
        return worst

    center = (0., 0., 0.)
    best = score(center)
    if not best:
        return seed
    step = reach/4
    for _ in range(18):
        candidate_center = center
        for axis in range(3):
            for shift in (-step, step):
                trial = tuple(value + shift if i == axis else value for i, value in enumerate(center))
                result = score(trial, best)
                if result > best * 1.00001:
                    best, candidate_center = result, trial
        if candidate_center == center:
            step *= .5
        center = candidate_center
        if step <= max(tolerance, reach/1024):
            break
    return tuple(origin+offset for origin, offset in zip(seed, center))
