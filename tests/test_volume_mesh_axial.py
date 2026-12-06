"""Stepped axial tetrahedral mesh structure and mirror topology."""

from math import pi
import pytest

from mcpfreecad.volume_mesh.axial_volume import mesh_axial_profile
from mcpfreecad.volume_mesh.export import boundary_sides,write_native
from mcpfreecad.volume_mesh.handoff import read_native
from mcpfreecad.volume_mesh.sweep import Limits,MeshBudgetError


def geometry():
    return [(0,2,2,'Face1'),(2,4,3,'Face2'),(4,6,2,'Face3')], {
        0:'Face4',2:'Face5',4:'Face6',6:'Face7'}


@pytest.mark.parametrize('order',[1,2])
def test_axial_stepped_sweep_conforming_and_mirrored(tmp_path,order):
    segments,shoulders=geometry()
    mesh,details=mesh_axial_profile(segments,shoulders,(0,0,0),(0,0,1),(1,0,0),(0,1,0),
        deflection=.1,material_region='vacuum',order=order,size=1.4,layer_size=1.0,limits=Limits(max_bytes=32<<20))
    assert details['meshing_method']=='stepped_axial_sweep'
    assert mesh.volume==pytest.approx(pi*(2*2*4+3*3*2),rel=.007)
    assert mesh.minimum_mean_ratio>.02
    groups=boundary_sides(mesh)
    assert set(groups)=={'Face'+str(i) for i in range(1,8)}
    expected=[tuple(round(v,8) for v in mesh.points[3*i:3*i+3]) for i in range(mesh.node_count)]
    by_point={point:i for i,point in enumerate(expected)}
    mirrored=[by_point[(x,y,round(6-z,8))] for x,y,z in expected]
    width=mesh.element_width
    cells={tuple(sorted(mesh.elements[i:i+width])) for i in range(0,len(mesh.elements),width)}
    assert all(tuple(sorted(mirrored[n] for n in cell)) in cells for cell in cells)
    artifact=tmp_path/'axial.zip'
    digest=write_native(artifact,mesh,groups,{'analysis_regions':{'bias':['Face2','Face5','Face6']}})
    native=read_native(artifact)
    assert native.manifest==digest
    assert set(native.manifest['analysis_regions']['bias'])=={'Face2','Face5','Face6'}


def test_axial_mesh_hard_budget_and_edge_cap():
    segments,shoulders=geometry()
    kwargs=dict(deflection=.1,material_region='vacuum',order=1,max_size=1.8)
    mesh,_=mesh_axial_profile(segments,shoulders,(0,0,0),(0,0,1),(1,0,0),(0,1,0),**kwargs)
    assert mesh.maximum_edge<=1.8*(1+1e-10)
    with pytest.raises(MeshBudgetError):
        mesh_axial_profile(segments,shoulders,(0,0,0),(0,0,1),(1,0,0),(0,1,0),
                           limits=Limits(max_nodes=20,max_elements=30),**kwargs)


def test_stepped_axial_freecad_geometry_and_regions(tmp_path):
    import json
    import os
    from pathlib import Path
    import shutil
    import subprocess
    executable=shutil.which('FreeCADCmd') or shutil.which('freecadcmd')
    if not executable or os.name!='posix':
        pytest.skip('Requires isolated FreeCADCmd')
    fixture=Path(__file__).with_name('freecadcmd_axial_volume_fixture.py')
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path)}
    with (tmp_path/'log').open('w') as log:
        result=subprocess.run([executable,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                              env=env,stdout=log,stderr=log,timeout=60)
    assert result.returncode==0,(tmp_path/'log').read_text()
    receipt=json.loads((tmp_path/'receipt.json').read_text())
    assert receipt['details']['meshing_method']=='stepped_axial_sweep'
    assert receipt['count']>0
