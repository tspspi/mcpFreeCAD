"""Recover a sampled CAD patch with an equivalent planar triangulation."""

from array import array
from bisect import bisect_left
from math import hypot, isclose

from .cad_surface import CadSurface, _validate_surface, patch_area, triangle_normal
from .sweep import MeshError, TET_FACES, _edge, _face_key, _point


class CoplanarRecoveryError(MeshError):
    """Some sampled patches require more than coplanar exchange."""


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _relative(point, origin):
    return tuple(x-y for x, y in zip(point, origin))


def _edges(triangle):
    a, b, c = triangle
    return ((a, b), (b, c), (c, a))


def _perimeter(triangles):
    directed = set()
    for triangle in triangles:
        for a, b in _edges(triangle):
            if (b, a) in directed:
                directed.remove((b, a))
            elif (a, b) in directed:
                raise MeshError("The sampled planar patch has inconsistent winding.")
            else:
                directed.add((a, b))
    return directed


def _planar_components(triangles, vertices, tolerance):
    edge_owners = {}
    neighbors = [[] for _ in triangles]
    for index, triangle in enumerate(triangles):
        for a, b in _edges(triangle):
            other = edge_owners.setdefault(_edge(a, b), index)
            if other != index:
                neighbors[index].append(other)
                neighbors[other].append(index)
    remaining = set(range(len(triangles)))
    for index, triangle in enumerate(triangles):
        if index not in remaining:
            continue
        a, b, c = (vertices[node] for node in triangle)
        normal = triangle_normal(a, b, c)
        length = hypot(*normal)
        if not length:
            raise MeshError("A sampled CAD triangle is degenerate.")
        normal = tuple(value/length for value in normal)
        remaining.remove(index)
        patch, stack = [], [index]
        while stack:
            current = stack.pop()
            patch.append(triangles[current])
            for other in neighbors[current]:
                if other in remaining and all(
                    abs(_dot(_relative(vertices[node], a), normal)) <= tolerance
                    for node in triangles[other]
                ):
                    remaining.remove(other)
                    stack.append(other)
        yield patch, a, normal


def _inside(point, edges):
    x, y = point
    inside = False
    for (u, v), (s, t) in edges:
        if (v > y) != (t > y) and x < u+(s-u)*(y-v)/(t-v):
            inside = not inside
    return inside


def _patch_faces(ordered_faces, nodes, node_bits, node_mask):
    # Each sorted key belongs to the range of its smallest corner. Visiting
    # only these ranges avoids an adjacency set for every mesh vertex.
    prefix_bits = 2*node_bits
    for node in sorted(nodes):
        begin = bisect_left(ordered_faces, node << prefix_bits)
        end = bisect_left(ordered_faces, (node+1) << prefix_bits, begin)
        for offset in range(begin, end):
            key = ordered_faces[offset]
            middle, largest = (key >> node_bits) & node_mask, key & node_mask
            if middle in nodes and largest in nodes:
                yield key


def recover_coplanar_patches(surface, ambient, tolerance, limits):
    """Exchange diagonals while retaining patch outlines, orientation and area."""
    count = len(ambient)//4
    facet_count = sum(map(len, surface.faces.values()))//3
    node_count = len(surface.points)//3
    # Allow for four packed dictionary entries per cell plus the sorted
    # references and candidate list used when a patch needs replacement.
    limits.check(node_count, count, count*960 + facet_count*800 + node_count*170)
    vertices = [_point(surface.points, i) for i in range(node_count)]
    node_bits = (node_count-1).bit_length()
    node_mask = (1 << node_bits)-1
    owner_bits = node_count.bit_length()
    owner_mask = (1 << owner_bits)-1
    owners = {}
    for offset in range(0, len(ambient), 4):
        cell = ambient[offset:offset+4]
        for side, opposite in zip(TET_FACES, (3, 2, 0, 1)):
            key = _face_key((cell[j] for j in side), node_bits)
            previous = owners.get(key, 0)
            if previous >> owner_bits:
                raise MeshError('More than two ambient tetrahedra share a face.')
            owners[key] = (previous << owner_bits) | (cell[opposite]+1)

    tests_left = 4_000_000
    ordered_faces = None
    groups = {}
    for name, indices in surface.faces.items():
        triangles = list(zip(indices[::3], indices[1::3], indices[2::3]))
        recovered = groups[name] = array('I')
        for patch, origin, normal in _planar_components(triangles, vertices, tolerance):
            if all(_face_key(face, node_bits) in owners for face in patch):
                recovered.extend(node for face in patch for node in face)
                continue
            perimeter = _perimeter(patch)
            nodes = {node for face in patch for node in face}
            axis = max(range(3), key=lambda i: abs(normal[i]))
            u, v = (i for i in range(3) if i != axis)
            outline = [tuple((vertices[i][u]-origin[u], vertices[i][v]-origin[v]) for i in edge)
                       for edge in sorted(perimeter)]
            if ordered_faces is None:
                ordered_faces = sorted(owners)
            candidates = list(_patch_faces(ordered_faces, nodes, node_bits, node_mask))
            tests_left -= len(candidates) * len(outline)
            if tests_left < 0:
                raise MeshError("Coplanar boundary recovery exceeded its work budget.")
            replacement = []
            for key in candidates:
                packed_owners = owners[key]
                inside = _dot(_relative(vertices[(packed_owners & owner_mask)-1], origin), normal) < -tolerance
                second = (packed_owners >> owner_bits)-1
                if second >= 0:
                    inside += _dot(_relative(vertices[second], origin), normal) < -tolerance
                if inside != 1:
                    continue
                i, j, k = key >> (2*node_bits), (key >> node_bits) & node_mask, key & node_mask
                a, b, c = vertices[i], vertices[j], vertices[k]
                centroid = tuple(sum(point[i]-origin[i] for point in (a, b, c))/3 for i in (u, v))
                if not _inside(centroid, outline):
                    continue
                jacobian = _dot(triangle_normal(a, b, c), normal)
                if abs(jacobian) > tolerance**2:
                    replacement.append((i, j, k) if jacobian > 0 else (i, k, j))
            packed = array('I', (node for face in replacement for node in face))
            original = array('I', (node for face in patch for node in face))
            if (_perimeter(replacement) != perimeter or
                    not isclose(patch_area(surface.points, packed), patch_area(surface.points, original),
                                rel_tol=1e-8, abs_tol=tolerance**2)):
                raise CoplanarRecoveryError(f"Could not recover every coplanar constraint on CAD {name}.")
            recovered.extend(packed)
    volume = _validate_surface(surface.points, groups)
    if not isclose(volume, surface.signed_volume, rel_tol=1e-8):
        raise MeshError("Coplanar recovery changed the sampled CAD volume.")
    return CadSurface(surface.points, groups, volume)
