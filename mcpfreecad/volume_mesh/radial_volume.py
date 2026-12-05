"""Conforming radial layers for star-shaped curved solids and enclosed cavities."""

from array import array
from math import dist, isclose, isfinite

from .cad_surface import (
    CadSurface, _validate_surface, cad_midpoint_projector, capture_closed_surface, patch_area, sampled_patch_error,
)
from .radial_constraints import (
    RadialGeometryError, group_sectors, overlay_planar_enclosure, overlay_sampled_shells,
    refine_constraint_edges, star_center,
)
from .radial_projection import surface_projector
from .sweep import MeshError, _edge, _jacobian, _point, _subdivision, encode_volume, validate_edge_sizes


def _face_names(original, shell):
    names = []
    for face in shell.Faces:
        ids = [f'Face{i}' for i, original_face in enumerate(original, 1)
               if face.isSame(original_face)]
        if len(ids) != 1:
            raise MeshError("The cavity mesh could not identify a unique source CAD face.")
        names.append(ids[0])
    return names


def _enclosure(shape, part, tolerance):
    if len(shape.Shells) != 2:
        raise RadialGeometryError("The radial cavity mesher requires exactly two shells.")
    outer, cavity = sorted((part.makeSolid(shell) for shell in shape.Shells),
                           key=lambda solid: solid.Volume, reverse=True)
    if not isclose(outer.Volume - cavity.Volume, shape.Volume, rel_tol=1e-8):
        raise RadialGeometryError("The CAD shell volumes do not certify a radial cavity.")
    geometry = cavity.Faces[0].Surface
    center = (geometry.Center if len(cavity.Faces) == 1 and type(geometry).__name__ == 'Sphere'
              else cavity.CenterOfMass)
    if any(type(face.Surface).__name__ != 'Plane' for face in outer.Faces):
        return outer, cavity, center, False
    if not cavity.isInside(center, tolerance, False) or not outer.isInside(center, tolerance, False):
        raise RadialGeometryError("No interior radial center exists for this cavity.")
    points = [vertex.Point for vertex in outer.Vertexes]
    for face in outer.Faces:
        normal = face.normalAt(0, 0)
        anchor = face.CenterOfMass
        if any((point - anchor).dot(normal) > tolerance for point in points):
            return outer, cavity, center, False
    return outer, cavity, center, True


def _sample_shell(cavity, deflection, limits):
    surface = capture_closed_surface(cavity, deflection * .25, limits=limits)
    if abs(surface.signed_volume - cavity.Volume) > deflection * .25 * cavity.Area:
        raise MeshError("The sampled CAD shell failed its volume approximation check.")
    return surface


def _validate_star_surface(cavity, center, deflection, limits):
    if len(cavity.Faces) == 1 and type(cavity.Faces[0].Surface).__name__ == 'Sphere':
        return None
    surface = _sample_shell(cavity, deflection, limits)
    origin = (center.x, center.y, center.z)
    for indices in surface.faces.values():
        for offset in range(0, len(indices), 3):
            triangle = [_point(surface.points, node) for node in indices[offset:offset+3]]
            if _jacobian(origin, *triangle) <= 0:
                raise RadialGeometryError("The sampled CAD shell is not star-shaped from its radial center.")
    return surface


def _ray_projection(cavity, center, part, tolerance):
    vector = type(center)
    face = cavity.Faces[0]
    surface = face.Surface
    if type(surface).__name__ == 'Sphere':
        def sphere(point):
            direction = vector(*point) - center
            intersection = center + direction * (surface.Radius / direction.Length)
            return tuple(intersection)
        return sphere

    def project(point):
        endpoint = vector(*point)
        ray = part.makeLine(center, endpoint)
        section = ray.section(face)
        distances = []
        for vertex in section.Vertexes:
            if all((vertex.Point - other).Length > tolerance for other in distances):
                distances.append(vertex.Point)
        if section.Edges or len(distances) != 1:
            raise MeshError("A radial ray must cross the curved CAD cavity exactly once.")
        if (distances[0] - endpoint).Length <= tolerance:
            raise MeshError("The curved cavity touches the outer enclosure.")
        return tuple(distances[0])
    return project


def _average(*points):
    return tuple(sum(values) / len(values) for values in zip(*points))


