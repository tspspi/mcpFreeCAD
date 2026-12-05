from array import array
from math import cos, pi, sin, sqrt

import pytest

from mcpfreecad.volume_mesh.ambient_delaunay import tetrahedralize
from mcpfreecad.volume_mesh.cad_surface import CadSurface, _validate_surface
from mcpfreecad.volume_mesh.cavity_classification import retain_interior
from mcpfreecad.volume_mesh.facet_recovery import (
    _apply_flips, _missing_constraints, _ring_flips, _split_crossing_face, _triangle_edges,
    recover_sampled_boundary,
)
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, TET_FACES, _point
from mcpfreecad.volume_mesh.tetra_flips import _boundary, _geometry


def test_boundary_recovery_splits_missing_edge_on_both_cad_groups():
    points = array('d', [float((i >> axis) & 1) for i in range(8) for axis in range(3)])
    groups = {
        'BaseA': array('I', [0, 2, 1]),
        'BaseB': array('I', [1, 2, 3]),
        'Other': array('I', [0, 1, 5, 0, 4, 6, 1, 3, 7, 2, 0, 6, 2, 6, 7,
                            3, 2, 7, 4, 0, 5, 4, 5, 7, 5, 1, 7, 6, 4, 7]),
    }
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    with pytest.raises(MeshError, match='1 sampled CAD segments and 2 facets'):
        recover_sampled_boundary(surface, limits=Limits(max_refinements=0))
    recovered, ambient = recover_sampled_boundary(surface)
    assert tuple(recovered.faces) == tuple(groups)
    assert recovered.signed_volume == pytest.approx(1)
    assert _point(recovered.points, 8) == (.5, .5, 0)
    for group in ('BaseA', 'BaseB'):
        assert len(recovered.faces[group]) == 6
        assert 8 in recovered.faces[group]
    assert retain_interior(recovered, ambient) == ambient


def test_missing_cavity_facet_recovered_without_changing_cad_mesh():
    height = sqrt(3)/2
    corners = [(1, 0, 0), (-.5, height, 0), (-.5, -height, 0), (0, 0, -.2),
               (0, 0, .3), (36, 0, -3), (-18, 36*height, -3), (-18, -36*height, -3)]
    points = array('d', (value for point in corners for value in point))
    groups = {name: array('I', (indices[i] for face in TET_FACES for i in face))
              for name, indices in [('outside', (5, 6, 7, 4)), ('cavity', (0, 1, 2, 3))]}
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    limits = Limits(max_refinements=0)
    assert _missing_constraints(surface, ambient, limits) == (set(), {(0, 1, 2)})
    with pytest.raises(MeshError, match='0 sampled CAD segments and 1 facets'):
        recover_sampled_boundary(surface, ambient=ambient,
                                 limits=Limits(max_refinements=0, max_bytes=10_000))
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient, limits=limits)
    assert recovered is surface
    assert len(cells) == len(ambient) - 4
    assert _missing_constraints(surface, cells, limits) == (set(), set())
    assert len(retain_interior(recovered, cells)) == len(cells) - 4


def test_missing_reentrant_edge_recovered_without_splitting_and_within_budget():
    height = sqrt(3)/2
    corners = [(1, 0, 0), (-.5, height, 0), (-.5, -height, 0), (0, 0, 2), (0, 0, -2)]
    points = array('d', (value for point in corners for value in point))
    triangles = ((0, 2, 4), (0, 3, 2), (0, 4, 3), (1, 2, 3), (1, 3, 4), (1, 4, 2))
    groups = {f'Face{i}': array('I', triangle) for i, triangle in enumerate(triangles, 1)}
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    limits = Limits(max_refinements=0, max_elements=3)
    assert _missing_constraints(surface, ambient, limits) == (
        {(3, 4)}, {(0, 3, 4), (1, 3, 4)})
    with pytest.raises(MeshError, match='1 sampled CAD segments and 2 facets'):
        recover_sampled_boundary(surface, ambient=ambient,
                                 limits=Limits(max_refinements=0, max_elements=2))
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient, limits=limits)
    assert recovered is surface
    assert len(cells) == 12
    assert len(retain_interior(recovered, cells)) == 8
    sized, sized_cells = recover_sampled_boundary(surface, ambient=ambient, max_size=3.)
    assert _point(sized.points, 5) == (0., 0., 0.)
    assert _missing_constraints(sized, sized_cells, Limits()) == (set(), set())


