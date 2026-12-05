from array import array
from random import Random

import pytest

from mcpfreecad.volume_mesh.ambient_delaunay import tetrahedralize
from mcpfreecad.volume_mesh.cad_surface import CadSurface
from mcpfreecad.volume_mesh.cavity_classification import retain_interior
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, TET_FACES, _jacobian, _point


def test_reference_delaunay_recovers_a_tagged_tetrahedron_with_interior_node():
    points = array('d', [0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, .1, .15, .25])
    boundary = {'outer': array('I', (node for face in TET_FACES for node in face))}
    surface = CadSurface(points, boundary, 1/6)
    cells = tetrahedralize(points)
    assert len(cells) == 16
    assert {node for i, node in enumerate(cells) if i % 4 == 3} == {4}
    assert retain_interior(surface, cells) == cells
    with pytest.raises(MeshError, match='predicate budget'):
        tetrahedralize(points, max_predicates=1)


def test_reference_delaunay_handles_ties_on_a_cube():
    points = array('d', [float((i >> axis) & 1) for i in range(8) for axis in range(3)])
    cells = tetrahedralize(points)
    assert len(cells) == 24
    assert set(cells) == set(range(8))


def test_indexed_cavity_search_fills_cube_with_interior_samples():
    random = Random(107)
    points = array('d', [float((i >> axis) & 1) for i in range(8) for axis in range(3)])
    points.extend(random.uniform(.02, .98) for _ in range(256 * 3))
    cells = tetrahedralize(points, max_predicates=100_000, limits=Limits(max_bytes=2_050_000))
    jacobians = [_jacobian(*(_point(points, node) for node in cells[start:start+4]))
                 for start in range(0, len(cells), 4)]
    assert min(jacobians) > 0
    assert sum(jacobians) / 6 == pytest.approx(1)
    assert set(cells) == set(range(264))


def test_original_coordinate_predicates_keep_oblique_boundary_coplanar():
    # An oblique box with extra samples on one planar side at a large offset.
    corners = [(6*x, 6*y, 6*z) for z in range(2) for y in range(2) for x in range(2)]
    samples = [(1, 4, 0), (2, 1, 0), (3, 5, 0), (5, 2, 0)]
    points = array('d', (value for x, y, z in corners + samples
                         for value in (1e8+x+y, -2e8+y+z, 3e8+x+2*y+2*z)))
    cells = tetrahedralize(points)
    jacobians = [_jacobian(*(_point(points, node) for node in cells[start:start+4]))
                 for start in range(0, len(cells), 4)]
    assert min(jacobians) > 0
    assert sum(jacobians) / 6 == 216
    assert set(cells) == set(range(12))


@pytest.mark.parametrize("height", [1e-3, 1e-8, 1e-12])
def test_shallow_tetrahedron_survives_removal_of_the_temporary_enclosure(height):
    points = array('d', [0, 0, 0, 1, 0, 0, 0, 1, 0, .3, .3, height])
    cells = tetrahedralize(points)
    assert len(cells) == 4 and set(cells) == set(range(4))
    assert _jacobian(*(_point(points, node) for node in cells)) == pytest.approx(height, rel=1e-12, abs=0)


def test_incomplete_ambient_hull_is_retried_even_when_every_vertex_is_present():
    corners = [
        (.967777, .067754, .000417), (.575036, .734232, .008586),
        (.095276, .104357, .002109), (.837089, .314333, .009506),
        (.724824, .277845, .002636), (.909373, .884677, .001703),
        (.880043, .76814, .007292), (.924666, .152419, .001046),
    ]
    points = array('d', (value for point in corners for value in point))
    cells = tetrahedralize(points)
    volume = sum(_jacobian(*(_point(points, node) for node in cells[start:start+4])) / 6
                 for start in range(0, len(cells), 4))
    assert set(cells) == set(range(len(corners)))
    assert volume == pytest.approx(.001798410201948197, rel=1e-12)
