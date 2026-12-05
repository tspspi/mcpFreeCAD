"""Conforming tetrahedral subdivision of a straight extrusion."""

from array import array
from dataclasses import dataclass, replace
from math import ceil, dist, hypot, isfinite, sqrt


class MeshError(ValueError):
    """The input cannot be meshed within the supported geometry or limits."""


class MeshBudgetError(MeshError):
    """The proposed mesh or scratch storage exceeds a request limit."""


@dataclass(frozen=True)
class Limits:
    max_nodes: int = 500_000
    max_elements: int = 500_000
    max_bytes: int = 192 * 1024 * 1024
    max_refinements: int = 12

    def check(self, nodes, elements, scratch_bytes=0):
        # Account for the largest connectivity (tet10) and the resident scratch
        # estimates before growing any arrays or indices.
        if nodes > self.max_nodes:
            raise MeshBudgetError("Node limit exceeded. Increase the element size or node limit.")
        if elements > self.max_elements:
            raise MeshBudgetError("Element limit exceeded. Increase the element size or element limit.")
        if 24 * nodes + 44 * elements + scratch_bytes > self.max_bytes:
            raise MeshBudgetError("Mesh memory budget exceeded. Increase the element size or memory budget.")


@dataclass
class Mesh:
    order: int
    points: array
    elements: array
    boundary: dict[str, array]
    material_runs: tuple
    interfaces: dict
    minimum_jacobian: float
    minimum_mean_ratio: float
    volume: float
    minimum_edge: float
    maximum_edge: float
    sweep_layers: int

    @property
    def node_count(self):
        return len(self.points) // 3

    @property
    def element_width(self):
        return 4 if self.order == 1 else 10

    @property
    def element_count(self):
        return len(self.elements) // self.element_width


@dataclass(frozen=True)
class Segment:
    """A material segment ending at a fraction of the full sweep."""

    end: float
    layers: int
    material_region: str
    caps: tuple[str, str]
    side_groups: dict[str, str]


# CalculiX/Abaqus ten-node order: 12, 23, 31, 14, 24, 34.
TET_EDGES = ((0, 1), (1, 2), (2, 0), (0, 3), (1, 3), (2, 3))
# Positive tetrahedron oriented outward; CalculiX labels these S1 to S4.
TET_FACES = ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3))


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _face_key(vertices, node_bits):
    a, b, c = sorted(vertices)
    return (a << (2*node_bits)) | (b << node_bits) | c


def _point(points, index):
    offset = 3 * index
    return tuple(points[offset:offset + 3])


def _distance(a, b):
    return hypot(*(x - y for x, y in zip(a, b)))


def _subdivision(vertices, marked):
    a, b, c = vertices
    mids = [marked.get(_edge(a, b)), marked.get(_edge(b, c)), marked.get(_edge(c, a))]
    count = sum(mid is not None for mid in mids)
    if count == 0:
        return (vertices,)
    if count == 3:
        ab, bc, ca = mids
        return ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))
    if count == 1:
        start = next(i for i, mid in enumerate(mids) if mid is not None)
        a, b, c = (vertices[(start + i) % 3] for i in range(3))
        m = mids[start]
        return ((a, m, c), (m, b, c))
    start = (mids.index(None) + 1) % 3
    a, b, c = (vertices[(start + i) % 3] for i in range(3))
    ab, bc = mids[start], mids[(start + 1) % 3]
    return ((a, ab, c), (ab, bc, c), (ab, b, bc))