def test_four_cell_ring_recovers_crossing_diagonal_at_fixed_element_budget():
    corners = [(1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0), (0, 0, .5), (0, 0, -.5)]
    points = array('d', (value for point in corners for value in point))
    triangles = ((0, 1, 2), (0, 2, 4), (0, 3, 5), (0, 4, 3),
                 (0, 5, 1), (1, 5, 2), (2, 3, 4), (2, 5, 3))
    groups = {f'Face{i}': array('I', tri) for i, tri in enumerate(triangles, 1)}
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    limits = Limits(max_refinements=0, max_elements=4)
    assert _missing_constraints(surface, ambient, limits) == (
        {(0, 2)}, {(0, 1, 2), (0, 2, 4)})
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient, limits=limits)
    assert recovered is surface and len(cells) == len(ambient) == 16
    assert _missing_constraints(surface, cells, limits) == (set(), set())
    assert len(retain_interior(recovered, cells)) == 12
    with pytest.raises(MeshError, match='1 sampled CAD segments and 2 facets'):
        recover_sampled_boundary(surface, ambient=ambient, limits=limits, max_size=1.5)


@pytest.mark.parametrize("ring_size", [5, 6])
def test_larger_ring_recovers_diagonal_and_facets_with_bounded_growth(ring_size):
    corners = [(cos(2*pi*i/ring_size), sin(2*pi*i/ring_size), 0.) for i in range(ring_size)]
    corners += [(0, 0, .5), (0, 0, -.5)]
    points = array('d', (value for point in corners for value in point))
    tip, base, rim = ring_size, ring_size+1, ring_size-1
    solid = [(base, i, rim, i+1) for i in range(rim-1)]
    solid.extend((tip, i, i+1, rim) for i in range(1, rim-1))
    faces = _boundary(solid, [_geometry(tet, corners) for tet in solid])
    groups = {'skin': array('I', (node for face in sorted(faces) for node in face))}
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    segments, facets = _missing_constraints(surface, ambient, Limits())
    assert segments == {(1, rim)} and facets == {(0, 1, rim), (1, rim, tip)}
    protected = {edge for face in faces for edge in _triangle_edges(face)}
    growth = ring_size-4
    tight = _ring_flips(ambient, segments, facets, protected, lambda edge: True, growth-1)
    assert _apply_flips(points, ambient, tight, growth-1) is ambient
    candidates = _ring_flips(ambient, segments, facets, protected, lambda edge: True, growth)
    repaired = _apply_flips(points, ambient, candidates, growth)
    assert len(repaired)//4 == 2*(ring_size-2)
    assert len(retain_interior(surface, repaired))//4 == len(solid)


def _obstructed_cavity_geometry():
    corners = [(4, 4, 4), (4, -4, -4), (-4, 4, -4), (-4, -4, 4),
               (.05926, 1.83812, -.00157), (.16534, .32578, .01539),
               (.35643, 1.41967, .01179), (1.60028, .56515, .00496)]
    triangles = ((1, 2, 0), (1, 0, 3), (0, 2, 3), (2, 1, 3),
                 (4, 6, 5), (4, 5, 7), (5, 6, 7), (6, 4, 7))
    return corners, {f'Face{i}': array('I', tri) for i, tri in enumerate(triangles, 1)}


