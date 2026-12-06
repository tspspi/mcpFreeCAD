from array import array
from math import isclose
from types import SimpleNamespace

import pytest

from mcpfreecad.fem.quantities import ContractError
from mcpfreecad.fem.slices import prepare_slice
from mcpfreecad.volume_mesh.sweep import TET_EDGES


def fixture(order):
    coords = [(0,0,0), (1,0,0), (0,1,0), (0,0,1)]
    if order == 10:
        coords.extend(tuple((coords[a][i]+coords[b][i])/2 for i in range(3)) for a,b in TET_EDGES)
    points = array('d', (v for point in coords for v in point))
    mesh = SimpleNamespace(element_width=order, elements=array('I', range(order)),
                           manifest={'elements': {'count': 1}})
    return mesh, points, array('d', (x+2*y+3*z for x,y,z in coords))


@pytest.mark.parametrize('order', [4,10])
def test_planar_linear_field_slice(order):
    mesh, points, values = fixture(order)
    plane = {'origin_mm':[0,0,.25], 'normal':[0,0,2]}
    cut, vertices, scalars, meta = prepare_slice(mesh, points, values,
        {'display_association':'node'}, plane)
    assert cut.node_count == len(scalars)
    assert meta['slice']['triangle_count'] == len(cut.elements)//3
    assert all(isclose(z,.25) for z in vertices[2::3])
    assert scalars.tolist() == pytest.approx([x+2*y+3*z for x,y,z in
                                             zip(vertices[::3],vertices[1::3],vertices[2::3])])
    area = 0.
    for a,b,c in zip(cut.elements[::3], cut.elements[1::3], cut.elements[2::3]):
        ax,ay,_=vertices[3*a:3*a+3]; bx,by,_=vertices[3*b:3*b+3]; cx,cy,_=vertices[3*c:3*c+3]
        area += ((bx-ax)*(cy-ay)-(by-ay)*(cx-ax))/2
    assert area == pytest.approx(.75**2/2)
    with pytest.raises(ContractError, match='positive-area'):
        prepare_slice(mesh, points, values, {'display_association':'node'},
                      {'origin_mm':[0,0,2], 'normal':[0,0,1]})
    with pytest.raises(ContractError, match='nonzero'):
        prepare_slice(mesh, points, values, {'display_association':'node'},
                      {'origin_mm':[0,0,0], 'normal':[0,0,0]})


def test_coincident_face_and_element_values():
    mesh, points, _ = fixture(4)
    points.extend([0,0,-1])
    mesh.elements.extend([0,2,1,4])
    mesh.manifest['elements']['count'] = 2
    cut, vertices, values, meta = prepare_slice(mesh,points,array('d',[7,9]),
        {'display_association':'element'}, {'origin_mm':[0,0,0],'normal':[0,0,1]})
    assert cut.elements.tolist() == [0,1,2]
    assert values.tolist() == [7]
    assert meta['slice']['coincident_face_policy'] == 'first_element_in_mesh_order'


def test_quadratic_midsides_and_budget():
    mesh, points, values = fixture(10)
    values = array('d',[0]*4+[1]*6)
    cut, vertices, values, meta = prepare_slice(mesh,points,values,
        {'display_association':'node'},{'origin_mm':[0,0,.5],'normal':[0,0,1]})
    assert max(values) == 1
    with pytest.raises(ContractError, match='triangle budget'):
        mesh, points, values = fixture(10)
        prepare_slice(mesh,points,values,{'display_association':'node'},
                      {'origin_mm':[0,0,.25],'normal':[0,0,1]},max_triangles=1)
