"""Use shared OCCT partition faces to mesh nonradial, single-material solids."""

from array import array
from collections import defaultdict
from itertools import combinations, islice
from math import acos, ceil, cos, dist, isclose, isfinite, pi, prod, sin

from .cad_surface import CadSurface, _validate_surface, cad_midpoint_projector, sampled_patch_error, weld_point
from .radial_constraints import RadialGeometryError, refine_constraint_edges, star_center
from .radial_quality import improve_fan_center
from .radial_volume import radial_fractions
from .sweep import MeshBudgetError, MeshError, _point, encode_volume
from .tetra_flips import improve_connectivity


_MAX_PLANES = 6
_MAX_SCOPED_CAVITIES = 8
_MAX_LOCAL_PLANES = 4*_MAX_SCOPED_CAVITIES - 1
_MAX_CAVITY_FRAMES = 6
_MAX_SCOPED_PIECES = 8*_MAX_SCOPED_CAVITIES
_MAX_SCOPED_FACES = 96*_MAX_SCOPED_CAVITIES
_MAX_TORUS_PLANES = 12
_MAX_PIECES = 32
_MAX_FACES = 256


class _NoCavitySeparator(RadialGeometryError):
    """The cavity projections overlap in all three frame axes."""


def _reverse_triangles(indices):
    return array('I', (node for a, b, c in zip(
        indices[::3], indices[1::3], indices[2::3]) for node in (a, c, b)))


def _perpendicular(normal):
    axis = min(range(3), key=lambda i: abs(normal[i]))
    tangent = type(normal)(*(int(i == axis) for i in range(3)))
    tangent = tangent - normal*tangent.dot(normal)
    tangent.normalize()
    return tangent


def _plane(part, domain, cut):
    point, normal = cut
    span = domain.DiagonalLength
    center = domain.Center
    center = center + normal*normal.dot(point-center)
    tangent = _perpendicular(normal)
    corner = center - span*(tangent + normal.cross(tangent))
    return part.makePlane(2*span, 2*span, corner, normal, tangent)


def _same_cut(cut, other, tolerance):
    point, normal = cut
    anchor, direction = other
    return (abs(normal.dot(direction)) >= 1-1e-12
            and abs(normal.dot(point-anchor)) <= tolerance)


def _axis_cut(piece, cuts, tolerance, placement, vector):
    bounds = ((piece.XMin, piece.XMax), (piece.YMin, piece.YMax), (piece.ZMin, piece.ZMax))
    for axis in sorted(range(3), key=lambda i: bounds[i][1]-bounds[i][0], reverse=True):
        low, high = bounds[axis]
        position = low + (high-low)/2
        direction = vector(*(int(i == axis) for i in range(3)))
        cut = placement.multVec(direction*position), placement.Rotation.multVec(direction)
        if high-low <= 32*tolerance or any(_same_cut(cut, other, tolerance) for other in cuts):
            continue
        return cut
    raise RadialGeometryError("No further CAD partition plane fits the unresolved fragment.")


def _planar_boundary_plane(face, tolerance, limits):
    geometry = face.Surface
    kind = type(geometry).__name__
    if kind not in {"Plane", "BSplineSurface"}:
        return None
    u0, u1, v0, v1 = face.ParameterRange
    u, v = (u0+u1)/2, (v0+v1)/2
    try:
        point, normal = face.valueAt(u, v), face.normalAt(u, v)
    except RuntimeError:
        return None
    if not normal.Length:
        return None
    if kind == "BSplineSurface":
        try:
            limits.check(0, 0, geometry.NbUPoles*geometry.NbVPoles*160)
        except MeshBudgetError:
            return None
        # A B-spline with a coplanar control net stays in that plane,
        # including after a rigid transform baked into its geometry.
        if any(abs(normal.dot(pole-point)) > tolerance
               for row in geometry.getPoles() for pole in row):
            return None
    return point, normal


def _concave_cylinder_cuts(faces, tolerance):
    cylinders = []
    for face in faces:
        geometry = face.Surface
        if type(geometry).__name__ != 'Cylinder' or geometry.Radius <= 64*tolerance:
            continue
        u0, u1, v0, v1 = face.ParameterRange
        weight = sin((u1-u0)/2)
        if weight <= 1e-10:
            continue
        u, v = (u0+u1)/2, (v0+v1)/2
        try:
            direction = face.valueAt(u, v)-geometry.Center
            normal = face.normalAt(u, v)
        except RuntimeError:
            continue
        radial = direction - direction.dot(geometry.Axis)*geometry.Axis
        if not radial.Length:
            continue
        radial.normalize()
        if radial.dot(normal) >= 0:
            continue
        # A periodic seam can split one rounded end into multiple faces.
        # Combine their angular integrals on the same cylindrical support.
        existing = next((entry for entry in cylinders
                         if abs(entry[0].Radius-geometry.Radius) <= tolerance
                         and abs(entry[0].Axis.dot(geometry.Axis)) >= 1-1e-12
                         and (entry[0].Center-geometry.Center).cross(geometry.Axis).Length <= tolerance),
                        None)
        if existing is None:
            cylinders.append([geometry, radial*weight])
        else:
            existing[1] = existing[1] + radial*weight
    for cylinder, direction in cylinders:
        if direction.Length <= 1e-10:
            continue
        direction.normalize()
        # Leave clearance from tangency so OCCT cuts each rounded end
        # through a finite section instead of touching its extreme edge.
        inset = max(64*tolerance, cylinder.Radius*.01)
        yield cylinder.Center + direction*(cylinder.Radius-inset), direction