def test_obstructed_cavity_facet_subdivision_keeps_original_surface_group_and_volume():
    corners, groups = _obstructed_cavity_geometry()
    points = array('d', (value for point in corners for value in point))
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    with pytest.raises(MeshError, match='0 sampled CAD segments and 1 facets'):
        recover_sampled_boundary(surface, ambient=ambient, limits=Limits(max_refinements=0))
    with pytest.raises(MeshError, match='Node limit exceeded'):
        recover_sampled_boundary(surface, ambient=ambient, limits=Limits(max_nodes=8))
    with pytest.raises(MeshError, match='0 sampled CAD segments and 1 facets'):
        recover_sampled_boundary(surface, ambient=ambient, min_size=1.)
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient,
                                               limits=Limits(max_refinements=1))
    assert recovered.facet_splits == 1
    assert recovered.crossing_edge_splits == 1
    assert recovered.points[:24] == points
    assert _point(recovered.points, 8) == pytest.approx((.3454481756, 1.4261745762, .00167695488))
    assert recovered.faces['Face6'] == array('I', [4, 5, 8, 5, 7, 8, 7, 4, 8])
    assert {name: face for name, face in recovered.faces.items() if name != 'Face6'} == {
        name: face for name, face in groups.items() if name != 'Face6'}
    assert recovered.signed_volume == pytest.approx(surface.signed_volume, rel=1e-12)
    assert _missing_constraints(recovered, cells, Limits()) == (set(), set())
    assert len(retain_interior(recovered, cells))//4 == 17


def test_crossing_edge_split_recovers_coupled_cavity_constraints():
    corners = [(4, -4, -4), (4, 4, 4), (-4, 4, -4), (-4, -4, 4),
               (1.48257, .87419, -.00941), (.76843, 1.86982, .00397),
               (.68605, 1.03582, .00965), (.60138, .33485, .02132)]
    faces = (*TET_FACES, *((a+4, c+4, b+4) for a, b, c in TET_FACES))
    groups = {f'Face{i}': array('I', face) for i, face in enumerate(faces, 1)}
    points = array('d', (value for point in corners for value in point))
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    segments, facets = _missing_constraints(surface, ambient, Limits())
    assert segments == {(5, 7)}
    assert facets == {(4, 5, 7), (5, 6, 7)}

    recovered, cells = recover_sampled_boundary(surface, ambient=ambient,
                                               limits=Limits(max_refinements=1))
    assert recovered.crossing_edge_splits == 1
    assert recovered.points[:24] == points
    assert _point(recovered.points, 8) == pytest.approx((.6888662974, 1.038339052, .01304112308))
    assert recovered.faces['Face6'] == array('I', (4, 7, 8, 7, 5, 8, 5, 4, 8))
    assert all(face == recovered.faces[name] for name, face in groups.items() if name != 'Face6')
    assert recovered.signed_volume == pytest.approx(surface.signed_volume, rel=1e-12)
    assert _missing_constraints(recovered, cells, Limits()) == (set(), set())
    assert len(retain_interior(recovered, cells))//4 == 19


def test_missing_cavity_segment_splits_crossed_face_without_rebuilding(monkeypatch):
    corners = [(4, -4, -4), (4, 4, 4), (-4, 4, -4), (-4, -4, 4),
               (1.27158, .4386, .01429), (-.05554, .38065, .00403),
               (.7328, .92579, .00253), (-.33082, 1.80372, -.02492)]
    faces = (*TET_FACES, *((a+4, c+4, b+4) for a, b, c in TET_FACES))
    groups = {f'Face{i}': array('I', face) for i, face in enumerate(faces, 1)}
    points = array('d', (value for point in corners for value in point))
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)
    segments, facets = _missing_constraints(surface, ambient, Limits())
    assert segments == {(4, 7)}
    assert facets == {(4, 5, 7), (4, 6, 7)}
    tight = Limits(max_elements=len(ambient)//4+3)
    for limits, minimum in ((tight, None), (Limits(), 10.)):
        unchanged, cells = _split_crossing_face(surface, ambient, segments, limits, 250_000, minimum, None)
        assert unchanged is surface and cells is ambient

    def reject_rebuild(*args, **kwargs):
        pytest.fail('A local face split should preserve the ambient tetrahedralization.')

    monkeypatch.setattr('mcpfreecad.volume_mesh.facet_recovery.tetrahedralize', reject_rebuild)
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient,
                                               limits=Limits(max_refinements=1))
    assert recovered.crossing_face_splits == 1
    assert recovered.crossing_edge_splits == 0
    assert recovered.points[:24] == points
    assert _point(recovered.points, 8) == pytest.approx((.716687962, .9113247996, .0007120439276))
    assert {name for name, face in groups.items() if face != recovered.faces[name]} == {'Face6', 'Face8'}
    assert all(8 in recovered.faces[name] for name in ('Face6', 'Face8'))
    assert recovered.signed_volume == pytest.approx(surface.signed_volume, rel=1e-12)
    assert _missing_constraints(recovered, cells, Limits()) == (set(), set())
    assert len(retain_interior(recovered, cells))//4 == 19


