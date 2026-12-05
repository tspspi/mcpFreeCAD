from array import array
from itertools import product
from math import cos, sin

import pytest

from mcpfreecad.volume_mesh.cad_surface import CadSurface, _validate_surface, patch_area
from mcpfreecad.volume_mesh.radial_constraints import (
    group_sectors, overlay_planar_enclosure, overlay_sampled_shells,
    refine_constraint_edges, star_center,
)
from mcpfreecad.volume_mesh.radial_projection import surface_projector
from mcpfreecad.volume_mesh.radial_volume import _fractions
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, TET_FACES, _jacobian, _point


def test_projector_preserves_anisotropic_star_shell_and_shared_edges():
    points = array('d', [3,0,0, -3,0,0, 0,2,0, 0,-2,0, 0,0,1, 0,0,-1])
    faces = array('I')
    for cell in product((0,1), (2,3), (4,5)):
        a,b,c = cell
        if _jacobian((0,0,0), *(_point(points, i) for i in cell)) < 0:
            b,c = c,b
        faces.extend((a,b,c))
    project = surface_projector(CadSurface(points, {'curved': faces}, 8.0), (0,0,0), 1e-8, Limits())
    assert project((7,0,0)) == pytest.approx((3,0,0))
    assert project((5,5,0)) == pytest.approx((1.2,1.2,0))
    assert project((-5,0,5)) == pytest.approx((-.75,0,.75))
    with pytest.raises(MeshError, match='target away'):
        project((0,0,0))


def test_radial_layers_are_graded_and_obey_the_step_cap():
    outer = array('d', [10,0,0, 0,8,0, 0,0,7])
    inner = array('d', [3,0,0, 0,3,0, 0,0,3])
    positions = _fractions(outer, inner, first_size=.65, nominal_size=3.0,
                           max_size=4.0, limits=Limits())
    lengths = [7*(end-start) for start,end in zip(positions,positions[1:])]
    assert lengths[0] == pytest.approx(.65)
    assert max(lengths) <= 2 + 1e-10
    assert lengths[-1] > lengths[0]
    assert positions[-1] == 1


def test_projected_seam_gets_every_adjacent_cad_tag():
    points = array('d', [0,0,0, 2,0,0, 1,.1,0, 1,-.1,0])
    groups = {('upper',): array('I', [0,1,2]), ('lower',): array('I', [1,0,3])}
    calls = []

    def project(p, names):
        calls.append((p, names))
        return p[0], p[1], .01

    refined, rounds = refine_constraint_edges(groups, (points,),
        (lambda group: 1.1 if group == 'upper' else None,), Limits(), project=project)
    assert rounds == 1 and calls == [((1, 0, 0), {'upper','lower'})]
    assert _point(points, 4) == (1, 0, .01)
    assert 4 in refined['upper',] and 4 in refined['lower',]


def test_refinement_accounts_for_all_cell_owners_at_a_partition_junction():
    points = array('d', [0,0,0, 2,0,0, 1,.1,0, 1,-.1,0, 1,0,.1])
    groups = {('wall',): array('I', [0,1,2]), ('first_cut',): array('I', [1,0,3]),
              ('second_cut',): array('I', [1,0,4])}
    weights = {('wall',): 1, ('first_cut',): 2, ('second_cut',): 2}
    targets = (lambda group: 1.1 if group == 'wall' else None,)
    with pytest.raises(MeshError, match='Element limit exceeded'):
        refine_constraint_edges(groups, (points,), targets, Limits(max_elements=9), weights=weights)
    assert len(points) == 15
    refined, rounds = refine_constraint_edges(groups, (points,), targets, Limits(max_elements=10), weights=weights)
    assert rounds == 1
    assert all(len(indices) == 6 and 5 in indices for indices in refined.values())