def _ranked_boundary_planes(piece, candidates, cuts, tolerance):
    vertices = [vertex.Point for vertex in piece.Vertexes]
    margin = 32*tolerance

    def rank(cut):
        point, normal = cut
        distances = [normal.dot(vertex-point) for vertex in vertices]
        negative = [d for d in distances if d < -margin]
        positive = [d for d in distances if d > margin]
        if not negative or not positive:
            return (0, 0.)
        return min(len(negative), len(positive)), min(-min(negative), max(positive))

    planes = []
    for cut in candidates:
        if cut is None or any(_same_cut(cut, previous, tolerance) for previous in cuts):
            continue
        existing = next((plane for plane in planes if _same_cut(cut, plane[0], tolerance)), None)
        if existing is not None:
            existing[1] += 1
        else:
            balance = rank(cut)
            if balance[0]:
                planes.append([cut, 1, balance])
    return sorted(planes, key=lambda plane: (plane[1], plane[2]), reverse=True)


def _boundary_cut(piece, cuts, tolerance, limits):
    """Choose a crossing plane from planar re-entrant boundaries."""
    candidates = (_planar_boundary_plane(face, tolerance, limits) for face in piece.Faces)
    ranked = _ranked_boundary_planes(piece, candidates, cuts, tolerance)
    return ranked[0][0] if ranked else None


def _rounded_end_cut_plan(shape, tolerance):
    # Keep these levels tied to the original geometry. A previous cut can
    # clip a rounded end and change its apparent angular center.
    crowns = _concave_cylinder_cuts(shape.Faces, tolerance)
    ranked = _ranked_boundary_planes(shape, crowns, (), tolerance)
    return [cut for cut, count, _ in ranked[:2] if count >= 2]


def _local_bounds(shape, placement, *, tight=False):
    if not placement.isIdentity():
        shape = shape.copy()
        shape.Placement = placement.inverse()*shape.Placement
    return shape.optimalBoundingBox(False, False) if tight else shape.BoundBox


def _intervals(bounds):
    return ((bounds.XMin, bounds.XMax), (bounds.YMin, bounds.YMax), (bounds.ZMin, bounds.ZMax))


def _scope_plane(part, placement, vector, axis, position, scope):
    u, v = (axis+1)%3, (axis+2)%3
    corner = [bounds[0] for bounds in scope]
    corner[axis] = position
    point = placement.multVec(vector(*corner))
    normal = placement.Rotation.multVec(vector(*(int(i == axis) for i in range(3))))
    tangent = placement.Rotation.multVec(vector(*(int(i == u) for i in range(3))))
    dx, dy = scope[u][1]-scope[u][0], scope[v][1]-scope[v][0]
    return (point, normal), part.makePlane(dx, dy, point, normal, tangent)


def _padded_scope(domain):
    padding = domain.DiagonalLength*.1
    return tuple((low-padding, high+padding) for low, high in _intervals(domain))


def _split_scope(scope, axis, position):
    low, high = scope[axis]
    return (scope[:axis]+((low, position),)+scope[axis+1:],
            scope[:axis]+((position, high),)+scope[axis+1:])


def _scoped_exterior_cuts(shape, outer, part, placement, vector, tolerance, limits):
    """Split exterior concavities before opening the cavities inside each scope."""
    seeds = _rounded_end_cut_plan(outer, tolerance)
    if not seeds:
        seed = _boundary_cut(outer, (), tolerance, limits)
        if seed is None:
            return None
        seeds = [seed]
    x = seeds[0][1]
    transverse = ((face.Area, plane[1]) for face in outer.Faces
                  if (plane := _planar_boundary_plane(face, tolerance, limits)) is not None
                  and abs(plane[1].dot(x)) <= 1e-12)
    wall = max(transverse, key=lambda candidate: candidate[0], default=None)
    y = wall[1] if wall else _perpendicular(x)
    frame = type(placement)(placement.Base, type(placement.Rotation)(x, y, x.cross(y), 'XYZ'))
    scope = _padded_scope(_local_bounds(shape, frame, tight=True))
    inverse = frame.inverse()
    levels = sorted(inverse.multVec(point)[0] for point, normal in seeds
                    if abs(normal.dot(x)) >= 1-1e-12)
    cuts, planes = map(list, zip(*(_scope_plane(part, frame, vector, 0, level, scope)
                                  for level in levels)))
    leaves = []
    remaining = scope
    for level in levels:
        left, remaining = _split_scope(remaining, 0, level)
        leaves.append(left)
    leaves.append(remaining)
    return frame, cuts, planes, [scope]*len(cuts), leaves


def _split_cavity_scope(scope, shell, part, placement, vector, tolerance):
    bounds = _intervals(_local_bounds(shell, placement))
    center = placement.inverse().multVec(shell.CenterOfMass)
    planned, leaves = [], [scope]
    for axis, (low, high) in enumerate(bounds):
        position = center[axis]
        if not low+tolerance < position < high-tolerance:
            position = (low+high)/2
        planned.append(_scope_plane(part, placement, vector, axis, position, scope))
        leaves = [child for leaf in leaves for child in _split_scope(leaf, axis, position)]
    return planned, leaves


def _axis_aligned(normal):
    axis = max(range(3), key=lambda i: abs(normal[i]))
    return axis if abs(normal[axis]) >= 1-1e-12 else None