def _adaptive_surface(outer, faces, project, inner_name, deflection, size, local_sizes, max_size, limits, *,
                      bound_template=True):
    inner = array('d')
    for offset in range(0, len(outer), 3):
        inner.extend(project(tuple(outer[offset:offset+3])))
    inner_goal = local_sizes.get(inner_name, size)
    cap = None if max_size is None else max_size / 2
    projections = {}
    centroid_checks = {}
    for iteration in range(limits.max_refinements + 1):
        count = sum(len(indices) for indices in faces.values()) // 3
        limits.check(len(outer)//3, count * 3,
                     count * 950 + len(projections) * 520 + len(centroid_checks) * 240)
        marked = {}
        maximum_error = 0.0
        for group, indices in faces.items():
            outer_goal = local_sizes.get(group, size)
            if bound_template and cap:
                outer_goal = min(outer_goal, cap) if outer_goal else cap
            cavity_goal = min(inner_goal, cap) if inner_goal and cap else inner_goal or cap
            for offset in range(0, len(indices), 3):
                nodes = indices[offset:offset+3]
                edges = [_edge(nodes[i], nodes[j]) for i, j in ((0, 1), (1, 2), (2, 0))]
                outer_triangle = [_point(outer, node) for node in nodes]
                inner_triangle = [_point(inner, node) for node in nodes]
                for (i, j), edge in zip(((0, 1), (1, 2), (2, 0)), edges):
                    if edge in marked:
                        continue
                    ray = _average(outer_triangle[i], outer_triangle[j])
                    hit = projections.get(edge)
                    if hit is None:
                        hit = project(ray)
                        projections[edge] = hit
                    error = dist(hit, _average(inner_triangle[i], inner_triangle[j]))
                    maximum_error = max(maximum_error, error)
                    if (error > deflection
                            or (outer_goal and dist(outer_triangle[i], outer_triangle[j]) > outer_goal)
                            or (cavity_goal and dist(inner_triangle[i], inner_triangle[j]) > cavity_goal)):
                        marked[edge] = ray
                if any(edge in marked for edge in edges):
                    continue
                key = tuple(nodes)
                error = centroid_checks.get(key)
                if error is None:
                    error = dist(project(_average(*outer_triangle)), _average(*inner_triangle))
                    centroid_checks[key] = error
                maximum_error = max(maximum_error, error)
                if error > deflection:
                    for i, j in ((0, 1), (1, 2), (2, 0)):
                        edge = _edge(nodes[i], nodes[j])
                        marked[edge] = _average(outer_triangle[i], outer_triangle[j])
        if not marked:
            return inner, faces, maximum_error, iteration
        if iteration == limits.max_refinements:
            raise MeshError("Cavity sizing exceeds the radial refinement limit.")
        new_count = count + 2 * len(marked)
        limits.check(len(outer)//3 + len(marked), new_count * 3,
                     new_count * 950 + len(projections) * 520 + len(centroid_checks) * 240)
        midpoints = {}
        for edge, ray in sorted(marked.items()):
            midpoints[edge] = len(outer) // 3
            outer.extend(ray)
            inner.extend(projections.pop(edge))
        refined = {}
        for group, indices in faces.items():
            refined[group] = cells = array('I')
            for offset in range(0, len(indices), 3):
                for triangle in _subdivision(tuple(indices[offset:offset+3]), midpoints):
                    cells.extend(triangle)
        faces = refined
    raise AssertionError("unreachable radial refinement state")


