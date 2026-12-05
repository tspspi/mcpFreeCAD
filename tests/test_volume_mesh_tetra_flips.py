from math import sqrt

import pytest

from mcpfreecad.volume_mesh.tetra_flips import _boundary, _geometry, improve_connectivity


@pytest.mark.parametrize("poles,ring", [
    ([(.98, 0, -.003), (.98, 0, .003)],
     [(1, 0, 0), (-.5, sqrt(3)/2, 0), (-.5, -sqrt(3)/2, 0)]),
    ([(.49, 0, -.02), (.49, 0, 2)],
     [(.5, 0, 0), (0, .5, 0), (-.5, 0, 0), (0, -.5, 0)]),
])
def test_closed_interior_edge_can_be_replaced_without_changing_cavity_boundary(poles, ring):
    points = poles + ring
    cells = [(0, 1, i+2, (i+1)%len(ring)+2) for i in range(len(ring))]
    changed, moves = improve_connectivity(cells, points, rounds=1)
    assert moves == 1
    assert len(changed) <= len(cells)
    assert all(not {0, 1} <= set(cell) for cell in changed)
    before = [_geometry(cell, points) for cell in cells]
    after = [_geometry(cell, points) for cell in changed]
    old_quality = sorted(q for q, _ in before)
    new_quality = sorted(q for q, _ in after)
    assert new_quality[0] > old_quality[0]
    assert all(after >= before for after, before in zip(new_quality, old_quality))
    assert _boundary(changed, after) == _boundary(cells, before)
    assert sum(abs(det) for _, det in after) == pytest.approx(sum(abs(det) for _, det in before))


def test_open_boundary_edge_is_unchanged():
    points = [(0, 0, -.003), (0, 0, .003), (1, 0, 0), (0, 1, 0), (-1, 0, 0)]
    cells = [(0, 1, 2, 3), (0, 1, 3, 4)]
    assert improve_connectivity(cells, points) == (cells, 0)


def test_five_cell_ring_improves_only_with_room_for_an_extra_cell():
    points = [(.694, .117, -1.619), (.694, .117, 1.109),
              (.787, 0, -.087), (.247, .760, -.047), (-.406, .295, .030),
              (-.419, -.304, .062), (.413, -1.272, .061)]
    cells = [(0, 1, i+2, (i+1)%5+2) for i in range(5)]
    assert improve_connectivity(cells, points, rounds=1) == (cells, 0)
    repaired, moves = improve_connectivity(cells, points, rounds=1, growth=1)
    assert moves == 1 and len(repaired) == 6
    before = [_geometry(cell, points) for cell in cells]
    after = [_geometry(cell, points) for cell in repaired]
    assert min(q for q, _ in after) > 10 * min(q for q, _ in before)
    assert _boundary(repaired, after) == _boundary(cells, before)
    assert sum(abs(det) for _, det in after) == pytest.approx(sum(abs(det) for _, det in before))