def _open_cavity_scope(scope, shell, part, placement, vector, tolerance, limits):
    """Prefer the exterior cap planes of a broad, shallow cavity."""
    bounds = _intervals(_local_bounds(shell, placement))
    inverse = placement.inverse()
    caps = defaultdict(float)
    for face in shell.Faces:
        candidate = _planar_boundary_plane(face, tolerance, limits)
        if candidate is None:
            continue
        point, normal = candidate
        axis = _axis_aligned(inverse.Rotation.multVec(normal))
        if axis is None:
            continue
        position = inverse.multVec(point)[axis]
        for side, extreme in enumerate(bounds[axis]):
            if abs(position-extreme) <= tolerance:
                caps[axis, side] += face.Area
    axis = max(range(3), key=lambda i: min(caps[i, 0], caps[i, 1]))
    low, high = bounds[axis]
    scope_low, scope_high = scope[axis]
    if (caps[axis, 0]+caps[axis, 1] > shell.Area/2 and min(caps[axis, 0], caps[axis, 1]) > 0
            and scope_low+tolerance < low and low+tolerance < high < scope_high-tolerance):
        lower, remaining = _split_scope(scope, axis, low)
        middle, upper = _split_scope(remaining, axis, high)
        planned = [_scope_plane(part, placement, vector, axis, position, scope)
                   for position in (low, high)]
        return planned, [lower, middle, upper]
    return _split_cavity_scope(scope, shell, part, placement, vector, tolerance)


def _scoped_axis_cut(piece, bounds, applicable, tolerance, placement, vector, limits):
    inverse_rotation = placement.Rotation.inverted()
    candidates = []
    for face in piece.Faces:
        candidate = _planar_boundary_plane(face, tolerance, limits)
        if candidate is None:
            continue
        point, normal = candidate
        axis = _axis_aligned(inverse_rotation.multVec(normal))
        if axis is not None:
            direction = vector(*(int(i == axis) for i in range(3)))
            candidates.append((point, placement.Rotation.multVec(direction)))
    ranked = _ranked_boundary_planes(piece, candidates, applicable, tolerance)
    cut = ranked[0][0] if ranked else _axis_cut(bounds, applicable, tolerance, placement, vector)
    normal = inverse_rotation.multVec(cut[1])
    axis = max(range(3), key=lambda i: abs(normal[i]))
    return axis, placement.inverse().multVec(cut[0])[axis]


def _cavity_separator(cavities, tolerance):
    candidates = []
    for axis in range(3):
        order = sorted(cavities, key=lambda void: void[1][axis][0])
        left_max = order[0][1][axis][1]
        for split in range(1, len(order)):
            right_min, right_max = order[split][1][axis]
            gap = right_min - left_max
            if gap > 8*tolerance:
                # Prefer balanced groups, then clearance from the cavities.
                balance = min(split, len(order)-split)
                candidates.append((balance, gap, axis, left_max + gap/2, order[:split], order[split:]))
            left_max = max(left_max, right_max)
    if not candidates:
        raise _NoCavitySeparator("The enclosed shells have no separating cut in this frame.")
    _, _, axis, position, left, right = max(candidates, key=lambda candidate: candidate[:2])
    return axis, position, left, right


def _local_cavity_cuts(shape, shells, part, placement, vector, tolerance):
    # Pad the outer frame. Interior sheet edges end exactly on separators.
    root = _padded_scope(_local_bounds(shape, placement))
    inverse = placement.inverse()
    cavities = [(inverse.multVec(shell.CenterOfMass), _intervals(_local_bounds(shell, placement)))
                for shell in shells]
    planned, leaves = [], []
    pending = [(root, cavities)]
    while pending:
        scope, group = pending.pop()
        if len(group) == 1:
            for axis, position in enumerate(group[0][0]):
                planned.append((*_scope_plane(part, placement, vector, axis, position, scope), scope))
            leaves.append(scope)
            continue
        axis, position, left, right = _cavity_separator(group, tolerance)
        planned.append((*_scope_plane(part, placement, vector, axis, position, scope), scope))
        left_scope, right_scope = _split_scope(scope, axis, position)
        pending.extend(((right_scope, right), (left_scope, left)))
    cuts, planes, scopes = map(list, zip(*planned))
    return cuts, planes, scopes, leaves


def _scope_contains(scope, intervals, tolerance):
    return all(a-tolerance <= low <= high <= b+tolerance
               for (a, b), (low, high) in zip(scope, intervals))


def _containing_scope(bounds, scopes, tolerance):
    intervals = _intervals(bounds)
    for scope in scopes:
        # A trimmed face and its recomputed box can each contribute CAD tolerance.
        if _scope_contains(scope, intervals, 2*tolerance):
            return scope
    raise RadialGeometryError("An unresolved fragment crosses its original cavity partition.")


def _principal_frame(solid, placement, principal):
    if not principal:
        return placement
    directions = tuple(principal.get(name+'AxisOfInertia') for name in ('First', 'Second', 'Third'))
    inverse = placement.Rotation.inverted()
    if any(axis is None for axis in directions) or all(
            _axis_aligned(inverse.multVec(axis)) is not None for axis in directions):
        return placement
    x, y, _ = directions
    rotation = type(placement.Rotation)(x, y, x.cross(y), 'XYZ')
    return type(placement)(solid.CenterOfMass, rotation)


def _cavity_frame(outer, placement, tolerance, limits):
    """Recover a useful basis when an import baked the housing rotation."""
    if any(abs(value) > 1e-12 for value in placement.Rotation.Q[:3]):
        return placement
    planes = [_planar_boundary_plane(face, tolerance, limits) for face in outer.Faces]
    if planes and all(plane is not None for plane in planes):
        x = planes[0][1]
        y = next((normal for _, normal in planes if abs(x.dot(normal)) <= 1e-12), None)
        if y is not None:
            axes = x, y, x.cross(y)
            if all(any(abs(normal.dot(axis)) >= 1-1e-12 for axis in axes) for _, normal in planes):
                if all(_axis_aligned(axis) is not None for axis in axes):
                    return placement
                rotation = type(placement.Rotation)(*axes, 'XYZ')
                return type(placement)(outer.CenterOfMass, rotation)
    return _principal_frame(outer, placement, getattr(outer, "PrincipalProperties", None))