def test_radial_overlay_recovers_both_patch_partitions_and_refines_seams():
    points = array('d', [3,0,0, -3,0,0, 0,2,0, 0,-2,0, 0,0,1, 0,0,-1])
    patches = {'upper': array('I'), 'lower': array('I')}
    for a,b,c in product((0,1), (2,3), (4,5)):
        group = 'upper' if c == 4 else 'lower'
        if _jacobian((0,0,0), *(_point(points, i) for i in (a,b,c))) < 0:
            b,c = c,b
        patches[group].extend((a,b,c))
    planes = [(f'plane{axis}_{side}', tuple(side if i == axis else 0 for i in range(3)), 4.0)
              for axis in range(3) for side in (-1,1)]
    inner, outer, sectors = overlay_planar_enclosure(
        CadSurface(points, patches, 8.0), (0,0,0), planes, 1e-8, Limits())
    sectors, rounds = refine_constraint_edges(
        sectors, (inner, outer), (lambda group: .8 if group == 'upper' else None,
                                  lambda group: None), Limits())
    assert rounds > 0
    recovered_inner = group_sectors(sectors, 0)
    recovered_outer = group_sectors(sectors, 1)
    assert _validate_surface(inner, recovered_inner) == pytest.approx(8)
    assert _validate_surface(outer, recovered_outer) == pytest.approx(512)
    for group, faces in patches.items():
        assert patch_area(inner, recovered_inner[group]) == pytest.approx(patch_area(points, faces))
    assert all(patch_area(outer, indices) == pytest.approx(64) for indices in recovered_outer.values())


def test_star_center_certifies_visibility_from_outside_seed():
    points = array('d', [0,0,0, 3,0,0, 0,3,0, 0,0,3])
    faces = array('I', (node for face in TET_FACES for node in face))
    center = star_center(CadSurface(points, {'shell': faces}, 4.5), (4,3,-1), 1e-8, Limits())
    assert all(_jacobian(center, *(_point(points, i) for i in face)) > 0
               for face in TET_FACES)
    points.extend(value + 10 if i % 3 == 0 else value for i, value in enumerate(points[:]))
    faces.extend(index+4 for index in faces[:])
    with pytest.raises(MeshError, match='not star-shaped'):
        star_center(CadSurface(points, {'two_shells': faces}, 9), (0,0,0), 1e-8, Limits())


def test_sampled_shell_overlay_preserves_two_different_angular_partitions():
    inner = array('d', [3,0,0, -3,0,0, 0,2,0, 0,-2,0, 0,0,1, 0,0,-1])
    outer = array('d')
    angle = .31
    for x,y,z in zip(inner[::3], inner[1::3], inner[2::3]):
        outer.extend((3*(x*cos(angle)-y*sin(angle)), 3*(x*sin(angle)+y*cos(angle)), 4*z))
    inner_groups = {'lower': array('I'), 'upper': array('I')}
    outer_groups = {'front': array('I'), 'rear': array('I')}
    for a,b,c in product((0,1), (2,3), (4,5)):
        names = ('lower' if c==5 else 'upper', 'front' if b==2 else 'rear')
        indices = ((a,b,c) if _jacobian((0,0,0), *(_point(inner,i) for i in (a,b,c))) > 0
                   else (a,c,b))
        inner_groups[names[0]].extend(indices)
        outer_groups[names[1]].extend(indices)
    inner_mesh = CadSurface(inner, inner_groups, _validate_surface(inner, inner_groups))
    outer_mesh = CadSurface(outer, outer_groups, _validate_surface(outer, outer_groups))
    inside, outside, sectors = overlay_sampled_shells(inner_mesh, outer_mesh, (0,0,0), 1e-8, Limits())
    assert len(inside) > len(inner)
    for points, recovered, source in (
        (inside, group_sectors(sectors, 0), inner_mesh),
        (outside, group_sectors(sectors, 1), outer_mesh),
    ):
        assert _validate_surface(points, recovered) == pytest.approx(source.signed_volume)
        for name, indices in recovered.items():
            assert patch_area(points, indices) == pytest.approx(patch_area(source.points, source.faces[name]))