def _refine(points, triangles, boundary, layers, size, local_sizes, limits):
    for iteration in range(limits.max_refinements + 1):
        count = len(triangles) // 3
        limits.check(len(points) // 3 * (layers + 1), count * layers * 3,
                     count * 500 + len(boundary) * 400)
        marked = {}
        for offset in range(0, len(triangles), 3):
            corners = triangles[offset:offset + 3]
            for a, b in zip(corners, (*corners[1:], corners[0])):
                edge = _edge(a, b)
                group = boundary.get(edge)
                target = local_sizes.get(group, size)
                if target is not None and edge not in marked:
                    if _distance(_point(points, a), _point(points, b)) > target:
                        marked[edge] = None
        if not marked:
            return triangles, boundary
        if iteration == limits.max_refinements:
            raise MeshError("Refinement limit exceeded. Increase the element size or refinement limit.")
        # Each marked edge adds one triangle for each of its incidences.
        new_count = count + sum(1 if edge in boundary else 2 for edge in marked)
        limits.check((len(points) // 3 + len(marked)) * (layers + 1), new_count * layers * 3,
                     new_count * 500 + (len(boundary) + len(marked)) * 400)
        for edge in marked:
            a, b = (_point(points, index) for index in edge)
            marked[edge] = len(points) // 3
            points.extend((x + y) * 0.5 for x, y in zip(a, b))
        refined = array('I')
        for offset in range(0, len(triangles), 3):
            for triangle in _subdivision(tuple(triangles[offset:offset + 3]), marked):
                refined.extend(triangle)
        new_boundary = {}
        for (a, b), group in boundary.items():
            middle = marked.get((a, b))
            if middle is None:
                new_boundary[(a, b)] = group
            else:
                new_boundary[_edge(a, middle)] = group
                new_boundary[_edge(middle, b)] = group
        triangles, boundary = refined, new_boundary
    raise AssertionError("unreachable refinement state")


def _jacobian(a, b, c, d):
    x, y, z = (tuple(q - p for p, q in zip(a, point)) for point in (b, c, d))
    return (x[0] * (y[1] * z[2] - y[2] * z[1])
            - x[1] * (y[0] * z[2] - y[2] * z[0])
            + x[2] * (y[0] * z[1] - y[1] * z[0]))


def _validate_section(points, triangles, boundary):
    incidence = {}
    if len(points) < 9 or len(points) % 3 or not all(map(isfinite, points)):
        raise MeshError("The cross-section must contain finite 3D points.")
    if not triangles or len(triangles) % 3:
        raise MeshError("The cross-section must contain indexed triangles.")
    for offset in range(0, len(triangles), 3):
        a, b, c = triangles[offset:offset + 3]
        if len({a, b, c}) != 3 or max(a, b, c) >= len(points) // 3:
            raise MeshError("Invalid cross-section triangle connectivity.")
        for first, last in ((a, b), (b, c), (c, a)):
            edge = _edge(first, last)
            count = incidence.get(edge, 0) + 1
            if count > 2:
                raise MeshError("The cross-section is not manifold.")
            incidence[edge] = count
    if {edge for edge, count in incidence.items() if count == 1} != boundary.keys():
        raise MeshError("CAD edge groups do not cover the cross-section boundary.")


def validate_edge_sizes(min_size, max_size):
    for name, value in (('min_size', min_size), ('max_size', max_size)):
        if value is not None and (not isfinite(value) or value <= 0):
            raise MeshError(f'{name} must be a positive finite length in mm.')
    if min_size is not None and max_size is not None and min_size > max_size:
        raise MeshError("min_size must be less than or equal to max_size.")


def _bounded_sweep(segments, length, max_size, limits):
    # Reserve room for the cross-section component of each swept diagonal.
    # Once the actual layer spacing is known, use the remaining length in-plane.
    axial_limit = max_size / sqrt(2)
    if not axial_limit:
        raise MeshError("max_size is too small to subdivide the sweep.")
    start = 0.0
    largest_step = 0.0
    bounded = []
    for segment in segments:
        height = (segment.end - start) * length
        ratio = height / axial_limit
        if not isfinite(ratio) or ratio > limits.max_elements // 3:
            raise MeshError("Element limit exceeded by max_size. Increase max_size or the element limit.")
        layers = max(segment.layers, ceil(ratio))
        bounded.append(replace(segment, layers=layers))
        largest_step = max(largest_step, height / layers)
        start = segment.end
    return bounded, max_size * sqrt(1 - (largest_step / max_size) ** 2)


def _prism_cells(triangles, lower, upper):
    for offset in range(0, len(triangles), 3):
        a, b, c = sorted(triangles[offset:offset + 3])
        # All swept quads pick the lower-small to upper-large diagonal.
        yield (lower + a, lower + b, lower + c, upper + c)
        yield (lower + a, lower + b, upper + b, upper + c)
        yield (lower + a, upper + a, upper + b, upper + c)


def sweep(section_points, section_triangles, section_boundary, displacement, *,
          caps, material_region, layers=1, order=1, size=None, local_sizes=None,
          limits=Limits(), segments=None, min_size=None, max_size=None):
    """Generate a straight sweep using the supplied triangulated planar section.

    Section boundary edges use sorted zero-based endpoint IDs. Boundary records
    contain only corner triangles, in Mesh.boundary; their owners identify midside
    nodes through the volume elements when using order two.
    """
    if type(layers) is not int or layers < 1:
        raise MeshError("Layer count must be a positive integer.")
    if type(order) is not int or order not in (1, 2):
        raise MeshError("Tetrahedron order must be 1 or 2.")
    length = hypot(*displacement)
    if len(displacement) != 3 or not isfinite(length) or not length:
        raise MeshError("Sweep displacement must be a nonzero finite vector.")
    if len(caps) != 2 or not all(caps) or caps[0] == caps[1] or set(caps) & set(section_boundary.values()):
        raise MeshError("Both cap groups must be distinct from the side groups.")
    if segments is None:
        segments = (Segment(1.0, layers, material_region, caps, {}),)
    if (not segments or segments[-1].end != 1.0
            or any(not 0 < segment.end <= 1 or type(segment.layers) is not int or segment.layers < 1
                   for segment in segments)
            or any(a.end >= b.end for a, b in zip(segments, segments[1:]))):
        raise MeshError("Material segments must span the sweep in increasing order.")
    local_sizes = {} if local_sizes is None else local_sizes
    if set(local_sizes) - set(section_boundary.values()):
        raise MeshError("Local sizes must name a side group of the extrusion.")
    for target in (*local_sizes.values(), size):
        if target is not None and (not isfinite(target) or target <= 0):
            raise MeshError("Mesh sizes must be positive finite lengths.")
    validate_edge_sizes(min_size, max_size)
    if max_size is not None:
        segments, section_limit = _bounded_sweep(segments, length, max_size, limits)
        size = section_limit if size is None else min(size, section_limit)
        local_sizes = {group: min(target, section_limit) for group, target in local_sizes.items()}
    layers = sum(segment.layers for segment in segments)
    limits.check(len(section_points) // 3 * (layers + 1), len(section_triangles) * layers,
                 len(section_triangles) * 180 + len(section_boundary) * 400)
    points = array('d', section_points)
    triangles = array('I', section_triangles)
    _validate_section(points, triangles, section_boundary)
    triangles, side_edges = _refine(points, triangles, section_boundary, layers, size,
                                    local_sizes, limits)
    stride = len(points) // 3
    count = len(triangles) * layers
    corner_count = stride * (layers + 1)
    side_count = len(side_edges) * layers * 2 + 2 * len(segments) * (len(triangles) // 3)
    limits.check(corner_count, count, 3 * 4 * side_count + (count * 6 * 160 if order == 2 else 0))
    section = points[:]
    segment_start = 0.0
    fractions = array('d')
    for segment in segments:
        span = segment.end - segment_start
        fractions.extend(segment_start + span * layer / segment.layers
                         for layer in range(1, segment.layers))
        fractions.append(segment.end)
        segment_start = segment.end
    for fraction in fractions:
        points.extend(value + displacement[index % 3] * fraction
                      for index, value in enumerate(section))
    boundary = {}
    interfaces = {}
    material_runs = []
    start = 0
    for index, segment in enumerate(segments):
        stop = start + segment.layers
        first_element, end_element = start * len(triangles), stop * len(triangles)
        material_runs.append((segment.material_region, first_element, end_element - first_element))
        for at, name, external in ((start, segment.caps[0], index == 0),
                                   (stop, segment.caps[1], index == len(segments) - 1)):
            facets = array('I', (node + at * stride for node in triangles))
            if external:
                boundary[name] = facets
            else:
                interfaces[name] = (facets, first_element, end_element)
        for layer in range(start, stop):
            lower = layer * stride
            upper = lower + stride
            for (a, b), group in side_edges.items():
                name = segment.side_groups.get(group, group)
                if name not in boundary:
                    boundary[name] = array('I')
                boundary[name].extend((lower + a, lower + b, upper + b,
                                       lower + a, upper + b, upper + a))
        start = stop
    def corner_cells():
        for layer in range(layers):
            lower = layer * stride
            yield from _prism_cells(triangles, lower, lower + stride)

    return encode_volume(points, corner_cells(), count, boundary, tuple(material_runs), interfaces,
                         order=order, limits=limits, min_size=min_size, max_size=max_size, layers=layers)


def encode_volume(points, cells, count, boundary, material_runs, interfaces, *,
                  order, limits, min_size, max_size, layers=0, unique_edges=None):
    """Orient the corner tets, validate sizing and share quadratic edge nodes."""
    if type(order) is not int or order not in (1, 2):
        raise MeshError("Tetrahedron order must be 1 or 2.")
    validate_edge_sizes(min_size, max_size)
    elements = array('I')
    side_count = (sum(len(sides) for sides in boundary.values())
                  + sum(len(record[0]) for record in interfaces.values())) // 3
    estimated_midpoints = 0
    if order == 2:
        estimated_midpoints = count * 6 if unique_edges is None else unique_edges
    limits.check(len(points) // 3, count, 3 * 4 * side_count + estimated_midpoints * 160)
    volume = 0.0
    minimum = float('inf')
    minimum_mean_ratio = float('inf')
    minimum_edge = float('inf')
    maximum_edge = 0.0
    midpoints = {}
    for tet in cells:
        corners = tuple(_point(points, node) for node in tet)
        jacobian = _jacobian(*corners)
        if not isfinite(jacobian) or jacobian == 0.0:
            raise MeshError("A tetrahedron has a singular or non-finite Jacobian.")
        if jacobian < 0:
            tet = (tet[1], tet[0], tet[2], tet[3])
            jacobian = -jacobian
        minimum = min(minimum, jacobian)
        edge_lengths = tuple(dist(corners[i], corners[j]) for i, j in TET_EDGES)
        minimum_edge = min(minimum_edge, *edge_lengths)
        maximum_edge = max(maximum_edge, *edge_lengths)
        if min_size is not None and minimum_edge < min_size * (1 - 1e-10):
            raise MeshError(f"Element edge {minimum_edge:.6g} mm is shorter than min_size. "
                            "Lower min_size or adjust geometry and sizing.")
        if max_size is not None and maximum_edge > max_size * (1 + 1e-10):
            raise MeshError(f"Element edge {maximum_edge:.6g} mm exceeds max_size. "
                            "Adjust geometry and sizing.")
        edge_squares = sum(length ** 2 for length in edge_lengths)
        mean_ratio = 12.0 * (jacobian * 0.5) ** (2.0 / 3.0) / edge_squares
        if not isfinite(mean_ratio) or mean_ratio < 1e-10:
            raise MeshError("A tetrahedron is numerically singular. Adjust section or layer sizing.")
        minimum_mean_ratio = min(minimum_mean_ratio, mean_ratio)
        volume += jacobian / 6
        elements.extend(tet)
        if order == 2:
            for i, j in TET_EDGES:
                key = _edge(tet[i], tet[j])
                node = midpoints.get(key)
                if node is None:
                    node = len(points) // 3
                    limits.check(node + 1, count, 3 * 4 * side_count + (len(midpoints) + 1) * 160)
                    p, q = (_point(points, index) for index in key)
                    points.extend(x + (y - x) * 0.5 for x, y in zip(p, q))
                    midpoints[key] = node
                elements.append(node)
    return Mesh(order, points, elements, boundary, tuple(material_runs), interfaces,
                minimum, minimum_mean_ratio, volume, minimum_edge, maximum_edge, layers)
