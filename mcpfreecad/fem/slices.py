"""Bounded planar cuts through native tetrahedral result display meshes."""

from array import array
from math import atan2, hypot, isfinite
from types import SimpleNamespace

from .quantities import ContractError
from ..volume_mesh.sweep import TET_EDGES


# Corner tetrahedra and a deterministic subdivision of the central octahedron.
# All four original faces share the corresponding midpoint subdivision.
_SUBTETS = {
    4: ((0, 1, 2, 3),),
    10: ((0, 4, 6, 7), (1, 4, 5, 8), (2, 6, 5, 9), (3, 7, 8, 9),
         (4, 9, 5, 6), (4, 9, 6, 7), (4, 9, 7, 8), (4, 9, 8, 5)),
}


def _dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def _subtract(a, b):
    return tuple(x-y for x, y in zip(a, b))


def _plane(plane):
    if not isinstance(plane, dict) or set(plane)-{'origin_mm', 'normal', 'tolerance_mm'}:
        raise ContractError('Slice plane needs origin_mm and normal.')
    origin, normal = plane.get('origin_mm'), plane.get('normal')
    for v in (origin, normal):
        if (not isinstance(v, list) or len(v) != 3
                or any(type(x) not in (int, float) or not isfinite(x) for x in v)):
            raise ContractError('Slice plane coordinates must be finite triples.')
    length = hypot(*normal)
    if not isfinite(length) or length == 0:
        raise ContractError('Slice plane normal must be nonzero and finite.')
    tolerance = plane.get('tolerance_mm', 1e-9)
    if type(tolerance) not in (float, int) or not isfinite(tolerance) or tolerance < 0:
        raise ContractError('Slice plane tolerance must be finite and nonnegative.')
    return tuple(origin), tuple(v/length for v in normal), tolerance


def prepare_slice(mesh, points, scalars, metadata, plane, *, max_triangles=200000):
    """Cut a tetrahedral display mesh using piecewise linear interpolation.

    For tet10, cut eight linear subtetrahedra using all ten display nodes.
    The returned scalars interpolate the already selected scalar display values.
    Element colors preserve the original element's constant display reduction.
    """
    if type(max_triangles) is not int or not 1 <= max_triangles <= 1000000:
        raise ContractError('Slice triangle budget must be within 1..1000000.')
    origin, normal, tolerance = _plane(plane)
    tangent = _cross(normal, (1,0,0) if abs(normal[0]) < .8 else (0,1,0))
    tangent = tuple(v/hypot(*tangent) for v in tangent)
    bitangent = _cross(normal, tangent)
    distances = array('d', (_dot(_subtract(points[i:i+3], origin), normal)
                            for i in range(0, len(points), 3)))
    if not all(map(isfinite, distances)):
        raise ContractError('Slice distances are nonfinite.')
    output_points, output_cells, output_values = array('d'), array('I'), array('d')
    vertex_ids, emitted = {}, set()
    nodal = metadata['display_association'] == 'node'
    width = mesh.element_width
    count = mesh.manifest['elements']['count']

    def vertex(a, b):
        if a == b:
            t = 0.
        else:
            # Canonical edge orientation eliminates roundoff differences
            # between adjacent cells sharing the same intersection.
            a, b = min(a, b), max(a, b)
            t = distances[a]/(distances[a]-distances[b])
        xyz = tuple((1-t)*points[3*a+i]+t*points[3*b+i] for i in range(3))
        offset = _dot(_subtract(xyz, origin), normal)
        xyz = tuple(x-offset*n for x, n in zip(xyz, normal))
        value = (1-t)*scalars[a]+t*scalars[b] if nodal else 0.
        return (a,b), xyz, value

    for element in range(count):
        cell = mesh.elements[element*width:(element+1)*width]
        ds = [distances[node] for node in cell]
        if min(ds) > tolerance or max(ds) < -tolerance:
            continue
        for subtet in _SUBTETS[width]:
            nodes = [cell[i] for i in subtet]
            signs = [0 if abs(distances[i]) <= tolerance else (1 if distances[i] > 0 else -1)
                     for i in nodes]
            if all(sign == 0 for sign in signs):
                raise ContractError('Slice tolerance collapses a tetrahedron onto the plane.')
            hits = [vertex(node, node) for node, sign in zip(nodes, signs) if sign == 0]
            hits.extend(vertex(nodes[a], nodes[b]) for a,b in TET_EDGES if signs[a]*signs[b] == -1)
            if len(hits) < 3:
                continue
            center = tuple(sum(hit[1][i]/len(hits) for hit in hits) for i in range(3))
            hits.sort(key=lambda hit: atan2(_dot(_subtract(hit[1], center), bitangent),
                                             _dot(_subtract(hit[1], center), tangent)))
            # Canonical start also makes the triangulation repeatable.
            first = min(range(len(hits)), key=lambda i: hits[i][0])
            hits = hits[first:]+hits[:first]
            for j in range(1, len(hits)-1):
                tri = (hits[0], hits[j], hits[j+1])
                identity = tuple(sorted(hit[0] for hit in tri))
                if identity in emitted:
                    continue
                area2 = _dot(_cross(_subtract(tri[1][1], tri[0][1]),
                                    _subtract(tri[2][1], tri[0][1])), normal)
                if area2 <= 0:
                    continue
                if len(output_cells)//3 >= max_triangles:
                    raise ContractError('Slice exceeds its triangle budget.')
                emitted.add(identity)
                for key, xyz, value in tri:
                    if key not in vertex_ids:
                        vertex_ids[key] = len(output_points)//3
                        output_points.extend(xyz)
                        if nodal:
                            output_values.append(value)
                    output_cells.append(vertex_ids[key])
                if not nodal:
                    output_values.append(scalars[element])
    if not output_cells:
        raise ContractError('Slice plane does not intersect a positive-area mesh section.')
    triangles = len(output_cells)//3
    display = SimpleNamespace(node_count=len(output_points)//3, element_width=3,
                              elements=output_cells,
                              manifest={'source': mesh.manifest.get('source', {}),
                                        'elements': {'count': triangles}})
    metadata = {**metadata, 'slice': {'origin_mm': list(origin), 'normal': list(normal),
                 'tolerance_mm': tolerance, 'triangle_count': triangles, 'node_count': display.node_count,
                 'geometry': 'tet10_eight_linear_subtetrahedra' if width == 10 else 'tet4_linear',
                 'interpolation': 'piecewise_linear_scalar_samples' if nodal else 'constant_element_display_value',
                 'coincident_face_policy': 'first_element_in_mesh_order'},
                 'actual_display_range': [min(output_values), max(output_values)]}
    return display, output_points, output_values, metadata
