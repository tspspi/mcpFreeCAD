from array import array
from collections import Counter
import json
from math import dist
from pathlib import Path
import struct
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from mcpfreecad.volume_mesh import constrained_volume, partitioned_volume, radial_volume
from mcpfreecad.volume_mesh import runtime, solver_capabilities
from mcpfreecad.volume_mesh.ambient_delaunay import tetrahedralize
from mcpfreecad.volume_mesh.cad_surface import CadSurface
from mcpfreecad.volume_mesh.export import boundary_sides, write_calculix, write_native
from mcpfreecad.volume_mesh.freecad_geometry import mesh_shape
from mcpfreecad.volume_mesh.radial_constraints import RadialGeometryError
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, Segment, TET_EDGES, TET_FACES, encode_volume, sweep


SECTION = (0, 0, 0, 3, 0, 0, 3, 2, 0, 0, 2, 0)
TRIANGLES = (0, 1, 2, 0, 2, 3)
BOUNDARY = {(0, 1): "Face3", (1, 2): "Face4", (2, 3): "Face5", (0, 3): "Face6"}


def rectangle(**kwargs):
    return sweep(SECTION, TRIANGLES, BOUNDARY, (0, 0, 2), caps=("Face1", "Face2"),
                 material_region="6061", **kwargs)


@pytest.mark.parametrize("order", [1, 2])
@pytest.mark.parametrize("adaptive", [False, True])
def test_sweep_has_consistent_faces_and_shared_quadratic_nodes(order, adaptive):
    mesh = rectangle(order=order, layers=3,
                     local_sizes={"Face4": 0.6} if adaptive else None)
    width = mesh.element_width
    face_incidence = Counter()
    edge_nodes = {}
    for start in range(0, len(mesh.elements), width):
        cell = mesh.elements[start:start + width]
        assert len(set(cell)) == width
        for indices in TET_FACES:
            face_incidence[tuple(sorted(cell[i] for i in indices))] += 1
        if order == 2:
            for mid, (first, last) in zip(cell[4:], TET_EDGES):
                key = tuple(sorted((cell[first], cell[last])))
                assert edge_nodes.setdefault(key, mid) == mid
                for dim in range(3):
                    a, b = [mesh.points[3 * node + dim] for node in key]
                    assert mesh.points[3 * mid + dim] == pytest.approx((a + b) / 2)
    assert mesh.volume == pytest.approx(12)
    assert mesh.minimum_jacobian > 0
    assert set(face_incidence.values()) == {1, 2}
    assert sorted(face for face, count in face_incidence.items() if count == 1) == sorted(
        tuple(sorted(facets[i:i+3]))
        for facets in mesh.boundary.values() for i in range(0, len(facets), 3)
    )
    if adaptive:
        assert len(mesh.boundary["Face4"]) > len(mesh.boundary["Face6"])
    else:
        assert mesh.element_count == 18


def test_rejects_limited_and_invalid_sections():
    with pytest.raises(MeshError, match="Element limit"):
        rectangle(size=0.1, layers=2, limits=Limits(max_elements=80))
    with pytest.raises(MeshError, match="memory budget"):
        rectangle(limits=Limits(max_bytes=32))
    with pytest.raises(MeshError, match="CAD edge groups"):
        sweep(SECTION, TRIANGLES, {}, (0, 0, 1), caps=("top", "bottom"),
              material_region="solid")