def _overlapping_cavity_frame(cavity, placement):
    """Use the void's basis when it substantially tightens its projected bounds."""
    frame = _principal_frame(cavity, placement, getattr(cavity, "PrincipalProperties", None))
    if frame != placement:
        aligned = _intervals(_local_bounds(cavity, frame, tight=True))
        original = _intervals(_local_bounds(cavity, placement, tight=True))
        if prod(high-low for low, high in aligned) < .75*prod(high-low for low, high in original):
            return frame
    return placement


def _cavity_axis_frames(shells, placement, tolerance):
    """Try one frame per distinct line through two cavity centers."""
    centers = [shell.CenterOfMass for shell in shells]
    deltas = sorted((b-a for a, b in combinations(centers, 2)),
                    key=lambda delta: delta.Length, reverse=True)
    tried = []
    for delta in deltas:
        if delta.Length <= tolerance:
            continue
        x = delta / delta.Length
        if any(abs(x.dot(axis)) >= 1-1e-12 for axis in tried):
            continue
        tried.append(x)
        y = _perpendicular(x)
        rotation = type(placement.Rotation)(x, y, x.cross(y), 'XYZ')
        yield type(placement)(placement.Base, rotation)


def _plan_local_cavity_cuts(shape, shells, part, placement, vector, tolerance):
    if len(shells) > _MAX_SCOPED_CAVITIES:
        raise RadialGeometryError("The enclosed shells exceed the local CAD partition plane budget.")
    try:
        return placement, _local_cavity_cuts(shape, shells, part, placement, vector, tolerance)
    except _NoCavitySeparator:
        frames = _cavity_axis_frames(shells, placement, tolerance)
        for frame in islice(frames, _MAX_CAVITY_FRAMES):
            try:
                return frame, _local_cavity_cuts(shape, shells, part, frame, vector, tolerance)
            except _NoCavitySeparator:
                continue
        raise _NoCavitySeparator("The enclosed shells have no separating cut in the tested frames.") from None


def _toroidal_sectors(surface, angle):
    major, minor = surface.MajorRadius, surface.MinorRadius
    # In a wedge of half-angle a, a center at radius s sees the toroidal
    # wall when R-r < s*cos(a) and s < R+r. Leave some kernel clearance.
    radius = .8*minor
    cosine = (major-radius)/(major+radius)
    if cosine >= 1:
        raise RadialGeometryError("The torus is too thin for bounded partitioning.")
    return max(2, ceil(angle/(2*acos(cosine))))


def _toroidal_cuts(shape):
    faces = shape.Faces
    if len(faces) != 1 or type(faces[0].Surface).__name__ != 'Toroid':
        return []
    surface = faces[0].Surface
    if not 0 < surface.MinorRadius < surface.MajorRadius:
        return []
    count = _toroidal_sectors(surface, pi)
    if count > _MAX_TORUS_PLANES:
        raise RadialGeometryError("The torus exceeds the CAD partition plane budget.")
    axis = surface.Axis
    first = _perpendicular(axis)
    second = axis.cross(first)
    return [(surface.Center, first*cos(pi*i/count)+second*sin(pi*i/count)) for i in range(count)]


def _toroidal_arc_planes(shape, part, tolerance, *, minimum_angle=0.):
    """Partition a toroidal bend with two radial planar caps."""
    faces = shape.Faces
    walls = [face for face in faces if type(face.Surface).__name__ == 'Toroid']
    if len(faces) != 3 or len(walls) != 1:
        return []
    wall, = walls
    caps = [face for face in faces if type(face.Surface).__name__ == 'Plane']
    if len(caps) != 2:
        return []
    surface = wall.Surface
    u0, u1, v0, v1 = wall.ParameterRange
    angle = u1-u0
    if (not 0 < surface.MinorRadius < surface.MajorRadius or not 0 < angle < 2*pi - 1e-8
            or angle < minimum_angle
            or not isclose(v1-v0, 2*pi, rel_tol=0, abs_tol=1e-8)):
        return []
    center, axis = surface.Center, surface.Axis
    mid_v = (v0+v1)/2

    def radial_at(u):
        direction = wall.valueAt(u, mid_v)-center
        radial = direction - direction.dot(axis)*axis
        radial.normalize()
        return radial

    for parameter in (u0, u1):
        radial = radial_at(parameter)
        normal = radial.cross(axis)
        if not any(abs(cap.normalAt(0, 0).dot(normal)) >= 1-1e-10
                   and abs((cap.CenterOfMass-center).dot(normal)) <= 32*tolerance
                   and (cap.CenterOfMass-center).dot(radial) > 0 for cap in caps):
            return []
    sectors = _toroidal_sectors(surface, angle)
    if sectors-1 > _MAX_TORUS_PLANES:
        return []
    span = max(shape.BoundBox.DiagonalLength, 2*(surface.MajorRadius+surface.MinorRadius))
    origin = center - span*axis
    result = []
    for i in range(1, sectors):
        radial = radial_at(u0+angle*i/sectors)
        normal = radial.cross(axis)
        result.append(((center, normal), part.makePlane(span, 2*span, origin, normal, radial)))
    return result


def _partition(shape, planes, original_faces, *, max_pieces, max_faces):
    try:
        # Supplying the boundary faces as inputs gives the exact OCCT face
        # descendants alongside the solid and cutting-plane descendants.
        _, ancestry = shape.generalFuse(planes + original_faces)
    except RuntimeError as exc:
        raise RadialGeometryError("OCCT could not partition the solid.") from exc
    parts = ancestry[0]
    descendants = ancestry[1+len(planes):]
    if not 2 <= len(parts) <= max_pieces or any(piece.ShapeType != 'Solid' for piece in parts):
        raise RadialGeometryError("The CAD partition did not produce bounded solid fragments.")
    face_count = sum(len(piece.Faces) for piece in parts)
    if face_count > max_faces:
        raise RadialGeometryError(f"The CAD partition has {face_count} fragment faces, "
                                  f"exceeding the face budget of {max_faces}.")
    volume = shape.Volume
    if isclose(sum(piece.Volume for piece in parts), volume, rel_tol=1e-8):
        return parts, descendants, 'volume'
    # Mass integration of trimmed splines can vary after splitting. Certify the
    # cells from generalFuse through their boundary ancestry and the sampled
    # volume checks below, avoiding a second Boolean on coincident spline faces.
    return parts, descendants, 'cad_face_ancestry'


