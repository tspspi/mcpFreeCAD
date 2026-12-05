"""Conforming periodic sweeps of a closed meridian around an external axis."""

from array import array
from math import asin, ceil, cos, isclose, isfinite, pi, sin, sqrt

from .sweep import (MeshBudgetError, MeshError, _point, _prism_cells, _refine,
                    _validate_section, encode_volume, validate_edge_sizes)


def revolved_section(shape, part, tolerance):
    if len(shape.Faces) != 1:
        return None
    face = shape.Faces[0]
    surface = face.Surface
    if type(surface).__name__ != 'SurfaceOfRevolution':
        return None
    u0, u1, v0, v1 = face.ParameterRange
    if not isclose(u1 - u0, 2 * pi, rel_tol=1e-10):
        return None
    try:
        curve = surface.BasisCurve.toShape(v0, v1)
        if not curve.isClosed():
            return None
        section = part.Face(part.Wire([curve]))
    except part.OCCError:
        return None
    if not section.isValid() or type(section.Surface).__name__ != 'Plane':
        return None
    origin, axis = surface.Location, surface.Direction
    span = section.BoundBox.DiagonalLength
    center = section.CenterOfMass
    normal = section.normalAt(0, 0)
    if abs(normal.dot(axis)) * span > tolerance or abs(normal.dot(center - origin)) > tolerance:
        return None
    axis_center = origin + axis * axis.dot(center - origin)
    axis_line = part.makeLine(axis_center - axis * span, axis_center + axis * span)
    if curve.distToShape(axis_line)[0] <= tolerance:
        return None
    return section, curve, origin, axis


def sweep_revolution(points, triangles, boundary, origin, axis, *, deflection,
                     material_region, order, size, layer_size, local_sizes, limits,
                     min_size, max_size, tolerance):
    _validate_section(points, triangles, boundary)
    validate_edge_sizes(min_size, max_size)
    if set(local_sizes) - {'Face1'}:
        raise MeshError('Local sizes must target an original CAD face of the revolved solid.')
    if any(not isfinite(value) or value <= 0
           for value in (size, *local_sizes.values()) if value is not None):
        raise MeshError('Mesh sizes must be positive finite lengths.')

    vector = type(origin)
    delta = vector(*_point(points, 0)) - origin
    radial = delta - axis * delta.dot(axis)
    radial.normalize()
    tangent = axis.cross(radial)
    largest_radius = 0.
    for offset in range(0, len(points), 3):
        delta = vector(*points[offset:offset + 3]) - origin
        radius = delta.dot(radial)
        if radius <= tolerance or abs(delta.dot(tangent)) > tolerance:
            raise MeshError('The revolved cross-section must lie on one side of its axis.')
        largest_radius = max(largest_radius, radius)

    # Reserve half the deflection for sampling the meridian. The angular
    # error is the sagitta at the largest sampled radius.
    half_angle = 2 * asin(sqrt(min(0.25, deflection / (4 * largest_radius))))
    side_size = local_sizes.get('Face1')
    section_cap = max_size / sqrt(2) if max_size is not None else None
    side_cap = side_size / sqrt(2) if side_size is not None else None
    for cap in (layer_size, section_cap, side_cap):
        if cap is not None:
            half_angle = min(half_angle, asin(min(1., cap / (2 * largest_radius))))
    if half_angle <= 0. or pi / half_angle > limits.max_elements // 3:
        raise MeshBudgetError('Element limit exceeded by angular sweep spacing.')
    layers = max(4, ceil(pi / half_angle))
    count = len(triangles) * layers
    limits.check(len(points) // 3 * layers, count)
    if section_cap is not None:
        size = min(size, section_cap) if size is not None else section_cap
    if side_cap is not None:
        side_cap = min(side_cap, section_cap) if section_cap is not None else side_cap
    section_limits = {'Face1': side_cap} if side_cap is not None else {}
    triangles, boundary = _refine(points, triangles, boundary, layers, size, section_limits, limits)
    stride = len(points) // 3
    count = len(triangles) * layers
    # Each sector adds one angular edge per profile node, and one section
    # edge plus one swept diagonal per profile edge. Twice the profile edge
    # count is the triangle edge incidence count plus the boundary edge count.
    unique_edges = (stride + len(triangles) + len(boundary)) * layers
    midpoints = unique_edges if order == 2 else 0
    limits.check(stride * layers + midpoints, count, 24 * len(boundary) * layers + 160 * midpoints)

    meridian = array('d')
    for index in range(stride):
        delta = vector(*_point(points, index)) - origin
        meridian.extend((delta.dot(radial), delta.dot(axis)))
    swept = array('d')
    surface = array('I')
    for layer in range(layers):
        angle = 2 * pi * layer / layers
        direction = radial * cos(angle) + tangent * sin(angle)
        for offset in range(0, len(meridian), 2):
            radius, height = meridian[offset:offset + 2]
            swept.extend(origin + direction * radius + axis * height)
        lower = layer * stride
        upper = ((layer + 1) % layers) * stride
        for a, b in boundary:
            surface.extend((lower + a, lower + b, upper + b,
                            lower + a, upper + b, upper + a))

    def cells():
        for layer in range(layers):
            yield from _prism_cells(triangles, layer * stride, ((layer + 1) % layers) * stride)

    return encode_volume(swept, cells(), count, {'Face1': surface}, ((material_region, 0, count),), {},
                         order=order, limits=limits, min_size=min_size, max_size=max_size,
                         layers=layers, unique_edges=unique_edges)