@pytest.mark.parametrize("curved,failure", [
    (False, "predicate budget"),
    (True, "memory budget"),
    (True, "invalid CAD boundary"),
    (False, "partition and predicate budget"),
])
def test_reference_delaunay_limits_can_fall_back_to_partitioned_mesher(monkeypatch, curved, failure):
    points = array('d', [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1])
    groups = {f'Face{i}': array('I', face) for i, face in enumerate(TET_FACES, 1)}
    surface = CadSurface(points, groups, 1/6)
    surface_type = type("Sphere" if curved else "Plane", (), {})
    face = SimpleNamespace(Surface=surface_type(), hashCode=lambda: 1, normalAt=lambda u, v: (0, 0, 1))
    face.isSame = lambda other: other is face
    shape = SimpleNamespace(Faces=[face]*2 if curved else [face], Shells=[object()],
                            Edges=[], Vertexes=[], Volume=1/6, Area=3.,
                            isNull=lambda: False, isValid=lambda: True,
                            BoundBox=SimpleNamespace(DiagonalLength=2))
    shape.Solids = [shape]
    limits = Limits(max_bytes=1200) if failure == "memory budget" else Limits()
    part = object()

    def capture(*args, **kwargs):
        if failure == "invalid CAD boundary":
            raise MeshError(failure)
        return surface

    def require_partition(*args, **kwargs):
        raise RadialGeometryError("The sampled shell has no common radial center.")

    def partition(received_shape, received_part, **kwargs):
        if failure == "invalid CAD boundary":
            pytest.fail("A CAD validation error reached the partition mesher.")
        if failure == "partition and predicate budget":
            raise RadialGeometryError("The CAD partition did not recover all curved fragments.")
        assert received_shape is shape and received_part is part
        assert kwargs['limits'] is limits
        mesh = encode_volume(points[:], [(0, 1, 2, 3)], 1, groups, (('solid', 0, 1),), {},
                             order=kwargs['order'], limits=kwargs['limits'],
                             min_size=kwargs['min_size'], max_size=kwargs['max_size'])
        return mesh, {"meshing_method": "partitioned_radial"}

    monkeypatch.setattr(constrained_volume, "capture_closed_surface", capture)
    monkeypatch.setattr(radial_volume, "mesh_radial_solid", require_partition)
    monkeypatch.setattr(partitioned_volume, "mesh_partitioned_shape", partition)
    if "predicate" in failure:
        monkeypatch.setattr(constrained_volume, "tetrahedralize",
                            lambda points, **kw: tetrahedralize(points, max_predicates=1, **kw))
    if failure in {"invalid CAD boundary", "partition and predicate budget"}:
        pattern = (failure if failure == "invalid CAD boundary"
                   else r"CAD partition.*Delaunay attempt:.*predicate budget")
        with pytest.raises(MeshError, match=pattern):
            mesh_shape(shape, part, deflection=.1, material_region="solid", limits=limits)
        return
    mesh, details = mesh_shape(shape, part, deflection=.1, material_region="solid", limits=limits)
    assert mesh.volume == pytest.approx(1/6)
    assert details["meshing_method"] == "partitioned_radial"
    assert failure in details["delaunay_fallback_reason"]


@pytest.mark.parametrize("order", [1, 2])
def test_size_bounds_apply_to_full_edges_including_swept_diagonals(order):
    mesh = rectangle(order=order, min_size=0.1, max_size=1.6,
                     local_sizes={"Face4": 9})
    points = [mesh.points[i:i+3] for i in range(0, len(mesh.points), 3)]
    lengths = []
    for offset in range(0, len(mesh.elements), mesh.element_width):
        cell = mesh.elements[offset:offset+4]
        lengths.extend(dist(points[cell[a]], points[cell[b]]) for a, b in TET_EDGES)
    assert mesh.sweep_layers > 1
    assert mesh.minimum_edge == pytest.approx(min(lengths))
    assert mesh.maximum_edge == pytest.approx(max(lengths))
    assert 0.1 <= mesh.minimum_edge <= mesh.maximum_edge <= 1.6


def test_rejects_incompatible_size_bounds():
    with pytest.raises(MeshError, match="shorter than min_size"):
        rectangle(layers=4, min_size=0.6)
    with pytest.raises(MeshError, match="min_size must be less"):
        runtime._options({"min_size": 2, "max_size": 1})
    with pytest.raises(MeshError, match="Element limit exceeded by max_size"):
        rectangle(max_size=0.01, limits=Limits(max_elements=100))


def test_capabilities_accept_new_solver_records_without_response_changes(monkeypatch):
    monkeypatch.setattr(solver_capabilities, "_providers", {})
    monkeypatch.setattr(runtime, "_freecadcmd", lambda app: None)
    target = object()

    def probe(app):
        return {"detected": app is target, "mesh_formats": ["native"],
                "study_families": ["transport"], "typical_result_fields": {"transport": ["flux"]},
                "mcp_execution_available": True}

    solver_capabilities.register_external_solver("example_solver", probe)
    assert runtime.capabilities(target)["external_solvers"] == [dict(probe(target), id="example_solver")]


