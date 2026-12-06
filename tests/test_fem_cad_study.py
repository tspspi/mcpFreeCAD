import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from mcpfreecad.fem.contracts import ANALYSIS_SCHEMA, STUDY_SCHEMA


FREECAD=shutil.which('FreeCADCmd') or shutil.which('freecadcmd')
CCX=os.environ.get('MCPFREECAD_FEM_TEST_CCX') or shutil.which('ccx')


def study_specification():
    def binding(name,port,quantity,unit,value,kind,region):
        return {'id':name,'port':port,'target':{'mesh':'body','kind':kind,'name':region},
                'data':{'kind':'constant','quantity':quantity,'unit':unit,'value':value}}
    return {'schema':STUDY_SCHEMA,'id':'beam','model':{'object':'Beam','mesh_id':'body',
                'mesh':{'order':2,'layer_size':1,'material_region':'solid'}},
            'solver':{'id':'calculix'},'analysis':{'schema':ANALYSIS_SCHEMA,'id':'compression',
                'study_family':'static_mechanical','meshes':[{'id':'body'}],'inputs':[
                    binding('E','young_modulus','mechanics.young_modulus','MPa',2000,'material_region','solid'),
                    binding('nu','poisson_ratio','mechanics.poisson_ratio','1',0,'material_region','solid'),
                    binding('support','displacement','mechanics.displacement','m',[0,0,0],'boundary_region','support'),
                    binding('load','force','mechanics.force','N',[0,0,-30],'boundary_region','load')]},
            'variables':[{'id':'width','type':'real','unit':'mm','values':[2,3],
                           'target':{'kind':'cad_property','object':'Beam','property':'Width'}},
                         {'id':'height','type':'real','unit':'mm','values':[1,2],
                           'target':{'kind':'cad_property','object':'Beam','property':'Height'}}],
            'generation':{'method':'grid'},
            'metrics':[{'id':'volume','unit':'mm3','source':{'kind':'geometry','measure':'volume'}},
                       {'id':'deflection','unit':'mm','source':{'kind':'field_summary','field_id':'displacement',
                         'component':'magnitude','reduction':'maximum','region':{'kind':'boundary_region','name':'load'}}}],
            'objectives':[{'direction':'minimize','expression':{'metric':'volume'}}],
            'constraints':[{'expression':{'metric':'deflection'},'operator':'<=','limit':.004,'unit':'mm'}],
            'limits':{'max_evaluations':4,'timeout_seconds':90,'artifact_bytes':64*1024*1024}}


