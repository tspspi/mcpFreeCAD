"""Checked Delaunay fallbacks with CAD boundary recovery."""

from array import array
from math import isclose

from .ambient_delaunay import tetrahedralize
from .cad_surface import CadSurface, capture_closed_surface, _validate_surface
from .cavity_classification import retain_interior
from .coplanar_constraints import CoplanarRecoveryError, recover_coplanar_patches
from .facet_recovery import recover_sampled_boundary
from .sweep import MeshError, TET_FACES, _point, encode_volume


class _UnrecoveredPlanarPatch(MeshError):
    pass


def _recover_planar_patches(shape, part, vector, surface, tetrahedra, tolerance, limits):
    count = len(tetrahedra) // 4
    limits.check(len(surface.points) // 3, count, 4 * count * 250)
    facets = set()
    for offset in range(0, len(tetrahedra), 4):
        cell = tetrahedra[offset:offset+4]
        facets.update(tuple(sorted(cell[i] for i in side)) for side in TET_FACES)
    facets = sorted(facets)
    nodes = [vector(*_point(surface.points, i)) for i in range(len(surface.points) // 3)]
    replacement = {}
    for number, face in enumerate(shape.Faces, 1):
        ids = array('I')
        area = 0.0
        normal = face.normalAt(0, 0)
        origin = face.CenterOfMass
        eligible = {i for i, point in enumerate(nodes)
                    if abs((point - origin).dot(normal)) <= tolerance}
        for indices in facets:
            if not all(index in eligible for index in indices):
                continue
            a, b, c = [nodes[index] for index in indices]
            cross = (b-a).cross(c-a)
            if cross.Length <= tolerance**2:
                continue
            polygon = part.Face(part.makePolygon([a, b, c, a]))
            if isclose(face.common(polygon).Area, polygon.Area, rel_tol=1e-8,
                       abs_tol=tolerance**2):
                ia, ib, ic = indices
                ids.extend((ia, ib, ic) if cross.dot(normal) > 0 else (ia, ic, ib))
                area += polygon.Area
        if not ids or not isclose(face.Area, area, rel_tol=1e-8, abs_tol=tolerance**2):
            raise _UnrecoveredPlanarPatch(
                f'Could not recover every constrained triangle on CAD Face{number}.')
        replacement[f'Face{number}'] = ids
    volume = _validate_surface(surface.points, replacement)
    if not isclose(volume, shape.Volume, rel_tol=1e-8):
        raise MeshError('The recovered planar CAD boundary volume differs from the original solid.')
    return CadSurface(surface.points, replacement, volume)


def _compact(points, interior, boundary):
    used = sorted(set(interior))
    mapping = {old: new for new, old in enumerate(used)}
    compact = array('d', (value for old in used for value in _point(points, old)))
    cells = (tuple(mapping[node] for node in interior[offset:offset+4])
             for offset in range(0, len(interior), 4))
    groups = {name: array('I', (mapping[node] for node in record)) for name, record in boundary.items()}
    return compact, cells, groups


def _encode(recovered, ambient, material_region, order, limits, min_size, max_size):
    interior = retain_interior(recovered, ambient, limits=limits)
    count = len(interior) // 4
    points, cells, groups = _compact(recovered.points, interior, recovered.faces)
    return encode_volume(points, cells, count, groups, ((material_region, 0, count),), {},
                         order=order, limits=limits, min_size=min_size, max_size=max_size)


def mesh_planar_shape(shape, part, *, deflection, material_region, order, limits,
                      min_size, max_size, tolerance):
    surface = capture_closed_surface(shape, deflection, limits=limits)
    # This fallback can recover planar patches through ambient face retriangulation.
    ambient = tetrahedralize(surface.points, limits=limits)
    vector = type(shape.Vertexes[0].Point)
    recovery = 'planar_patches'
    try:
        recovered = _recover_planar_patches(shape, part, vector, surface, ambient, tolerance, limits)
    except _UnrecoveredPlanarPatch:
        recovered, ambient = recover_sampled_boundary(surface, ambient=ambient,
                                                      limits=limits, min_size=min_size, max_size=max_size)
        recovery = 'sampled_constraints' if recovered is surface else 'sampled_segments'
        if recovered.facet_splits:
            recovery = 'sampled_facets'
    mesh = _encode(recovered, ambient, material_region, order, limits, min_size, max_size)
    return mesh, {"cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                  "meshing_method": "planar_delaunay_reference",
                  "boundary_recovery": recovery,
                  **({"crossing_edge_splits": recovered.crossing_edge_splits}
                     if recovered.crossing_edge_splits else {}),
                  **({"crossing_face_splits": recovered.crossing_face_splits}
                     if recovered.crossing_face_splits else {}),
                  "relative_volume_error": abs(mesh.volume - shape.Volume) / shape.Volume}


def mesh_sampled_shape(shape, *, deflection, material_region, order, limits,
                       min_size, max_size, tolerance):
    surface = capture_closed_surface(shape, deflection, limits=limits)
    volume_error = abs(surface.signed_volume - shape.Volume)
    if volume_error > deflection * shape.Area:
        raise MeshError("The sampled CAD boundary exceeds the volume approximation budget.")
    ambient = tetrahedralize(surface.points, limits=limits)
    recovery = 'coplanar_patches'
    try:
        recovered = recover_coplanar_patches(surface, ambient, tolerance, limits)
    except CoplanarRecoveryError:
        recovered, ambient = recover_sampled_boundary(surface, ambient=ambient,
                                                      limits=limits, min_size=min_size, max_size=max_size)
        recovery = 'sampled_constraints' if recovered is surface else 'sampled_segments'
        if recovered.facet_splits:
            recovery = 'sampled_facets'
    mesh = _encode(recovered, ambient, material_region, order, limits, min_size, max_size)
    return mesh, {"cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                  "meshing_method": "sampled_delaunay",
                  "boundary_recovery": recovery,
                  **({"crossing_edge_splits": recovered.crossing_edge_splits}
                     if recovered.crossing_edge_splits else {}),
                  **({"crossing_face_splits": recovered.crossing_face_splits}
                     if recovered.crossing_face_splits else {}),
                  "relative_volume_error": abs(mesh.volume - shape.Volume) / shape.Volume}