@pytest.mark.parametrize("order", [1, 2])
def test_external_and_native_artifacts_preserve_boundary_and_region(tmp_path, order):
    mesh = rectangle(order=order)
    groups = boundary_sides(mesh)
    mesh_path = tmp_path / "mesh.zip"
    ccx_path = tmp_path / "mesh.inp"
    manifest = write_native(mesh_path, mesh, groups, {"fixture": "rectangle"})
    counterpart = write_calculix(ccx_path, mesh, groups)
    with ZipFile(mesh_path) as archive:
        assert json.loads(archive.read("manifest.json")) == manifest
        assert list(struct.iter_unpack("<ddd", archive.read("points.f64le"))) == [
            tuple(mesh.points[i:i+3]) for i in range(0, len(mesh.points), 3)]
        assert list(struct.iter_unpack("<II", archive.read("boundary/0.u32le"))) == [
            tuple(groups["Face1"][i:i+2]) for i in range(0, len(groups["Face1"]), 2)]
    include = ccx_path.read_text()
    assert f"*ELEMENT,TYPE=C3D{mesh.element_width},ELSET=SOLID_1" in include
    assert counterpart["material_regions"] == {"6061": "SOLID_1"}
    for names in counterpart["boundary_groups"].values():
        assert f'*SURFACE,NAME={names["surface"]},TYPE=ELEMENT\n' in include
        assert f'*NSET,NSET={names["node_set"]}\n' in include


def test_calculix_coordinates_fit_solver_fields(tmp_path):
    mesh = rectangle()
    coordinates = (-1.8369701987210296e-15, 2.1234567890123456e100, -1.234567890123456e-308)
    mesh.points[:3] = array('d', coordinates)
    path = tmp_path / 'mesh.inp'
    write_calculix(path, mesh, boundary_sides(mesh))
    fields = path.read_text().splitlines()[2].split(',')[1:]
    assert all(len(field) <= 20 for field in fields)
    for field, coordinate in zip(fields, coordinates):
        assert float(field) == pytest.approx(coordinate, rel=5e-13, abs=0)


def test_export_detects_interior_face_in_boundary_group():
    mesh = rectangle()
    faces = Counter(tuple(sorted(mesh.elements[i + j] for j in indices))
                    for i in range(0, len(mesh.elements), 4) for indices in TET_FACES)
    interior = next(face for face, count in faces.items() if count == 2)
    mesh.boundary["wrong"] = array("I", interior)
    with pytest.raises(MeshError, match="two volume owners"):
        boundary_sides(mesh)


def test_packed_export_preserves_both_material_interface_sides():
    mesh = rectangle(order=2, segments=(
        Segment(.5, 1, 'Aluminium', ('Face1', 'AluminiumInterface'), {}),
        Segment(1., 1, 'Copper', ('CopperInterface', 'Face2'), {}),
    ))
    groups = boundary_sides(mesh, Limits(max_bytes=8_500))
    triangles = []
    for name in ('AluminiumInterface', 'CopperInterface'):
        facets, first, stop = mesh.interfaces[name]
        records = groups[name]
        keys = set()
        for element, side in zip(records[::2], records[1::2]):
            assert first <= element < stop
            start = mesh.element_width*element
            keys.add(tuple(sorted(mesh.elements[start+i] for i in TET_FACES[side])))
        assert keys == {tuple(sorted(facets[i:i+3])) for i in range(0, len(facets), 3)}
        triangles.append(keys)
    assert len(triangles[0]) == 2 and triangles[0] == triangles[1]

    mesh.interfaces['Duplicate'] = mesh.interfaces['AluminiumInterface']
    with pytest.raises(MeshError, match="duplicate faces"):
        boundary_sides(mesh)


def test_packed_export_rejects_out_of_range_corner():
    mesh = rectangle()
    mesh.boundary['Face1'][0] = mesh.node_count
    with pytest.raises(MeshError, match="invalid corner node"):
        boundary_sides(mesh)


def test_artifact_chunks_are_owned_and_bounded(tmp_path):
    publisher = {"library_root": str(tmp_path), "mesh_owner": "a" * 64}
    root = runtime._key_directory(publisher)
    root.mkdir(parents=True)
    source = tmp_path / "mesh.zip"
    source.write_bytes(b"a" * runtime.CHUNK_BYTES + b"x")
    artifact = runtime._artifact_info(root, source)
    request = publisher | {"sha256": artifact["sha256"], "format": "native", "chunk_index": 1}
    chunk = runtime.execute("read_fem_mesh_chunk", request, None, None, None)
    assert chunk["data_base64"] == "eA=="
    with pytest.raises(MeshError, match="unavailable"):
        runtime.execute("read_fem_mesh_chunk", request | {"mesh_owner": "b" * 64}, None, None, None)
    with pytest.raises(MeshError, match="out of range"):
        runtime.execute("read_fem_mesh_chunk", request | {"chunk_index": 2}, None, None, None)
