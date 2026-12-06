"""Recognize and sample CAD geometry for the first volume mesh family."""

from array import array
from functools import partial
from itertools import combinations
from math import ceil, isfinite, pi

from .revolved_volume import revolved_section, sweep_revolution
from .sweep import Limits, MeshBudgetError, MeshError, Segment, sweep


def _solid_geometry_only(shape, solids):
    for kind in ('Faces', 'Edges', 'Vertexes'):
        index = {}
        for solid in solids:
            for subshape in getattr(solid, kind):
                index.setdefault(subshape.hashCode(), []).append(subshape)
        if any(not any(item.isSame(other) for other in index.get(item.hashCode(), ()))
               for item in getattr(shape, kind)):
            return False
    return True


def _planar_normal(face):
    if type(face.Surface).__name__ != 'Plane':
        return None
    return face.normalAt(0, 0)


def _layer_count(height, layer_size, limits):
    if layer_size is None:
        return 1
    ratio = height / layer_size
    if not isfinite(ratio) or ratio > limits.max_elements // 3:
        raise MeshError("Element limit exceeded by axial sizing. Increase layer_size or the element limit.")
    return max(1, ceil(ratio))


def _extrusions(solid, tolerance):
    faces = solid.Faces
    planes = [(i, f, n) for i, f in enumerate(faces)
              if (n := _planar_normal(f)) is not None]
    volume = solid.Volume
    for (start, first, normal), (end, last, last_normal) in combinations(planes, 2):
        if normal.dot(last_normal) > -1 + 1e-10:
            continue
        vector = last.CenterOfMass - first.CenterOfMass
        if vector.Length <= tolerance or vector.dot(normal) >= 0:
            continue
        if vector.cross(normal).Length > tolerance:
            continue
        # The chosen profile and the original solid must occupy the same volume.
        # This rejects blind holes, tapers, and features between the end caps.
        prism = first.extrude(vector)
        if abs(prism.Volume - volume) > volume * 1e-8:
            continue
        if abs(solid.common(prism).Volume - volume) > volume * 1e-8:
            continue
        edges = []
        side_ids = set()
        for edge in first.Edges:
            neighbors = [i for i, face in enumerate(faces) if i not in (start, end)
                         and any(edge.isSame(other) for other in face.Edges)]
            if len(neighbors) != 1:
                break
            side_ids.add(neighbors[0])
            edges.append((edge, f'Face{neighbors[0] + 1}'))
        else:
            if side_ids | {start, end} == set(range(len(faces))):
                yield first, vector, (f'Face{start + 1}', f'Face{end + 1}'), edges


def _sample_cap(cap, edges, part, deflection, tolerance, limits):
    vertices, triangles = cap.cleaned().tessellate(deflection)
    limits.check(len(vertices) * 2, len(triangles) * 3, len(triangles) * 540 + len(edges) * 400)
    points = array('d', (value for vertex in vertices for value in (vertex.x, vertex.y, vertex.z)))
    connectivity = array('I')
    incidences = {}
    for a, b, c in triangles:
        connectivity.extend((a, b, c))
        for first, last in ((a, b), (b, c), (c, a)):
            key = (min(first, last), max(first, last))
            incidences[key] = incidences.get(key, 0) + 1
    boundary = {}
    for (first, last), count in incidences.items():
        if count != 1:
            continue
        a, b = vertices[first], vertices[last]
        start, end = part.Vertex(a), part.Vertex(b)
        candidates = [(edge, group) for edge, group in edges
                      if edge.distToShape(start)[0] <= tolerance and edge.distToShape(end)[0] <= tolerance]
        if len(candidates) > 1:
            midpoint = part.Vertex((a + b) * 0.5)
            ranked = sorted((edge.distToShape(midpoint)[0], group) for edge, group in candidates)
            if ranked[1][0] - ranked[0][0] <= tolerance:
                raise MeshError("A section boundary segment has an ambiguous CAD face.")
            group = ranked[0][1]
        elif candidates:
            group = candidates[0][1]
        else:
            raise MeshError("A section boundary segment has no matching CAD face.")
        boundary[(first, last)] = group
    if set(boundary.values()) != {group for _, group in edges}:
        raise MeshError("Section tessellation did not cover all CAD side faces.")
    return points, connectivity, boundary


