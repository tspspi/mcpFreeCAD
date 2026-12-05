"""Tagged, checked surface constraints for a general volume mesher."""

from array import array
from dataclasses import dataclass
from itertools import product
from math import dist, floor, hypot, isfinite

from .sweep import Limits, MeshError, _jacobian, _point


_NEIGHBORS = tuple(product((-1, 0, 1), repeat=3))


@dataclass
class CadSurface:
    points: array
    faces: dict[str, array]
    signed_volume: float
    facet_splits: int = 0
    crossing_edge_splits: int = 0
    crossing_face_splits: int = 0


def triangle_normal(a, b, c):
    x, y, z = (value-origin for value, origin in zip(b, a))
    u, v, w = (value-origin for value, origin in zip(c, a))
    return y*w-z*v, z*u-x*w, x*v-y*u


def patch_area(points, indices):
    return sum(hypot(*triangle_normal(*(_point(points, node) for node in indices[offset:offset+3])))
               for offset in range(0, len(indices), 3)) / 2


def sampled_patch_error(points, groups, faces, part, vector):
    """Measure representative facet centroids against their source CAD patch."""
    error = 0.0
    for name, indices in groups.items():
        stride = max(1, (len(indices)//3)//16)
        for offset in range(0, len(indices), 3*stride):
            vertices = [_point(points, i) for i in indices[offset:offset+3]]
            point = tuple(sum(axis)/3 for axis in zip(*vertices))
            error = max(error, faces[name].distToShape(part.Vertex(vector(*point)))[0])
    return error


def cad_midpoint_projector(faces, part, vector, deflection):
    """Keep new nodes on their trimmed CAD face or shared CAD edge."""
    seams = {}
    projected = 0

    def project(point, names):
        nonlocal projected
        if len(names) == 1:
            face = faces[next(iter(names))]
            if type(face.Surface).__name__ == 'Plane':
                return point
            supports = (face,)
        else:
            seam = frozenset(names)
            if seam not in seams:
                regions = [faces[name] for name in sorted(seam)]
                edges = [edge for edge in regions[0].Edges
                         if all(any(edge.isSame(other) for other in region.Edges)
                                for region in regions[1:])]
                if not edges:
                    raise MeshError("The adjacent CAD patches have no shared edge for refinement.")
                seams[seam] = edges
            supports = seams[seam]
        vertex = part.Vertex(vector(*point))
        distance, nearest, _ = min((support.distToShape(vertex) for support in supports),
                                   key=lambda result: result[0])
        if not nearest or not isfinite(distance) or distance > deflection:
            raise MeshError("A boundary refinement node exceeds the CAD projection tolerance.")
        target = tuple(nearest[0][0])
        if not all(map(isfinite, target)):
            raise MeshError("CAD projection returned a nonfinite boundary node.")
        projected += 1
        return target

    return project, lambda: projected


def weld_point(points, cells, point, tolerance):
    key = tuple(floor(value / tolerance) for value in point)
    for dx, dy, dz in _NEIGHBORS:
        bucket = cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ())
        for index in bucket:
            if dist(_point(points, index), point) <= tolerance:
                return index
    index = len(points) // 3
    points.extend(point)
    cells.setdefault(key, []).append(index)
    return index


def _validate_surface(points, faces):
    # Closed, consistently oriented triangle shells use every edge once each way.
    edges = {}
    seen = set()
    volume = 0.0
    origin = _point(points, 0)
    for indices in faces.values():
        for offset in range(0, len(indices), 3):
            a, b, c = indices[offset:offset + 3]
            triangle = tuple(sorted((a, b, c)))
            if len(set(triangle)) != 3 or triangle in seen:
                raise MeshError('The CAD surface has a collapsed or duplicate triangle.')
            seen.add(triangle)
            volume += _jacobian(origin, *(_point(points, node) for node in (a, b, c))) / 6
            for first, last in ((a, b), (b, c), (c, a)):
                key = (min(first, last), max(first, last))
                orientation = 1 if first < last else -1
                forward, reverse = edges.get(key, (0, 0))
                edges[key] = (forward + (orientation == 1), reverse + (orientation == -1))
    invalid = sum(incidence != (1, 1) for incidence in edges.values())
    if invalid:
        raise MeshError(f'CAD surface triangulation has {invalid} open or inconsistently oriented edges.')
    if not isfinite(volume) or volume <= 0:
        raise MeshError('The oriented CAD surface has no positive enclosed volume.')
    return volume


def capture_closed_surface(shape, deflection, *, limits=Limits()):
    """Capture one solid's outward-oriented boundary, including cavity shells."""
    if not isfinite(deflection) or deflection <= 0:
        raise MeshError('CAD surface deflection must be a positive finite length.')
    if shape.isNull() or len(shape.Solids) != 1 or not shape.isValid():
        raise MeshError('Select one valid solid for surface recovery.')
    shape = shape.cleaned()
    faces = shape.Faces
    if not faces:
        raise MeshError('The selected CAD solid has no faces.')
    # Populate adjacent OCCT faces in one pass so they use the same edge mesh.
    shape.tessellate(deflection, True)
    tolerance = max(1e-9, shape.BoundBox.DiagonalLength * 1e-11)
    points = array('d')
    facets = {}
    cells = {}
    triangle_count = 0
    for face_number, face in enumerate(faces, 1):
        nodes, triangles = face.tessellate(deflection)
        if not triangles:
            raise MeshError(f'CAD Face{face_number} has no surface triangles.')
        triangle_count += len(triangles)
        limits.check(len(points) // 3 + len(nodes), triangle_count,
                     triangle_count * 950 + (len(points) // 3 + len(nodes)) * 320)
        mapping = array('I')
        for node in nodes:
            point = (node.x, node.y, node.z)
            if not all(map(isfinite, point)):
                raise MeshError('CAD surface triangulation contains a nonfinite point.')
            mapping.append(weld_point(points, cells, point, tolerance))
        facets[f'Face{face_number}'] = array('I', (mapping[node] for tri in triangles for node in tri))
    cells.clear()
    return CadSurface(points, facets, _validate_surface(points, facets))