def _sample_partition(parts, part, deflection, limits, tolerance):
    # One OCCT tessellation populates the shared face and edge triangulations.
    part.makeCompound(parts).tessellate(deflection, True)
    points = array('d')
    buckets = {}
    registry = {}
    face_index = defaultdict(list)
    surfaces = []
    count = 0
    for piece in parts:
        local = {}
        for face in piece.Faces:
            if face.Orientation not in ('Forward', 'Reversed'):
                raise MeshError("The CAD partition contains an unoriented face.")
            candidates = face_index[face.hashCode()]
            match = next((name for name in candidates if face.isSame(registry[name][0])), None)
            if match is not None:
                original, indices, owners = registry[match]
                if owners == 2 or face.Orientation == original.Orientation or match in local:
                    raise MeshError("A CAD partition interface has invalid ownership or orientation.")
                local[match] = _reverse_triangles(indices)
                registry[match] = original, indices, 2
                count += len(indices)//3
                limits.check(len(points)//3, count, count*900)
                continue
            nodes, triangles = face.tessellate(deflection)
            if not triangles:
                raise MeshError("A CAD partition face has no surface triangles.")
            count += len(triangles)
            limits.check(len(points)//3+len(nodes), count, count*900+len(nodes)*320)
            mapping = array('I')
            for point in nodes:
                if not all(map(isfinite, point)):
                    raise MeshError("The CAD partition has a nonfinite surface node.")
                mapping.append(weld_point(points, buckets, tuple(point), tolerance))
            indices = array('I', (mapping[node] for tri in triangles for node in tri))
            name = len(registry)
            registry[name] = face, indices, 1
            candidates.append(name)
            local[name] = indices
        surfaces.append(CadSurface(points, local, _validate_surface(points, local)))
    return points, registry, surfaces, face_index


def _original_face_tags(original_faces, descendants, registry, face_index):
    exterior = {key for key, (_, _, owners) in registry.items() if owners == 1}
    tags = {}
    for index, (original, faces) in enumerate(zip(original_faces, descendants), 1):
        # OCCT can omit an unchanged input face from the split history.
        # It still has to match one exterior patch by exact topology identity.
        for face in faces or (original,):
            matches = [key for key in face_index.get(face.hashCode(), ())
                       if key in exterior and face.isSame(registry[key][0])]
            if len(matches) != 1 or matches[0] in tags:
                raise MeshError("A partition boundary patch does not map to a unique CAD face.")
            tags[matches[0]] = f'Face{index}'
    if tags.keys() != exterior:
        raise MeshError("The partition does not cover every original CAD boundary patch.")
    return tags


def _refine_surfaces(points, registry, surfaces, tags, size, local_sizes, limits, *, project=None):
    sectors, rounds = refine_constraint_edges(
        {(key,): indices for key, (_, indices, _) in registry.items()}, (points,),
        (lambda key: local_sizes.get(tags.get(key), size),), limits, project=project,
        weights={(key,): owners for key, (_, _, owners) in registry.items()})
    if not rounds:
        return 0
    for surface in surfaces:
        for key, original in surface.faces.items():
            refined = sectors[key,]
            surface.faces[key] = refined if original is registry[key][1] else _reverse_triangles(refined)
        refined_volume = _validate_surface(points, surface.faces)
        if project is None and not isclose(refined_volume, surface.signed_volume, rel_tol=1e-8):
            raise MeshError("Partition edge refinement changed the sampled fragment volume.")
        surface.signed_volume = refined_volume
    for key, (face, _, owners) in registry.items():
        registry[key] = face, sectors[key,], owners
    return rounds


def _radial_centers(parts, surfaces, seeds, vector, tolerance, limits):
    centers = []
    for piece, surface, seed in zip(parts, surfaces, seeds):
        try:
            center = star_center(surface, seed, tolerance, limits)
        except RadialGeometryError:
            return centers, piece
        if not piece.isInside(vector(*center), tolerance, False):
            return centers, piece
        centers.append(center)
    return centers, None


def _improve_single_layer_center(surface, center, tolerance, limits, size, layer_size):
    """Improve a fan while keeping its requested single radial layer."""
    if size is None and layer_size is None:
        return improve_fan_center(surface, center, tolerance, limits)

    nodes = {node for indices in surface.faces.values() for node in indices}
    # A last radial layer can absorb at most 1.5 times its nominal first
    # step, while the nominal global cap is still enforced.
    maximum_reach = min(size or float('inf'), 1.5 * (layer_size or float('inf')))

    def fits(point):
        reach = max(dist(_point(surface.points, node), point) for node in nodes)
        return (reach <= maximum_reach
                and len(radial_fractions(reach, layer_size, size, None, limits)) == 2)

    if not fits(center):
        return center
    try:
        trial = improve_fan_center(surface, center, tolerance, limits)
    except MeshBudgetError:
        return center
    return trial if fits(trial) else center


def _layered_fragments(points, surfaces, centers, size, layer_size, order, limits):
    center_start = len(points)//3
    points.extend(value for center in centers for value in center)
    fragments = []
    count = 0
    lookup_nodes = 0
    for center_id, (surface, center) in enumerate(zip(surfaces, centers), center_start):
        triangles = sum(len(indices)//3 for indices in surface.faces.values())
        offsets, lookup = [], {}
        if layer_size or size:
            nodes = sorted({node for indices in surface.faces.values() for node in indices})
            reach = max(dist(_point(points, node), center) for node in nodes)
            inward = radial_fractions(reach, layer_size, size, None, limits)
            inner = [1-fraction for fraction in reversed(inward[1:-1])]
            count += triangles * (1 + 3*len(inner))
            lookup_nodes += len(nodes) if inner else 0
            limits.check(len(points)//3 + len(nodes)*len(inner), count,
                         200*(lookup_nodes+len(nodes)) + (count*960 if order == 2 else 0))
            if inner:
                lookup = {node: i for i, node in enumerate(nodes)}
                for fraction in inner:
                    offsets.append(len(points)//3)
                    for node in nodes:
                        points.extend(a + fraction*(b-a) for a, b in zip(center, _point(points, node)))
        else:
            count += triangles
            limits.check(len(points)//3, count)
        fragments.append((surface, center_id, offsets, lookup))
    return fragments, count


def _partition_cells(fragments):
    for surface, center_id, offsets, lookup in fragments:
        for ids in surface.faces.values():
            for start in range(0, len(ids), 3):
                a, b, c = ids[start:start+3]
                if not offsets:
                    yield center_id, a, b, c
                    continue
                a, b, c = sorted((a, b, c))
                local = lookup[a], lookup[b], lookup[c]
                lower = tuple(offsets[0]+i for i in local)
                yield center_id, *lower
                for outer_layer in range(1, len(offsets)+1):
                    upper = ((a, b, c) if outer_layer == len(offsets)
                             else tuple(offsets[outer_layer]+i for i in local))
                    i, j, k = lower
                    u, v, w = upper
                    yield i, j, k, w
                    yield i, j, v, w
                    yield i, u, v, w
                    lower = upper


def _improve_partition_cells(fragments, points, count, growth, limits):
    packed = array('I')
    moves = 0
    for fragment in fragments:
        surface = fragment[0]
        # This pass operates on single-layer fans. If the optional index
        # cannot fit, keep the already certified fragment connectivity.
        local_count = sum(len(indices)//3 for indices in surface.faces.values())
        try:
            limits.check(len(points)//3, count+growth, 16*(count+growth) + 4800*(local_count+growth))
        except MeshError:
            cells = _partition_cells((fragment,))
        else:
            cells = list(_partition_cells((fragment,)))
            vertices = {node: _point(points, node) for node in {i for tet in cells for i in tet}}
            cells, changes = improve_connectivity(cells, vertices, growth=growth)
            delta = len(cells) - local_count
            count += delta
            growth -= delta
            moves += changes
        packed.extend(node for cell in cells for node in cell)
    return packed, moves


def mesh_partitioned_shape(shape, part, *, deflection, material_region, order, limits,
                           min_size, max_size, tolerance, size=None, layer_size=None, local_sizes=None,
                           arc_planes=None):
    """Partition a solid until every sampled fragment admits a radial fill."""
    # Copy the whole topology without cached triangles. Its face numbering
    # and shared subshapes serve as the source for the OCCT ancestry map.
    shape = shape.copy(False, False)
    original_faces = shape.Faces
    if len(original_faces) > _MAX_FACES:
        raise RadialGeometryError("The original solid exceeds the partition face-mapping budget.")
    local_sizes = local_sizes or {}
    if any(not isfinite(value) or value <= 0
           for value in (size, layer_size, *local_sizes.values()) if value is not None):
        raise MeshError("Mesh sizes must be positive finite lengths.")
    if set(local_sizes) - {f'Face{i}' for i in range(1, len(original_faces)+1)}:
        raise MeshError("Local sizes must target an original CAD face of the partitioned solid.")
    shape = shape.Solids[0]
    vector = type(shape.CenterOfMass)
    placement = shape.Placement
    domain = shape.BoundBox
    cuts = _toroidal_cuts(shape)
    planes, cut_scopes, scopes = [], [], []
    partition_plan = "toroidal" if cuts else "part_axes"
    if not cuts:
        if arc_planes is None:
            arc_planes = _toroidal_arc_planes(shape, part, tolerance)
        if arc_planes:
            cuts, planes = map(list, zip(*arc_planes))
            partition_plan = "toroidal_arc"
    max_planes = _MAX_TORUS_PLANES if cuts else _MAX_PLANES
    tight_scopes = False
    exterior_fallback = None
    if len(shape.Shells) > 1:
        shells = sorted((part.makeSolid(shell) for shell in shape.Shells),
                        key=lambda solid: solid.Volume, reverse=True)
        if len(shells)-1 <= _MAX_SCOPED_CAVITIES:
            exterior_fallback = shells[0]
        frame = _cavity_frame(shells[0], placement, tolerance, limits)
        if frame != placement:
            placement = frame
            partition_plan = "principal_axes"
        axis_counts = [0, 0, 0]
        for shell in shells[1:]:
            center = shell.CenterOfMass
            for axis in range(3):
                normal = placement.Rotation.multVec(vector(*(int(i == axis) for i in range(3))))
                cut = center, normal
                if all(not _same_cut(cut, other, tolerance) for other in cuts):
                    cuts.append(cut)
                    axis_counts[axis] += 1
        nested_bounds = False
        if len(shells) == 3:
            largest, smaller = (_intervals(_local_bounds(shell, placement)) for shell in shells[1:])
            nested_bounds = _scope_contains(largest, smaller, tolerance)
        if (nested_bounds or len(cuts) > max_planes
                or prod(count+1 for count in axis_counts) > 8*(len(shells)-1)):
            try:
                frame, (cuts, planes, cut_scopes, scopes) = _plan_local_cavity_cuts(
                    shape, shells[1:], part, placement, vector, tolerance)
            except _NoCavitySeparator:
                frame = _overlapping_cavity_frame(shells[1], placement)
                # The ordinary OCCT box can overhang oblique trimmed faces.
                tight_scopes = frame != placement
                placement = frame
                scope = _padded_scope(_local_bounds(shape, placement, tight=tight_scopes))
                planned, scopes = _open_cavity_scope(scope, shells[1], part, placement, vector,
                                                     tolerance, limits)
                cuts, planes = map(list, zip(*planned))
                cut_scopes = [scope]*len(planned)
                partition_plan = "overlapping_cavity_cuts"
                max_planes = _MAX_LOCAL_PLANES
            except RadialGeometryError:
                if len(cuts) > max_planes:
                    raise
            else:
                partition_plan = "local_cavity_cuts" if frame == placement else "local_cavity_axes"
                placement = frame
                max_planes = _MAX_LOCAL_PLANES
    use_boundary_planes = not cuts and len(shape.Shells) == 1
    if use_boundary_planes:
        cuts = _rounded_end_cut_plan(shape, tolerance)
        if cuts:
            partition_plan = "rounded_end_planes"
    if not cuts:
        cut = _boundary_cut(shape, cuts, tolerance, limits) if use_boundary_planes else None
        if cut is not None:
            partition_plan = "boundary_planes"
        cuts.append(cut or _axis_cut(_local_bounds(shape, placement), cuts, tolerance, placement, vector))
    if not planes:
        planes = [_plane(part, domain, cut) for cut in cuts]
    # Each scoped cavity has three cuts. Allow up to eight fragments
    # per cavity and room for the faces split by neighboring cut sheets.
    unresolved = shape
    weld_tolerance = max(1e-9, domain.DiagonalLength*1e-11)
    boundary_failure = None
    rounded_end_failure = None
    cavity_failure = None
    refinement_retries = 0
    while True:
        try:
            max_pieces = _MAX_SCOPED_PIECES if scopes else _MAX_PIECES
            max_faces = _MAX_SCOPED_FACES if scopes else _MAX_FACES
            subdivide_scopes = partition_plan in {"overlapping_cavity_cuts", "exterior_cavity_cuts"}
            parts, descendants, coverage = _partition(shape, planes, original_faces,
                                                       max_pieces=max_pieces, max_faces=max_faces)
            if subdivide_scopes:
                enclosed = next((piece for piece in parts if len(piece.Shells) > 1), None)
                if enclosed is not None:
                    if len(planes)+3 > max_planes:
                        raise RadialGeometryError("The enclosed shells exceed the local CAD partition plane budget.")
                    bounds = _local_bounds(enclosed, placement, tight=tight_scopes)
                    scope = _containing_scope(bounds, scopes, tolerance)
                    shells = sorted((part.makeSolid(shell) for shell in enclosed.Shells),
                                    key=lambda solid: solid.Volume, reverse=True)
                    planned, leaves = _split_cavity_scope(scope, shells[1], part, placement, vector, tolerance)
                    for cut, plane in planned:
                        cuts.append(cut)
                        planes.append(plane)
                        cut_scopes.append(scope)
                    scopes.remove(scope)
                    scopes.extend(leaves)
                    del parts, descendants, enclosed, shells
                    continue
            points, registry, surfaces, face_index = _sample_partition(parts, part, deflection,
                                                                       limits, weld_tolerance)
            seeds = (tuple(piece.CenterOfMass) for piece in parts)
            centers, unresolved = _radial_centers(parts, surfaces, seeds, vector, tolerance, limits)
            if unresolved is None:
                if len(descendants) != len(original_faces):
                    raise MeshError("OCCT returned an incomplete CAD face map for the partition.")
                tags = _original_face_tags(original_faces, descendants, registry, face_index)
                refinement = projected_nodes = 0
                if size or local_sizes:
                    project, projected = cad_midpoint_projector(
                        {key: record[0] for key, record in registry.items()}, part, vector, deflection)
                    refinement = _refine_surfaces(points, registry, surfaces, tags, size, local_sizes,
                                                  limits, project=project)
                    projected_nodes = projected()
                    del project, projected
                    if projected_nodes:
                        centers, unresolved = _radial_centers(
                            parts, surfaces, centers, vector, tolerance, limits)
                if unresolved is None:
                    break
                refinement_retries += 1
            del points, registry, surfaces, face_index, parts, descendants, seeds
            if len(planes) == max_planes:
                raise RadialGeometryError("The CAD partition did not recover all curved fragments.")
            bounds = _local_bounds(unresolved, placement, tight=tight_scopes)
            if scopes:
                scope = _containing_scope(bounds, scopes, tolerance)
                applicable = [cut for cut, previous in zip(cuts, cut_scopes)
                              if _scope_contains(previous, scope, tolerance)]
                if subdivide_scopes:
                    axis, position = _scoped_axis_cut(unresolved, bounds, applicable,
                                                      tolerance, placement, vector, limits)
                    scopes.remove(scope)
                    scopes.extend(_split_scope(scope, axis, position))
                else:
                    cut = _axis_cut(bounds, applicable, tolerance, placement, vector)
                    normal = placement.Rotation.inverted().multVec(cut[1])
                    axis = max(range(3), key=lambda i: abs(normal[i]))
                    position = placement.inverse().multVec(cut[0])[axis]
                cut, plane = _scope_plane(part, placement, vector, axis, position, scope)
                cut_scopes.append(scope)
            else:
                cut = _boundary_cut(unresolved, cuts, tolerance, limits) if use_boundary_planes else None
                if cut is None:
                    cut = _axis_cut(bounds, cuts, tolerance, placement, vector)
                elif partition_plan == "part_axes":
                    partition_plan = "boundary_planes"
                plane = _plane(part, domain, cut)
            cuts.append(cut)
            planes.append(plane)
            del unresolved
        except RadialGeometryError as error:
            if exterior_fallback is not None:
                exterior = _scoped_exterior_cuts(shape, exterior_fallback, part, placement, vector,
                                                 tolerance, limits)
                exterior_fallback = None
                if exterior is not None:
                    cavity_failure = str(error)
                    placement, cuts, planes, cut_scopes, scopes = exterior
                    partition_plan = "exterior_cavity_cuts"
                    tight_scopes = True
                    max_planes = _MAX_LOCAL_PLANES
                    continue
            if cavity_failure is not None:
                raise RadialGeometryError(f"{error} The earlier cavity plan reported {cavity_failure}") from error
            if partition_plan == "rounded_end_planes":
                rounded_end_failure = str(error)
                cut = _boundary_cut(shape, (), tolerance, limits)
                partition_plan = "boundary_planes" if cut is not None else "part_axes"
                cuts = [cut or _axis_cut(_local_bounds(shape, placement), (), tolerance, placement, vector)]
                planes = [_plane(part, domain, cuts[0])]
                continue
            if partition_plan != "boundary_planes":
                if boundary_failure is not None:
                    raise RadialGeometryError(
                        f"{error} The earlier boundary-plane plan reported {boundary_failure}") from error
                raise
            boundary_failure = str(error)
            use_boundary_planes = False
            partition_plan = "part_axes"
            cuts = [_axis_cut(_local_bounds(shape, placement), (), tolerance, placement, vector)]
            planes = [_plane(part, domain, cuts[0])]

    if coverage == 'cad_face_ancestry' and any(
            not shape.isInside(vector(*center), tolerance, False) for center in centers):
        raise MeshError("A certified partition center lies outside its source CAD solid.")
    boundary = {f'Face{i}': array('I') for i in range(1, len(original_faces)+1)}
    for key, tag in tags.items():
        boundary[tag].extend(registry[key][1])
    exterior_volume = _validate_surface(points, boundary)
    if not isclose(exterior_volume, sum(surface.signed_volume for surface in surfaces), rel_tol=1e-8):
        raise MeshError("The partition interfaces do not cancel within the sampled CAD boundary.")
    if abs(exterior_volume-shape.Volume) > deflection*shape.Area:
        raise MeshError("The partitioned CAD boundary exceeds the volume approximation budget.")
    witness = sampled_patch_error(points, boundary, dict(zip(boundary, original_faces)), part, vector)
    if witness > deflection:
        raise MeshError("The partition boundary witnesses exceed the sampled CAD approximation tolerance.")
    optimized = 0
    if min_size is None and max_size is None:
        for i, (piece, surface, center) in enumerate(zip(parts, surfaces, centers)):
            trial = _improve_single_layer_center(surface, center, tolerance, limits, size, layer_size)
            if trial != center and piece.isInside(vector(*trial), tolerance, False):
                centers[i] = trial
                optimized += 1
    fragments, count = _layered_fragments(points, surfaces, centers, size, layer_size, order, limits)
    cells = _partition_cells(fragments)
    swaps = 0
    if min_size is None and max_size is None and not (size or layer_size or local_sizes):
        try:
            side_count = sum(len(indices)//3 for indices in boundary.values())
            limits.check(len(points)//3, count,
                         12*side_count + count*(16 + (960 if order == 2 else 0)))
        except MeshError:
            pass
        else:
            growth = count//20
            # A closed fan has at most three distinct edges per cell:
            # 3F/2 outer edges and at most 3F/2 rays to the center.
            # A volume-preserving ring replacement adds one edge per net cell.
            nodes = len(points)//3 + (3*count+growth if order == 2 else 0)
            try:
                limits.check(nodes, count+growth,
                             12*side_count + (count+growth)*(16 + (960 if order == 2 else 0)))
            except MeshError:
                growth = 0
            packed, swaps = _improve_partition_cells(fragments, points, count, growth, limits)
            count = len(packed)//4
            cells = (packed[offset:offset+4] for offset in range(0, len(packed), 4))
    mesh = encode_volume(points, cells, count, boundary, ((material_region, 0, count),), {},
                         order=order, limits=limits, min_size=min_size, max_size=max_size)
    if not isclose(mesh.volume, exterior_volume, rel_tol=1e-8):
        raise MeshError("The partitioned tetrahedra do not fill the sampled CAD boundary.")
    return mesh, {"meshing_method": "partitioned_radial", "partition_pieces": len(parts),
                  "partition_plan": partition_plan,
                  **({"boundary_plane_fallback_reason": boundary_failure} if boundary_failure else {}),
                  **({"rounded_end_fallback_reason": rounded_end_failure} if rounded_end_failure else {}),
                  **({"cavity_partition_fallback_reason": cavity_failure} if cavity_failure else {}),
                  **({"partition_refinement_retries": refinement_retries} if refinement_retries else {}),
                  "partition_cad_coverage_check": coverage,
                  "partition_cut_planes": [
                      {"point_mm": tuple(point), "normal": tuple(normal),
                       **({"corners_mm": [tuple(vertex.Point) for vertex in plane.Vertexes]}
                          if scopes or partition_plan == "toroidal_arc" else {})}
                      for (point, normal), plane in zip(cuts, planes)],
                  "partition_optimized_centers": optimized,
                  "partition_connectivity_swaps": swaps,
                  "partition_surface_refinement_rounds": refinement,
                  "cad_projected_boundary_nodes": projected_nodes,
                  "partition_max_radial_layers": max(len(offsets)+1 for _, _, offsets, _ in fragments),
                  "partition_shared_faces": sum(owners == 2 for _, _, owners in registry.values()),
                  "partition_shared_triangles": sum(len(ids)//3 for _, ids, owners in registry.values()
                                                    if owners == 2),
                  "sampled_cad_witness_error_mm": witness,
                  "deflection_mm": deflection, "cad_volume_mm3": shape.Volume,
                  "relative_volume_error": abs(mesh.volume-shape.Volume)/shape.Volume}
