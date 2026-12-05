from array import array
from itertools import permutations, product

import pytest

from mcpfreecad.volume_mesh.cad_surface import CadSurface, _validate_surface
from mcpfreecad.volume_mesh.cavity_classification import retain_interior
from mcpfreecad.volume_mesh.coplanar_constraints import recover_coplanar_patches
from mcpfreecad.volume_mesh.facet_recovery import _missing_constraints
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, TET_FACES


def ambient():
    def index(point):
        x, y, z = point
        return (x*5+y)*5+z

    points = array('d', (value for point in product(range(5), repeat=3) for value in point))
    tetrahedra = array('I')
    inside = array('I')
    facets = {}
    groups = {}
    for x, y, z in product(range(4), repeat=3):
        # A reentrant corner and an enclosed unit-box cavity.
        included = (x <= 2 and y <= 2 and z <= 2
                    and (x, y, z) not in ((1, 1, 1), (2, 2, 2)))
        for axes in permutations(range(3)):
            node = [x, y, z]
            tet = [index(node)]
            for axis in axes:
                node[axis] += 1
                tet.append(index(node))
            parity = sum(axes[i] > axes[j] for i in range(3) for j in range(i+1, 3))
            if parity % 2:
                tet[0], tet[1] = tet[1], tet[0]
            tetrahedra.extend(tet)
            if included:
                inside.extend(tet)
                for local in TET_FACES:
                    face = tuple(tet[i] for i in local)
                    key = tuple(sorted(face))
                    facets.setdefault(key, []).append(face)
    for occurrences in facets.values():
        if len(occurrences) == 1:
            groups.setdefault('exterior_and_cavity', array('I')).extend(occurrences[0])
    volume = _validate_surface(points, groups)
    return CadSurface(points, groups, volume), tetrahedra, inside


def test_recovered_facets_allow_exterior_and_cavity_culling():
    surface, tetrahedra, inside = ambient()
    assert surface.signed_volume == pytest.approx(25)
    assert retain_interior(surface, tetrahedra) == inside
    assert retain_interior(surface, tetrahedra, limits=Limits(max_bytes=400_000)) == inside


def test_packed_coplanar_recovery_replaces_a_cavity_wall_diagonal():
    surface, tetrahedra, inside = ambient()
    a, b, c, d = (25+y*5+z for y, z in ((1, 1), (2, 1), (2, 2), (1, 2)))
    corners = {a, b, c, d}
    original = surface.faces['exterior_and_cavity']
    triangles = list(zip(original[::3], original[1::3], original[2::3]))
    rest = [face for face in triangles if not set(face) <= corners]
    assert len(triangles)-len(rest) == 2
    alternate = array('I', (node for tri in (*rest, (a, b, d), (b, c, d)) for node in tri))
    surface.faces['exterior_and_cavity'] = alternate
    surface.signed_volume = _validate_surface(surface.points, surface.faces)
    segments, faces = _missing_constraints(surface, tetrahedra, Limits(max_bytes=50_000))
    assert segments == {tuple(sorted((b, d)))}
    assert faces == {tuple(sorted(face)) for face in ((a, b, d), (b, c, d))}
    repaired = recover_coplanar_patches(surface, tetrahedra, 1e-8, Limits(max_bytes=540_000))
    assert repaired.faces['exterior_and_cavity'] != alternate
    assert repaired.signed_volume == pytest.approx(25)
    assert _missing_constraints(repaired, tetrahedra, Limits(max_bytes=50_000)) == (set(), set())
    assert retain_interior(repaired, tetrahedra) == inside


def test_rejects_an_unrecovered_surface_facet():
    surface, tetrahedra, _ = ambient()
    surface.faces['exterior_and_cavity'][:3] = array('I', [0, 4, 17])
    with pytest.raises(MeshError, match='did not recover'):
        retain_interior(surface, tetrahedra)


def test_packed_incidence_rejects_more_than_two_volume_owners():
    surface, tetrahedra, _ = ambient()
    tetrahedra.extend(tetrahedra[:4])
    with pytest.raises(MeshError, match='More than two ambient tetrahedra'):
        retain_interior(surface, tetrahedra)


def test_packed_face_key_rejects_out_of_range_corner_index():
    surface, tetrahedra, _ = ambient()
    surface.faces['exterior_and_cavity'][2] = 128
    with pytest.raises(MeshError, match='invalid corner node'):
        retain_interior(surface, tetrahedra)