def _fractions(outer, inner, first_size, nominal_size, max_size, limits):
    length = max(dist(_point(outer, i), _point(inner, i)) for i in range(len(outer)//3))
    return radial_fractions(length, first_size, nominal_size, max_size, limits)


def radial_fractions(length, first_size, nominal_size, max_size, limits):
    if length <= 0:
        raise MeshError("The radial region has no positive thickness.")
    cap = nominal_size or length
    if max_size:
        cap = min(cap, max_size / 2)
    if cap <= 0 or length / cap > limits.max_elements // 3:
        raise MeshError("Element limit exceeded by cavity layer sizing.")
    step = min(first_size or cap, cap) / length
    cap /= length
    values = [0.0]
    while values[-1] < 1:
        if len(values) >= limits.max_elements // 3 or step <= 0:
            raise MeshError("Element limit exceeded by cavity layer sizing.")
        left = 1 - values[-1]
        if left <= min(1.5 * step, cap):
            values.append(1.0)
        elif left <= 2 * step:
            values.append(values[-1] + left * .5)
        else:
            values.append(values[-1] + step)
        step = min(cap, 1.6 * step)
    return values


def _assemble(inner, outer, sectors, fractions, order, region, min_size, max_size, limits):
    stride = len(inner) // 3
    layers = len(fractions) - 1
    triangle_count = sum(len(indices) for indices in sectors.values()) // 3
    count = triangle_count * layers * 3
    limits.check(stride * (layers + 1), count, count * (120 + (960 if order == 2 else 0)))
    points = array('d')
    for fraction in fractions:
        points.extend(a + fraction * (b-a) for a, b in zip(inner, outer))
    boundary = {group: array('I', (node + stride * layers for node in indices))
                for group, indices in group_sectors(sectors, 1).items()}
    for group, indices in group_sectors(sectors, 0).items():
        boundary[group] = array('I', (node for a, b, c in zip(indices[::3], indices[1::3], indices[2::3])
                                       for node in (a, c, b)))
    enclosed = _validate_surface(points, boundary)

    def cells():
        for lower in range(0, stride * layers, stride):
            upper = lower + stride
            for indices in sectors.values():
                for offset in range(0, len(indices), 3):
                    a, b, c = sorted(indices[offset:offset+3])
                    yield lower+a, lower+b, lower+c, upper+c
                    yield lower+a, lower+b, upper+b, upper+c
                    yield lower+a, upper+a, upper+b, upper+c

    volume = encode_volume(points, cells(), count, boundary, ((region, 0, count),), {},
                           order=order, limits=limits, min_size=min_size, max_size=max_size)
    if not isclose(volume.volume, enclosed, rel_tol=1e-8):
        raise MeshError("The radial cells do not fill the recovered CAD boundaries.")
    return volume


def _refine_curved_surface(cavity, center, part, tolerance, outer, faces, inner_name,
                           deflection, size, local_sizes, max_size, limits, *, bound_template=True):
    sample = _validate_star_surface(cavity, center, deflection, limits)
    exact = _ray_projection(cavity, center, part, tolerance)
    project = exact if sample is None else surface_projector(sample, center, tolerance, limits)
    target_error = deflection if sample is None else deflection * .75
    inner, faces, chord_error, refinements = _adaptive_surface(
        outer, faces, project, inner_name, target_error, size, local_sizes, max_size, limits,
        bound_template=bound_template)
    witness_error = 0.0
    if sample is not None:
        count = len(inner) // 3
        for node in range(0, count, max(1, count // 24)):
            witness_error = max(witness_error, dist(exact(_point(outer, node)), _point(inner, node)))
        if witness_error > deflection * .25:
            raise MeshError("The curved surface witnesses exceed the CAD surface sampling tolerance.")
    return inner, faces, chord_error, refinements, witness_error


def _maximum_boundary_edge(points, faces):
    return max(dist(_point(points, indices[i+a]), _point(points, indices[i+b]))
               for indices in faces.values() for i in range(0, len(indices), 3)
               for a, b in ((0, 1), (1, 2), (2, 0)))


def _validate_sizes(size, local_sizes):
    values = tuple(local_sizes.values()) + (() if size is None else (size,))
    if any(not isfinite(value) or value <= 0 for value in values):
        raise MeshError("Mesh sizes must be positive finite lengths.")


def _size_target(group, default, local_sizes, max_size):
    size = local_sizes.get(group, default)
    return min(size, max_size/2) if size and max_size else size or (max_size/2 if max_size else None)


def _curved_cavity_patches(outer, cavity, center, part, tolerance, deflection,
                           size, local_sizes, max_size, limits, outer_names, inner_names):
    sample = _validate_star_surface(cavity, center, deflection, limits)
    planes = []
    for name, face in zip(outer_names, outer.Faces):
        normal = face.normalAt(0, 0)
        planes.append((name, tuple(normal), (face.CenterOfMass - center).dot(normal)))
    sample_groups = {name: sample.faces[f'Face{i}'] for i, name in enumerate(inner_names, 1)}
    inner, outside, sectors = overlay_planar_enclosure(
        CadSurface(sample.points, sample_groups, sample.signed_volume),
        tuple(center), planes, tolerance, limits)

    def target(group):
        return _size_target(group, size, local_sizes, max_size)

    sectors, refinements = refine_constraint_edges(sectors, (inner, outside), (target, target), limits)
    inner_groups = group_sectors(sectors, 0)
    outer_groups = group_sectors(sectors, 1)
    if not isclose(_validate_surface(inner, inner_groups), sample.signed_volume, rel_tol=1e-8):
        raise MeshError("Recovered cavity facets do not match the sampled CAD cavity.")
    if not isclose(_validate_surface(outside, outer_groups), outer.Volume, rel_tol=1e-8):
        raise MeshError("Recovered outer facets do not fill the CAD enclosure.")
    for name in inner_names:
        if not isclose(patch_area(inner, inner_groups[name]), patch_area(sample.points, sample_groups[name]),
                       rel_tol=1e-8, abs_tol=tolerance**2):
            raise MeshError(f"Recovered cavity group {name} has incomplete patch coverage.")
    for name, face in zip(outer_names, outer.Faces):
        if not isclose(patch_area(outside, outer_groups[name]), face.Area, rel_tol=1e-8,
                       abs_tol=tolerance**2):
            raise MeshError(f"Recovered enclosure group {name} has incomplete patch coverage.")
    witness = sampled_patch_error(inner, inner_groups, dict(zip(inner_names, cavity.Faces)), part, type(center))
    if witness > deflection:
        raise MeshError("Recovered cavity patches exceed the sampled CAD approximation tolerance.")
    return inner, outside, sectors, refinements, witness


def _sampled_cavity_patches(outer, cavity, center, part, tolerance, deflection,
                            size, local_sizes, max_size, limits, outer_names, inner_names):
    cavity_sample = _sample_shell(cavity, deflection, limits)
    enclosure_sample = _sample_shell(outer, deflection, limits)
    inner_sample = CadSurface(cavity_sample.points, dict(zip(inner_names, cavity_sample.faces.values())),
                              cavity_sample.signed_volume)
    outer_sample = CadSurface(enclosure_sample.points, dict(zip(outer_names, enclosure_sample.faces.values())),
                              enclosure_sample.signed_volume)
    shift = len(inner_sample.points)//3
    joined = inner_sample.points + outer_sample.points
    joined_faces = dict(inner_sample.faces)
    joined_faces.update({name: array('I', (node+shift for node in indices))
                         for name, indices in outer_sample.faces.items()})
    shared = star_center(CadSurface(joined, joined_faces, 0), tuple(center), tolerance, limits)
    del joined, joined_faces
    vector = type(center)
    if not cavity.isInside(vector(*shared), tolerance, False) or not outer.isInside(vector(*shared), tolerance, False):
        raise RadialGeometryError("The common radial center lies outside its CAD shells.")
    shared = vector(*shared)
    if len(inner_names) == 1:
        inner_name, = inner_names
        outside = outer_sample.points[:]
        project = surface_projector(inner_sample, shared, tolerance, limits)
        inner, faces, chord_error, refinements = _adaptive_surface(
            outside, outer_sample.faces, project, inner_name, deflection * .75,
            size, local_sizes, max_size, limits)
        sectors = {(inner_name, name): indices for name, indices in faces.items()}
        recovery = {'boundary_recovery': 'projected_cavity',
                    'sampled_cavity_chord_error_mm': chord_error}
    else:
        inner, outside, sectors = overlay_sampled_shells(
            inner_sample, outer_sample, tuple(shared), tolerance, limits)

        def target(group):
            return _size_target(group, size, local_sizes, max_size)

        sectors, refinements = refine_constraint_edges(sectors, (inner, outside), (target, target), limits)
        recovery = {'boundary_recovery': 'paired_sampled_shells'}
    errors = []
    for label, points, groups, sample, solid, names in (
        ('cavity', inner, group_sectors(sectors, 0), inner_sample, cavity, inner_names),
        ('enclosure', outside, group_sectors(sectors, 1), outer_sample, outer, outer_names),
    ):
        recovered = _validate_surface(points, groups)
        if label == 'cavity' and len(inner_names) == 1:
            if abs(recovered - sample.signed_volume) > chord_error * solid.Area:
                raise MeshError("The projected cavity exceeds its sampled volume tolerance.")
        else:
            if not isclose(recovered, sample.signed_volume, rel_tol=1e-8):
                raise MeshError(f"Recovered {label} facets do not match the sampled CAD shell.")
            for name in names:
                if not isclose(patch_area(points, groups[name]), patch_area(sample.points, sample.faces[name]),
                               rel_tol=1e-8, abs_tol=tolerance**2):
                    raise MeshError(f"Recovered {label} group {name} has incomplete patch coverage.")
        recovery[f'relative_{label}_volume_error'] = abs(recovered-solid.Volume)/solid.Volume
        errors.append(sampled_patch_error(points, groups, dict(zip(names, solid.Faces)), part, type(shared)))
    witness = max(errors)
    if witness > deflection:
        raise MeshError("Recovered curved patches exceed the sampled CAD approximation tolerance.")
    return inner, outside, sectors, refinements, witness, recovery


def mesh_radial_cavity(shape, part, *, deflection, material_region, order, size, layer_size,
                       local_sizes, min_size, max_size, tolerance, limits):
    validate_edge_sizes(min_size, max_size)
    outer, cavity, center, planar = _enclosure(shape, part, tolerance)
    original = shape.Faces
    outer_names = _face_names(original, outer)
    inner_names = _face_names(original, cavity)
    local_sizes = local_sizes or {}
    if set(local_sizes) - (set(outer_names) | set(inner_names)):
        raise MeshError("Local sizes must name a CAD face of the radial domain.")
    _validate_sizes(size, local_sizes)
    diagnostics = {}
    if not planar:
        inner, outside, sectors, refinements, witness_error, recovery = _sampled_cavity_patches(
            outer, cavity, center, part, tolerance, deflection,
            size, local_sizes, max_size, limits, outer_names, inner_names)
        diagnostics.update(recovery)
    elif len(inner_names) == 1:
        inner_name, = inner_names
        surface = capture_closed_surface(outer, deflection, limits=limits)
        outside = surface.points
        faces = {name: surface.faces[f'Face{i}'] for i, name in enumerate(outer_names, 1)}
        inner, faces, chord_error, refinements, witness_error = _refine_curved_surface(
            cavity, center, part, tolerance, outside, faces, inner_name, deflection, size,
            local_sizes, max_size, limits)
        sectors = {(inner_name, name): indices for name, indices in faces.items()}
        diagnostics.update(cavity_face=inner_name, sampled_cavity_chord_error_mm=chord_error)
    else:
        inner, outside, sectors, refinements, witness_error = _curved_cavity_patches(
            outer, cavity, center, part, tolerance, deflection,
            size, local_sizes, max_size, limits, outer_names, inner_names)
    near_wall = [local_sizes[name] for name in inner_names if name in local_sizes]
    fractions = _fractions(outside, inner, layer_size or (min(near_wall) if near_wall else None),
                           size, max_size, limits)
    mesh = _assemble(inner, outside, sectors, fractions, order, material_region,
                     min_size, max_size, limits)
    volume_error = abs(mesh.volume - shape.Volume)
    area = cavity.Area if planar else cavity.Area + outer.Area
    if volume_error > max(deflection * area, tolerance ** 3):
        raise MeshError("The recovered curved cavity volume exceeds the CAD approximation budget.")
    if planar:
        diagnostics['relative_cavity_volume_error'] = volume_error / cavity.Volume
    longest_ray = max(dist(_point(outside, i), _point(inner, i)) for i in range(len(inner)//3))
    return mesh, {**diagnostics, "cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                  "meshing_method": "radial_curved_cavity", "radial_layers": len(fractions)-1,
                  "cavity_faces": inner_names, "surface_refinement_rounds": refinements,
                  "cavity_boundary_max_edge_mm": _maximum_boundary_edge(inner, group_sectors(sectors, 0)),
                  "first_radial_layer_max_mm": longest_ray * fractions[1],
                  "last_radial_layer_max_mm": longest_ray * (1-fractions[-2]),
                  "sampled_cad_witness_error_mm": witness_error,
                  "relative_volume_error": volume_error / shape.Volume}


def mesh_radial_solid(shape, part, *, deflection, material_region, order, size, layer_size,
                      local_sizes, min_size, max_size, tolerance, limits):
    validate_edge_sizes(min_size, max_size)
    local_sizes = local_sizes or {}
    names = {f'Face{i}' for i in range(1, len(shape.Faces)+1)}
    if set(local_sizes) - names:
        raise MeshError("Local sizes must target a CAD face on the curved shell.")
    _validate_sizes(size, local_sizes)
    geometry = shape.Faces[0].Surface
    center = (geometry.Center if len(names) == 1 and type(geometry).__name__ == 'Sphere'
              else shape.Solids[0].CenterOfMass)
    if len(names) == 1:
        if not shape.isInside(center, tolerance, False):
            raise RadialGeometryError("The curved solid has no usable radial center.")
        span = shape.BoundBox.DiagonalLength
        vector = type(center)
        template = part.makeBox(2*span, 2*span, 2*span, center-vector(span, span, span))
        surface = capture_closed_surface(template, deflection, limits=limits)
        target = local_sizes.get('Face1', size)
        sizes = {'Face1': target} if target is not None else {}
        template_faces = {f'template-{name}': group for name, group in surface.faces.items()}
        wall, template_faces, chord_error, refinements, witness_error = _refine_curved_surface(
            shape, center, part, tolerance, surface.points, template_faces, 'Face1', deflection,
            None, sizes, max_size, limits, bound_template=False)
        faces = {'Face1': array('I', (node for group in template_faces.values() for node in group))}
        diagnostics = {"sampled_surface_chord_error_mm": chord_error}
    else:
        sample = _sample_shell(shape, deflection, limits)
        center = type(center)(*star_center(sample, tuple(center), tolerance, limits))
        if not shape.isInside(center, tolerance, False):
            raise RadialGeometryError("The sampled radial center lies outside the curved CAD solid.")
        wall = sample.points

        def target(group):
            return _size_target(group, size, local_sizes, max_size)

        source = {f'Face{i}': face for i, face in enumerate(shape.Faces, 1)}
        project, projected = cad_midpoint_projector(source, part, type(center), deflection)
        sectors, refinements = refine_constraint_edges(
            {(name,): indices for name, indices in sample.faces.items()}, (wall,), (target,), limits, project=project)
        faces = group_sectors(sectors, 0)
        witness_error = sampled_patch_error(wall, faces, source, part, type(center))
        if witness_error > deflection:
            raise MeshError("Recovered surface patches exceed the sampled CAD approximation tolerance.")
        diagnostics = {"cad_projected_boundary_nodes": projected()}
    origin = tuple(center)
    if any(_jacobian(origin, *(_point(wall, node) for node in indices[offset:offset+3])) <= 0
           for indices in faces.values() for offset in range(0, len(indices), 3)):
        raise MeshError("A refined boundary triangle reversed its radial orientation.")
    pole = array('d', origin) * (len(wall)//3)
    inward = _fractions(wall, pole, layer_size or min(local_sizes.values(), default=size),
                        size, max_size, limits)
    fractions = [1-fraction for fraction in reversed(inward[:-1])]
    stride = len(wall)//3
    triangles = array('I', (node for group in faces.values() for node in group))
    count = (len(triangles)//3) * (1 + 3 * (len(fractions)-1))
    limits.check(1 + stride * len(fractions), count, count * (120 + (960 if order == 2 else 0)))
    points = array('d', origin)
    for fraction in fractions:
        points.extend(a + fraction * (b-a) for a,b in zip(pole, wall))
    last = 1 + (len(fractions)-1)*stride
    boundary = {group: array('I', (last+node for node in indices)) for group, indices in faces.items()}
    enclosed = _validate_surface(points, boundary)

    def cells():
        for offset in range(0, len(triangles), 3):
            a,b,c = sorted(triangles[offset:offset+3])
            yield 0,1+a,1+b,1+c
        for lower in range(1, last, stride):
            upper = lower+stride
            for offset in range(0, len(triangles), 3):
                a,b,c = sorted(triangles[offset:offset+3])
                yield lower+a,lower+b,lower+c,upper+c
                yield lower+a,lower+b,upper+b,upper+c
                yield lower+a,upper+a,upper+b,upper+c

    mesh = encode_volume(points, cells(), count, boundary, ((material_region, 0, count),), {},
                         order=order, limits=limits, min_size=min_size, max_size=max_size)
    if not isclose(mesh.volume, enclosed, rel_tol=1e-8):
        raise MeshError("The radial cells do not fill the recovered CAD surface.")
    volume_error = abs(mesh.volume - shape.Volume)
    if volume_error > max(deflection * shape.Area, tolerance ** 3):
        raise MeshError("The recovered curved solid exceeds the CAD approximation budget.")
    return mesh, {**diagnostics, "cad_volume_mm3": shape.Volume, "deflection_mm": deflection,
                  "meshing_method": "radial_curved_solid", "radial_layers": len(fractions),
                  "radial_center_mm": tuple(center),
                  "surface_refinement_rounds": refinements,
                  "boundary_max_edge_mm": _maximum_boundary_edge(wall, faces),
                  "sampled_cad_witness_error_mm": witness_error,
                  "relative_volume_error": volume_error / shape.Volume}