def _cap_sides(solid, placed_cap, cap_edges, direction, low, high, origin, tolerance, prefix):
    faces = solid.Faces
    bottom = []
    top = []
    for i, face in enumerate(faces):
        normal = _planar_normal(face)
        if normal is None or abs(normal.dot(direction)) < 1 - 1e-10:
            continue
        at = (face.CenterOfMass - origin).dot(direction)
        if abs(at - low) <= tolerance:
            bottom.append(i)
        if abs(at - high) <= tolerance:
            top.append(i)
    if len(bottom) != 1 or len(top) != 1:
        return None
    bottom, top = bottom[0], top[0]
    side_groups = {}
    side_ids = set()
    moved_edges = placed_cap.Edges
    if len(moved_edges) != len(cap_edges):
        return None
    for (profile, group), moved in zip(cap_edges, moved_edges):
        if abs(profile.Length - moved.Length) > tolerance:
            return None
        matches = [edge for edge in faces[bottom].Edges
                   if abs(edge.Length - moved.Length) <= tolerance
                   and abs(edge.common(moved).Length - moved.Length) <= tolerance]
        if len(matches) != 1:
            return None
        neighbors = [i for i, face in enumerate(faces) if i not in (bottom, top)
                     and any(matches[0].isSame(edge) for edge in face.Edges)]
        if len(neighbors) != 1:
            return None
        side_ids.add(neighbors[0])
        side_groups[group] = f'{prefix}Face{neighbors[0] + 1}'
    if side_ids | {bottom, top} != set(range(len(faces))):
        return None
    return (f'{prefix}Face{bottom + 1}', f'{prefix}Face{top + 1}'), side_groups


def _stack_segments(solids, cap, vector, edges, tolerance, layer_size, material_regions, limits):
    origin = cap.CenterOfMass
    direction = vector / vector.Length
    rows = []
    for i, solid in enumerate(solids, 1):
        height = [(vertex.Point - origin).dot(direction) for vertex in solid.Vertexes]
        low, high = min(height), max(height)
        if low < -tolerance or high > vector.Length + tolerance or high - low <= tolerance:
            return None
        placed = cap.copy()
        placed.translate(direction * low)
        prism = placed.extrude(direction * (high - low))
        if abs(prism.Volume - solid.Volume) > solid.Volume * 1e-8:
            return None
        if abs(solid.common(prism).Volume - solid.Volume) > solid.Volume * 1e-8:
            return None
        name = f'Solid{i}'
        topology = _cap_sides(solid, placed, edges, direction, low, high, origin, tolerance, f'{name}/')
        if topology is None:
            return None
        rows.append((low, high, material_regions.get(name, name), *topology))
    segments = []
    prior = 0.0
    for low, high, region, cap_groups, side_groups in sorted(rows):
        if abs(low - prior) > tolerance:
            return None
        layers = _layer_count(high - low, layer_size, limits)
        segments.append(Segment(min(high / vector.Length, 1.0), layers, region, cap_groups, side_groups))
        prior = high
    if abs(prior - vector.Length) > tolerance:
        return None
    last = segments[-1]
    segments[-1] = Segment(1.0, last.layers, last.material_region, last.caps, last.side_groups)
    return segments