def test_three_cavities_can_use_three_local_splits_without_rebuilding(monkeypatch):
    corners = [(18, -18, -18), (18, 18, 18), (-18, 18, -18), (-18, -18, 18),
               (-7.89001, -.32585, -.00262), (-6.68079, 1.25893, .0041),
               (-9.00741, -.78789, .00767), (-7.75103, -.84413, .00274),
               (-1.23691, 1.25895, -.00513), (-.41385, -.14257, -.00596),
               (.16613, -.22361, .00279), (-.05809, -1.19999, -.00135),
               (6.70294, -.96537, .00657), (7.39474, -1.20391, -.00413),
               (7.00903, -.13061, -.00419), (7.24323, -.37214, -.00267)]
    faces = (*TET_FACES, *((a+n, c+n, b+n) for n in (4, 8, 12) for a, b, c in TET_FACES))
    groups = {f'Face{i}': array('I', face) for i, face in enumerate(faces, 1)}
    points = array('d', (value for point in corners for value in point))
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    ambient = tetrahedralize(points)

    def reject_rebuild(*args, **kwargs):
        pytest.fail('The three cavity repairs should stay inside their local ambient cells.')

    monkeypatch.setattr('mcpfreecad.volume_mesh.facet_recovery.tetrahedralize', reject_rebuild)
    with pytest.raises(MeshError, match='1 sampled CAD segments and 2 facets'):
        recover_sampled_boundary(surface, ambient=ambient, limits=Limits(max_refinements=2))
    recovered, cells = recover_sampled_boundary(surface, ambient=ambient,
                                               limits=Limits(max_refinements=3))
    assert recovered.crossing_face_splits == 3
    assert recovered.crossing_edge_splits == 0
    assert recovered.points[:len(points)] == points
    assert len(recovered.points) == len(points)+9
    assert recovered.signed_volume == pytest.approx(surface.signed_volume, rel=1e-12)
    assert recovered.faces.keys() == groups.keys()
    assert _missing_constraints(recovered, cells, Limits()) == (set(), set())
    assert len(retain_interior(recovered, cells))//4 == 57


@pytest.mark.parametrize("angle,tilt,scale,translation", [
    (.37, .44, 1., (12, -9, 6)),
    (.91, -.33, .01, (3, -6, 9)),
    (-1.3, .64, 100., (320, -500, 1400)),
])
def test_obstructed_cavity_recovery_under_rotation_translation_and_scale(angle, tilt, scale, translation):
    corners, groups = _obstructed_cavity_geometry()
    original = array('d', (value for point in corners for value in point))
    volume = _validate_surface(original, groups)
    points = array('d')
    tx, ty, tz = translation
    for x, y, z in corners:
        u, v = cos(angle)*x-sin(angle)*y, sin(angle)*x+cos(angle)*y
        points.extend((tx+scale*(cos(tilt)*u+sin(tilt)*z), ty+scale*v,
                       tz+scale*(-sin(tilt)*u+cos(tilt)*z)))
    surface = CadSurface(points, groups, _validate_surface(points, groups))
    recovered, cells = recover_sampled_boundary(surface)
    assert recovered.signed_volume == pytest.approx(volume * scale**3, rel=1e-10)
    assert recovered.faces.keys() == groups.keys()
    assert _missing_constraints(recovered, cells, Limits()) == (set(), set())
    assert retain_interior(recovered, cells)
