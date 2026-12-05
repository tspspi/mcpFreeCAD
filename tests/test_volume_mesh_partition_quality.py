from array import array
from math import dist

import pytest

from mcpfreecad.volume_mesh.cad_surface import CadSurface, _validate_surface
from mcpfreecad.volume_mesh.partitioned_volume import (
    _improve_single_layer_center, _layered_fragments, _partition_cells,
    _refine_surfaces, _reverse_triangles,
)
from mcpfreecad.volume_mesh.radial_quality import improve_fan_center
from mcpfreecad.volume_mesh.sweep import (
    Limits, MeshBudgetError, TET_EDGES, TET_FACES, _jacobian, _point, encode_volume,
)


def _shell(points, tet):
    return CadSurface(points, {'skin': array('I', (tet[node] for face in TET_FACES for node in face))}, 1/6)


def _signed_quality(center, surface):
    values = []
    for facets in surface.faces.values():
        for offset in range(0, len(facets), 3):
            corners = (center, *(_point(surface.points, i) for i in facets[offset:offset+3]))
            determinant = _jacobian(*corners)
            assert determinant > 0
            values.append(12*(determinant*.5)**(2/3)
                          / sum(dist(corners[i], corners[j])**2 for i, j in TET_EDGES))
    return min(values)


def test_fan_center_improves_worst_cell_without_moving_surface():
    points = array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1])
    surface = _shell(points, (0, 1, 2, 3))
    seed = (.02, .44, .44)
    trial = improve_fan_center(surface, seed, 1e-8, Limits())
    assert _signed_quality(trial, surface) > 2 * _signed_quality(seed, surface)
    assert points == array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1])


def test_sized_single_layer_fan_center_improves_without_adding_layers(monkeypatch):
    points = array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1])
    surface = _shell(points, (0, 1, 2, 3))
    seed = (.02, .44, .44)
    limits = Limits()
    trial = _improve_single_layer_center(surface, seed, 1e-8, limits, None, 1.)
    assert _signed_quality(trial, surface) > 2 * _signed_quality(seed, surface)
    assert _improve_single_layer_center(surface, seed, 1e-8, limits, None, .25) == seed

    seed = (.25, .25, .25)
    monkeypatch.setattr('mcpfreecad.volume_mesh.partitioned_volume.improve_fan_center',
                        lambda *args: (.85, .05, .05))
    assert _improve_single_layer_center(surface, seed, 1e-8, limits, 1., None) == seed

    def exhausted(*args):
        raise MeshBudgetError('quality search exceeds remaining budget')

    monkeypatch.setattr('mcpfreecad.volume_mesh.partitioned_volume.improve_fan_center', exhausted)
    assert _improve_single_layer_center(surface, seed, 1e-8, limits, 1., None) == seed


def test_partition_layers_keep_same_quadratic_interface_with_different_layer_counts():
    points = array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1, 0,0,-2])
    surfaces = [_shell(points, (0, 1, 2, 3)), _shell(points, (0, 2, 1, 4))]
    centers = ((.25, .25, .25), (.25, .25, -.5))
    limits = Limits()
    fragments, count = _layered_fragments(points, surfaces, centers, None, .7, 2, limits)
    assert len(fragments[0][2]) != len(fragments[1][2])
    mesh = encode_volume(points, _partition_cells(fragments), count, {}, (('solid', 0, count),),
                         {}, order=2, limits=limits, min_size=None, max_size=None)
    assert mesh.volume == pytest.approx(.5)
    cut_midsides = []
    for offset in range(0, len(mesh.elements), 10):
        cell = mesh.elements[offset:offset+10]
        for side in TET_FACES:
            if {cell[i] for i in side} == {0, 1, 2}:
                cut_midsides.append({cell[4+i] for i, (a, b) in enumerate(TET_EDGES)
                                     if a in side and b in side})
    assert len(cut_midsides) == 2 and cut_midsides[0] == cut_midsides[1]


def test_local_face_sizing_refines_incident_cut_on_both_parts():
    points = array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1, 0,0,-1])
    groups_a = {i: array('I', face) for i, face in enumerate(TET_FACES)}
    groups_b = {i+3: array('I', ((0, 2, 1, 4)[j] for j in face))
                for i, face in enumerate(TET_FACES) if i}
    groups_b[0] = _reverse_triangles(groups_a[0])
    surfaces = [CadSurface(points, groups, _validate_surface(points, groups))
                for groups in (groups_a, groups_b)]
    registry = {i: (None, value, 2 if not i else 1)
                for i, value in (groups_b | groups_a).items()}
    rounds = _refine_surfaces(points, registry, surfaces, {1: 'Face1'}, None, {'Face1': .7}, Limits())
    assert rounds
    assert len(groups_a[0]) > 3
    assert groups_b[0] == _reverse_triangles(groups_a[0])
    assert registry[0][1] == groups_a[0]