def mesh_shape(shape, part, *, deflection, material_region, material_regions=None, order=1,
               size=None, layer_size=None, local_sizes=None, min_size=None, max_size=None,
               limits=Limits()):
    if not isfinite(deflection) or deflection <= 0:
        raise MeshError("CAD tessellation deflection must be a positive finite length.")
    if layer_size is not None and (not isfinite(layer_size) or layer_size <= 0):
        raise MeshError("Layer size must be a positive finite length.")
    solids = shape.Solids
    if shape.isNull() or not 1 <= len(solids) <= 32:
        raise MeshError("Select a solid or a stack of up to 32 solid regions.")
    if not shape.isValid() or not isfinite(shape.Volume) or shape.Volume <= 0:
        raise MeshError("The selected object must contain valid nonempty CAD solids.")
    if not _solid_geometry_only(shape, solids):
        raise MeshError("Select an object whose geometry consists only of the solid regions.")
    tolerance = max(1e-7, shape.BoundBox.DiagonalLength * 1e-10)
    material_regions = {} if material_regions is None else material_regions
    if set(material_regions) - {f'Solid{i}' for i in range(1, len(solids) + 1)}:
        raise MeshError("Material assignments must name an existing SolidN.")
    if len(solids) == 1:
        candidate = next(_extrusions(shape, tolerance), None)
        if candidate is None:
            from .ambient_delaunay import DelaunayRecoveryError
            from .constrained_volume import mesh_planar_shape, mesh_sampled_shape
            from .facet_recovery import FacetRecoveryError
            from .partitioned_volume import _toroidal_arc_planes, mesh_partitioned_shape

            bounds = dict(deflection=deflection, order=order, limits=limits, min_size=min_size,
                          max_size=max_size, tolerance=tolerance,
                          material_region=material_regions.get('Solid1', material_region))
            from .axial_volume import axial_profile, mesh_axial_profile
            axial=axial_profile(shape,tolerance)
            if axial is not None:
                mesh,details=mesh_axial_profile(*axial,deflection=deflection,order=order,limits=limits,
                    min_size=min_size,max_size=max_size,size=size,layer_size=layer_size,
                    local_sizes=local_sizes,material_region=material_regions.get('Solid1',material_region))
                error=abs(mesh.volume-shape.Volume)
                if error>deflection*shape.Area:
                    raise MeshError('The stepped axial volume exceeds the CAD approximation budget.')
                return mesh,{**details,'cad_volume_mm3':shape.Volume,'deflection_mm':deflection,
                             'relative_volume_error':error/shape.Volume}
            revolved = revolved_section(shape, part, tolerance)
            if revolved is not None:
                section, curve, origin, axis = revolved
                points, triangles, boundary = _sample_cap(
                    section, [(curve, 'Face1')], part, deflection / 2, tolerance, limits)
                mesh = sweep_revolution(points, triangles, boundary, origin, axis,
                                        size=size, layer_size=layer_size,
                                        local_sizes=local_sizes or {}, **bounds)
                error = abs(mesh.volume - shape.Volume)
                if error > deflection * shape.Area:
                    raise MeshError('The revolved volume exceeds the CAD approximation budget.')
                return mesh, {"cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                              "meshing_method": "revolved_sweep", "sweep_layers": mesh.sweep_layers,
                  "local_size_groups": sorted(set(boundary.values())),
                              "relative_volume_error": error / shape.Volume}
            # The inner wall of an arc of half a turn or more contains
            # opposing tangent constraints, so it has no common radial center.
            arc_planes = _toroidal_arc_planes(shape, part, tolerance, minimum_angle=pi)
            if arc_planes:
                return mesh_partitioned_shape(shape, part, size=size, layer_size=layer_size,
                                              local_sizes=local_sizes, arc_planes=arc_planes, **bounds)
            sized = size is not None or layer_size is not None or bool(local_sizes)
            reference = None
            if any(_planar_normal(face) is None for face in shape.Faces):
                from .radial_constraints import RadialGeometryError
                from .radial_volume import mesh_radial_cavity, mesh_radial_solid

                radial = mesh_radial_solid if len(shape.Shells) == 1 else mesh_radial_cavity
                try:
                    return radial(shape, part, size=size, layer_size=layer_size,
                                  local_sizes=local_sizes, **bounds)
                except RadialGeometryError:
                    if not sized and len(shape.Faces) > 1 and len(shape.Shells) < 3:
                        reference = mesh_sampled_shape
            elif not sized:
                reference = partial(mesh_planar_shape, part=part)
            reference_failure = None
            if reference is not None:
                try:
                    return reference(shape, **bounds)
                except (FacetRecoveryError, DelaunayRecoveryError, MeshBudgetError) as error:
                    reference_failure = str(error)
            try:
                mesh, details = mesh_partitioned_shape(
                    shape, part, size=size, layer_size=layer_size, local_sizes=local_sizes, **bounds)
            except MeshError as error:
                if reference_failure is None:
                    raise
                raise MeshError(f"{error} Delaunay attempt: {reference_failure}") from error
            if reference_failure is not None:
                details = {**details, "delaunay_fallback_reason": reference_failure}
            return mesh, details
        cap, vector, caps, edges = candidate
        layers = _layer_count(vector.Length, layer_size, limits)
        segments = None
        material_region = material_regions.get('Solid1', material_region)
    else:
        combined = solids[0].multiFuse(solids[1:]).removeSplitter()
        if len(combined.Solids) != 1:
            raise MeshError("Solid regions must be a connected extrusion stack.")
        for cap, vector, caps, edges in _extrusions(combined, tolerance):
            segments = _stack_segments(solids, cap, vector, edges, tolerance, layer_size,
                                       material_regions, limits)
            if segments is not None:
                break
        else:
            raise MeshError("Solid regions must share a common swept cross-section along one axis.")
        layers = sum(segment.layers for segment in segments)
        mapped = {}
        for face, size_value in (local_sizes or {}).items():
            groups = {group for segment in segments for group, actual in segment.side_groups.items()
                      if actual == face}
            if not groups:
                raise MeshError("Local sizes in a region stack must name a side face such as Solid1/Face3.")
            for group in groups:
                mapped[group] = min(mapped.get(group, size_value), size_value)
        local_sizes = mapped
    points, triangles, boundary = _sample_cap(cap, edges, part, deflection, tolerance, limits)
    mesh = sweep(points, triangles, boundary, (vector.x, vector.y, vector.z),
                 caps=caps, material_region=material_region, layers=layers, order=order,
                 size=size, local_sizes=local_sizes, limits=limits, segments=segments,
                 min_size=min_size, max_size=max_size)
    return mesh, {"cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                  "meshing_method": "straight_sweep",
                  "sweep_layers": mesh.sweep_layers,
                  "local_size_groups": sorted(set(boundary.values()) if segments is None else
                                              {name for segment in segments for name in segment.side_groups.values()}),
                  "relative_volume_error": abs(mesh.volume - shape.Volume) / shape.Volume}
