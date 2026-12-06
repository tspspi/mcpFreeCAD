import pytest

from mcpfreecad.fem.surface_display import exterior_triangles
from test_fem_calculix import make_mesh


@pytest.mark.parametrize('order',[1,2])
def test_exterior_triangles_use_exact_incident_cells_and_quadratic_nodes(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order,layered=True)
    exterior=[(cell,side) for group in mesh.manifest['boundary_groups'] if group['location']=='exterior'
              for cell,side in zip(mesh.boundary[group['name']][::2],mesh.boundary[group['name']][1::2])]
    triangles=list(exterior_triangles(mesh))
    assert len(triangles)==len(exterior)*(1 if order==1 else 4)
    assert len({tuple(sorted(triangle)) for _,triangle in triangles})==len(triangles)
    for cell,triangle in triangles:
        nodes=set(mesh.elements[cell*mesh.element_width:(cell+1)*mesh.element_width])
        assert set(triangle)<=nodes and len(set(triangle))==3