@pytest.mark.skipif(not FREECAD or not CCX or os.name!='posix',reason='Requires FreeCADCmd and CalculiX')
def test_real_headless_cad_optimization(tmp_path):
    (tmp_path/'spec.json').write_text(json.dumps(study_specification()))
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path),'MCPFREECAD_FEM_TEST_CCX':str(Path(CCX).resolve())}
    fixture=Path(__file__).with_name('freecadcmd_fem_study_fixture.py')
    with (tmp_path/'log.txt').open('w') as log:
        result=subprocess.run([FREECAD,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                              env=env,stdout=log,stderr=log,timeout=120)
    assert result.returncode==0, (tmp_path/'error.txt').read_text() if (tmp_path/'error.txt').exists() else (tmp_path/'log.txt').read_text()
    receipt=json.loads((tmp_path/'done.json').read_text())
    rows=[json.loads(p.read_text()) for p in sorted((tmp_path/'candidates').glob('*.json'))]
    assert len(rows)==4
    assert all(r['status']=='completed' for r in rows), rows
    assert receipt['selected']['parameters']=={'width':2,'height':1}
    for row in rows:
        p=row['parameters']
        assert row['metrics']['deflection']['value']==pytest.approx(30*p['height']/(2000*3*p['width']),rel=.002)
    assert len({row['mesh']['artifacts']['native']['sha256'] for row in rows})==4
    reproduced=json.loads((tmp_path/'reproduced.json').read_text())['selected']
    assert reproduced['parameters']==receipt['selected']['parameters']
    assert reproduced['mesh']['artifacts']['native']['sha256']==receipt['selected']['mesh']['artifacts']['native']['sha256']
    assert reproduced['metrics']==receipt['selected']['metrics']
    assert sum(not row['feasible'] for row in rows)==1


@pytest.mark.skipif(not FREECAD or not CCX or os.name!='posix',reason='Requires FreeCADCmd and CalculiX')
def test_headless_load_sweep_reuses_exact_mesh(tmp_path):
    spec=study_specification()
    spec['variables']=[{'id':'load','type':'real','unit':'N','values':[-10,-20,-30],
                        'target':{'kind':'analysis_constant','binding':'load','component':2}}]
    spec['objectives']=[]
    spec['constraints']=[]
    (tmp_path/'spec.json').write_text(json.dumps(spec))
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path),'MCPFREECAD_FEM_TEST_CCX':str(Path(CCX).resolve())}
    fixture=Path(__file__).with_name('freecadcmd_fem_study_fixture.py')
    with (tmp_path/'log.txt').open('w') as log:
        result=subprocess.run([FREECAD,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                              env=env,stdout=log,stderr=log,timeout=120)
    assert result.returncode==0, (tmp_path/'error.txt').read_text() if (tmp_path/'error.txt').exists() else (tmp_path/'log.txt').read_text()
    rows=[json.loads(p.read_text()) for p in sorted((tmp_path/'candidates').glob('*.json'))]
    assert len(rows)==3
    assert all(row['status']=='completed' for row in rows), rows
    assert [row['mesh']['reused'] for row in rows]==[False,True,True]
    assert [row['geometry_artifact']['reused'] for row in rows]==[False,True,True]
    assert len(list((tmp_path/'geometry').glob('*.brep')))==1
    assert len({row['mesh']['artifacts']['native']['sha256'] for row in rows})==1
    assert len({row['analysis_run']['result_sha256'] for row in rows})==3
    for row in rows:
        assert row['metrics']['deflection']['value']==pytest.approx(-row['parameters']['load']*2/(2000*6),rel=.002)


def test_analysis_variable_unit_and_component_conversion():
    from mcpfreecad.fem.cad_study import _apply_analysis
    from mcpfreecad.fem.quantities import standard_registry, ContractError
    definition=study_specification()['analysis']
    variable={'target':{'binding':'load','component':2},'unit':'N'}
    _apply_analysis(definition,variable,-8,standard_registry())
    assert definition['inputs'][-1]['data']['value']==[0,0,-8]
    with pytest.raises(ContractError,match='component'):
        _apply_analysis(definition,{'target':{'binding':'load'},'unit':'N'},3,standard_registry())
    with pytest.raises(ContractError,match='incompatible'):
        _apply_analysis(definition,{**variable,'unit':'MPa'},3,standard_registry())


@pytest.mark.skipif(not FREECAD or not CCX or os.name!='posix',reason='Requires FreeCADCmd and CalculiX')
@pytest.mark.parametrize('max_iterations,tolerance,expected_status,max_elements',[
    (4,.14,'completed',None),(1,.001,'unconverged',None),(4,.001,'unconverged',100)])
def test_solver_driven_adaptive_thermal_study(tmp_path,max_iterations,tolerance,expected_status,max_elements):
    spec=study_specification()
    spec['model']['mesh']={'order':1,'layer_size':1.,'size':2.,'material_region':'solid'}
    if max_elements is not None:
        spec['model']['mesh']['max_elements']=max_elements
    spec['model']['adaptation']={'field_id':'heat_flux','relative_tolerance':tolerance,'max_iterations':max_iterations,
                                 'refinement_factor':.5,'mark_fraction':.5}
    def binding(name,port,quantity,unit,value,kind,region):
        return {'id':name,'port':port,'target':{'mesh':'body','kind':kind,'name':region},
                'data':{'kind':'constant','quantity':quantity,'unit':unit,'value':value}}
    spec['analysis']={'schema':ANALYSIS_SCHEMA,'id':'thermal','study_family':'steady_thermal',
                      'meshes':[{'id':'body'}],'inputs':[
                          binding('k','conductivity','thermal.conductivity','W/(m*K)',2,'material_region','solid'),
                          binding('cold','temperature','thermal.temperature','K',293.15,'boundary_region','support'),
                          binding('power','power_density','thermal.power_density','W/m3',1e7,'material_region','solid')]}
    spec['variables']=[]
    spec['generation']={'method':'explicit','candidates':[{}]}
    spec['metrics']=[{'id':'temperature','unit':'K','source':{'kind':'field_summary','field_id':'temperature',
                                                            'reduction':'maximum'}}]
    spec['objectives']=[]; spec['constraints']=[]
    spec['limits']['timeout_seconds']=120
    spec['accuracy']={'require_convergence':True}
    (tmp_path/'spec.json').write_text(json.dumps(spec))
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path),'MCPFREECAD_FEM_TEST_CCX':str(Path(CCX).resolve())}
    fixture=Path(__file__).with_name('freecadcmd_fem_study_fixture.py')
    with (tmp_path/'log.txt').open('w') as log:
        result=subprocess.run([FREECAD,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                              env=env,stdout=log,stderr=log,timeout=150)
    assert result.returncode==0, (tmp_path/'error.txt').read_text() if (tmp_path/'error.txt').exists() else (tmp_path/'log.txt').read_text()
    row=json.loads((tmp_path/'candidates'/'000000.json').read_text())
    assert row['status']==expected_status,row
    history=row['adaptation']
    if expected_status=='unconverged':
        assert len(history)==1
        assert row['convergence']['reason']==('resource_limit' if max_elements else 'iteration_limit')
        assert history[0]['relative_indicator']>tolerance
        assert row['analysis_run']['convergence']['status']=='unconverged'
        return
    assert len(history)>=2
    assert history[-1]['relative_indicator']<=tolerance
    assert row['analysis_run']['convergence']['status']=='converged'
    assert history[-1]['element_count']>history[0]['element_count']
    assert history[0]['refinement']['marked_regions']
    assert row['metrics']['temperature']['value']==pytest.approx(303.15,abs=.4)
    from math import sqrt
    from mcpfreecad.volume_mesh.handoff import read_native
    from mcpfreecad.fem.results import read_result
    errors=[]
    for item in history:
        mesh=read_native(next((tmp_path/'library/.fem-volume-mesh').glob('*/'+item['mesh_sha256']+'.zip')))
        _,manifest,values=read_result(next((tmp_path/'library/.fem-analysis').glob('*/'+item['run_id']+'/solver/result.zip')),
                                      field_ids=['temperature','heat_flux'])
        temp_error=max(abs(T-(293.15+5*(2*z-z*z/2))) for T,z in zip(values['temperature'],mesh.points[2::3]))
        numerator=denominator=0.
        for cell in range(mesh.manifest['elements']['count']):
            z=sum(mesh.points[3*n+2] for n in mesh.elements[4*cell:4*cell+4])/4
            expected=-1e4*(2-z)
            numerator+=(values['heat_flux'][3*cell+2]-expected)**2
            denominator+=expected**2
        errors.append((temp_error,sqrt(numerator/denominator)))
    assert errors[-1][0]<errors[0][0]/3
    assert errors[-1][1]<errors[0][1]/2
    (tmp_path/'analytical-errors.json').write_text(json.dumps(errors))


def test_parameters_reject_unrestored_python_shape():
    from types import SimpleNamespace
    from mcpfreecad.fem.cad_study import _apply_cad
    from mcpfreecad.fem.quantities import standard_registry, ContractError
    obj=SimpleNamespace(PropertiesList=['Width'],Proxy=None,
                        isDerivedFrom=lambda kind:kind=='Part::FeaturePython')
    doc=SimpleNamespace(getObject=lambda name:obj)
    variable={'target':{'object':'PythonShape','property':'Width'},'unit':'mm'}
    with pytest.raises(ContractError,match='no restored implementation proxy'):
        _apply_cad(doc,variable,3,standard_registry())


@pytest.mark.skipif(not FREECAD or os.name!='posix',reason='Requires FreeCADCmd')
@pytest.mark.parametrize('model,target,expected',[
    ('UnrestoredShape','UnrestoredShape','invalid'),('ParametricBox','Parameters','completed')])
def test_headless_proxy_and_native_parameter_holder(tmp_path,model,target,expected):
    spec={'schema':STUDY_SCHEMA,'id':'proxy_fixture','model':{'object':model},
          'variables':[{'id':'width','type':'real','unit':'mm','values':[2,3],
                        'target':{'kind':'cad_property','object':target,'property':'Width'}}],
          'generation':{'method':'grid'},
          'metrics':[{'id':'volume','unit':'mm3','source':{'kind':'geometry','measure':'volume'}}],
          'limits':{'max_evaluations':2,'timeout_seconds':30,'artifact_bytes':8*1024*1024}}
    (tmp_path/'spec.json').write_text(json.dumps(spec))
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path),
                    'MCPFREECAD_FEM_TEST_CCX':str(CCX or 'ccx')}
    fixture=Path(__file__).with_name('freecadcmd_fem_study_fixture.py')
    with (tmp_path/'log.txt').open('w') as log:
        result=subprocess.run([FREECAD,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                              env=env,stdout=log,stderr=log,timeout=40)
    assert result.returncode==0, (tmp_path/'error.txt').read_text() if (tmp_path/'error.txt').exists() else (tmp_path/'log.txt').read_text()
    rows=[json.loads(p.read_text()) for p in sorted((tmp_path/'candidates').glob('*.json'))]
    assert all(row['status']==expected for row in rows),rows
    if expected=='invalid':
        assert all('no restored implementation proxy' in row['reason'] for row in rows)
    else:
        assert [row['metrics']['volume']['value'] for row in rows]==[12,18]
        assert rows[0]['geometry_sha256']!=rows[1]['geometry_sha256']
