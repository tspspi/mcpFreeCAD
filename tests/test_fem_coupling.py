from array import array
from copy import deepcopy

import pytest

from mcpfreecad.fem.adapters import InputPort, OutputPort, StudyCapabilities, SolverCapabilities, SolverRegistry
from mcpfreecad.fem.coupling import COUPLING_SCHEMA, CouplingOperators, validate_graph, run_coupling, identity_transfer
from mcpfreecad.fem.quantities import ContractError, standard_registry
from mcpfreecad.fem.results import read_result, write_result
from mcpfreecad.fem.studies import _identity
from mcpfreecad.fem.solver_process import RunLimits
from test_fem_calculix import make_mesh


class Source:
    def capabilities(self):
        study=StudyCapabilities('reference',('tet4',),
            (InputPort('state','thermal.temperature',('domain',),True),),
            (OutputPort('temperature','thermal.temperature','node'),))
        return SolverCapabilities('source','1','1',True,True,(study,))

    def run(self,analysis,meshes,directory,registry,limits,*,cancelled=None):
        value=analysis['inputs'][0]['data']['value']-273.15
        mesh=meshes['body']
        return result(directory,analysis,mesh,registry,'source',value,'degC')


class Sink:
    def capabilities(self):
        study=StudyCapabilities('reference',('tet4',),
            (InputPort('input','thermal.temperature',('domain',),True,representations=('field',),
                       field_associations=('node',),field_frames=('document_world',)),),
            (OutputPort('temperature','thermal.temperature','node'),))
        return SolverCapabilities('sink','1','1',True,True,(study,))

    def run(self,analysis,meshes,directory,registry,limits,*,cancelled=None,dependencies=None):
        data=analysis['inputs'][0]['data']
        assert data['unit']=='K'
        _,manifest,values=read_result(dependencies[data['result_sha256']],expected_sha256=data['result_sha256'],
                                      field_ids=[data['field']])
        assert manifest['fields'][0]['unit']=='K'
        return result(directory,analysis,meshes['body'],registry,'sink',values[data['field']][0],'K')


def result(directory,analysis,mesh,registry,backend,value,unit):
    directory.mkdir()
    field={'id':'temperature','quantity':'thermal.temperature','unit':unit,'frame':'document_world',
           'association':'node','domain':{'kind':'mesh','id':'body','sha256':mesh.sha256},
           'components':['value'],'shape':[mesh.node_count,1],'dtype':'f64le',
           'axes':[{'id':'node','kind':'entity','count':mesh.node_count}]}
    manifest={'schema':'mcpfreecad.fem.result.v1','id':analysis['id'],'analysis_sha256':_identity(analysis),
              'backend':{'id':backend,'version':'1','adapter_revision':'1'},'status':'completed','fields':[field]}
    path=directory/'result.zip'
    digest=write_result(path,manifest,{'temperature':array('d',[value])*mesh.node_count},registry)
    return {'status':'completed','result_sha256':digest,'result_path':str(path)}


def fixture(tmp_path):
    mesh=make_mesh(tmp_path/'mesh.zip',1)
    registry=SolverRegistry(standard_registry())
    registry.register(Source()); registry.register(Sink())
    target={'mesh':'body','kind':'domain'}
    base={'schema':'mcpfreecad.fem.analysis.v1','study_family':'reference',
          'meshes':[{'id':'body','sha256':mesh.sha256}]}
    graph={'schema':COUPLING_SCHEMA,'id':'test','nodes':[
        {'id':'downstream','solver_id':'sink','analysis':{**base,'id':'sink','inputs':[]}},
        {'id':'upstream','solver_id':'source','analysis':{**base,'id':'source','inputs':[
            {'id':'initial','port':'state','target':target,'data':{'kind':'constant',
                'quantity':'thermal.temperature','unit':'K','value':300}}]}}],
        'bindings':[{'id':'temperature_link','source':{'node':'upstream','port':'temperature'},
            'target':{'node':'downstream','binding':{'id':'received','port':'input','target':target}},
            'transfer':{'method':'identity','unit':'K','association':'node','source_frame':'document_world',
                        'target_frame':'document_world','conservation':'identity'}}],
        'schedule':{'mode':'sequential'}}
    return mesh,registry,graph


def test_sequential_independent_adapter_exchange(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    assert validate_graph(graph,registry)['order']==['upstream','downstream']
    receipt=run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'coupled',RunLimits())
    assert receipt['status']=='completed',receipt
    step=receipt['steps'][0]
    assert list(step['outputs'])==['upstream','downstream']
    _,_,values=read_result(tmp_path/'coupled'/step['outputs']['downstream']['artifact'],field_ids=['temperature'],
                          expected_sha256=step['outputs']['downstream']['result_sha256'])
    assert all(v==pytest.approx(300) for v in values['temperature'])
    assert step['transfers'][0]['diagnostics']['unmapped_entities']==0
    broken=deepcopy(graph)
    broken['bindings'][0]['transfer']['unit']='N'
    with pytest.raises(ContractError):
        validate_graph(broken,registry)
    broken=deepcopy(graph)
    broken['nodes'][0]['analysis']['meshes']=[{'id':'body','sha256':'f'*64}]
    with pytest.raises(ContractError,match='same mesh'):
        validate_graph(broken,registry)


def test_registered_finite_time_difference_advancement(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    graph['schedule']={'mode':'time_stepped','times':[0,1000,3000],'unit':'ms',
        'advancement_operator':'explicit_euler','initial_state':{'temperature':{
            'quantity':'thermal.temperature','unit':'K','value':300}},
        'state_inputs':[{'node':'upstream','binding':'initial','state_key':'temperature'}]}
    operators=CouplingOperators()
    def advance(state,outputs,time,dt,registry,context):
        _,_,values=read_result(outputs['downstream']['result_path'],field_ids=['temperature'])
        state['temperature']['value']=values['temperature'][0]+2*dt
        return state
    operators.register_advancer('explicit_euler',advance)
    receipt=run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'dynamic',operators=operators)
    assert receipt['status']=='completed',receipt
    assert [step['time_s'] for step in receipt['steps']]==[0,1,3]
    assert [step['state']['temperature']['value'] for step in receipt['steps']]==[300,302,306]
    assert receipt['final_state']['temperature']['value']==306
    assert operators.capabilities()['schedules']['time_stepped']
    with pytest.raises(ContractError,match='unavailable'):
        run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'missing')


def test_cartesian_rotation_and_unit_transfer(tmp_path):
    mesh,registry,_=fixture(tmp_path)
    field={'domain':{'kind':'mesh','id':'body','sha256':mesh.sha256},'association':'node',
           'frame':'source','unit':'m','dtype':'f64le','components':['x','y','z'],
           'shape':[mesh.node_count,3],'axes':[{'kind':'entity'}]}
    values=array('d',[.001,0,0])*mesh.node_count
    mapped,output,diagnostics=identity_transfer(field,values,{'association':'node','source_frame':'source',
        'target_frame':'destination','unit':'mm','rotation':[[0,-1,0],[1,0,0],[0,0,1]]},mesh,registry.quantities)
    assert mapped['frame']=='destination'
    assert output==array('d',[0,1,0])*mesh.node_count


def test_time_step_resume_and_committed_state_integrity(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    graph['schedule']={'mode':'time_stepped','times':[0,1,2],'unit':'s',
        'advancement_operator':'advance','initial_state':{'temperature':{
            'quantity':'thermal.temperature','unit':'K','value':300}},
        'state_inputs':[{'node':'upstream','binding':'initial','state_key':'temperature'}]}
    operators=CouplingOperators()
    calls=[]
    def advance(state,outputs,time,dt,registry,context):
        calls.append(time)
        state['temperature']['value']+=dt
        return state
    operators.register_advancer('advance',advance)
    directory=tmp_path/'resume'
    first=run_coupling(graph,registry,{mesh.sha256:mesh},directory,operators=operators,
                       cancelled=lambda:len(calls)>=1)
    assert first['status']=='cancelled' and len(first['steps'])==1
    final=run_coupling(graph,registry,{mesh.sha256:mesh},directory,operators=operators)
    assert final['status']=='completed' and len(final['steps'])==3
    assert final['steps'][0]==first['steps'][0]
    assert calls==[0,1]
    assert final['final_state']['temperature']['value']==302
    path=directory/f"{final['steps'][0]['outputs']['upstream']['artifact']}"
    path.write_bytes(b'invalid')
    with pytest.raises(ContractError):
        run_coupling(graph,registry,{mesh.sha256:mesh},directory,operators=operators)


def test_other_schedule_contracts_and_unavailable_execution(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    iterative=deepcopy(graph)
    iterative['schedule']={'mode':'iterative','failure_policy':'stop','feedback_groups':[
        {'nodes':['upstream','downstream'],'initial_state':{},'max_iterations':5,
         'relaxation':.5,'tolerance':.01,'metric':{'quantity':'thermal.temperature'}}]}
    assert validate_graph(iterative,registry)['schedule']['mode']=='iterative'
    with pytest.raises(ContractError,match='not yet executable'):
        run_coupling(iterative,registry,{mesh.sha256:mesh},tmp_path/'iterative')
    monolithic=deepcopy(graph)
    monolithic['schedule']={'mode':'monolithic','solver_id':'source','study_family':'combined'}
    assert validate_graph(monolithic,registry)['schedule']['mode']=='monolithic'
    with pytest.raises(ContractError,match='not yet executable'):
        run_coupling(monolithic,registry,{mesh.sha256:mesh},tmp_path/'monolithic')


def test_registered_transfer_conservation_gate(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    transfer=graph['bindings'][0]['transfer']
    transfer.update(method='reference_projection',conservation='required',conservation_tolerance=1e-6)
    operators=CouplingOperators()
    with pytest.raises(ContractError,match='unavailable'):
        run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'unavailable',operators=operators)
    def projected(field,values,transfer,mesh,registry):
        mapped,data,receipt=identity_transfer(field,values,transfer,mesh,registry)
        return mapped,data,{**receipt,'method':'reference_projection','conservation_residual':.1}
    operators.register_transfer('reference_projection',projected)
    receipt=run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'bad',operators=operators)
    assert receipt['status']=='failed' and 'tolerance' in receipt['reason']


def test_streaming_coupling_receipt_and_limit_identity(tmp_path):
    mesh,registry,graph=fixture(tmp_path)
    directory=tmp_path/'bounded'
    receipt=run_coupling(graph,registry,{mesh.sha256:mesh},directory,collect_steps=False)
    assert receipt['step_count']==1 and 'steps' not in receipt
    assert run_coupling(graph,registry,{mesh.sha256:mesh},directory,collect_steps=False)==receipt
    with pytest.raises(ContractError,match='identical resource'):
        run_coupling(graph,registry,{mesh.sha256:mesh},directory,RunLimits(timeout_seconds=2))


def test_actual_calculix_stationary_time_steps(tmp_path):
    from test_fem_calculix import CCX, mechanical_inputs, analysis
    from mcpfreecad.fem.calculix import CalculixAdapter
    if not CCX:
        pytest.skip('CalculiX unavailable')
    mesh=make_mesh(tmp_path/'mesh.zip',2)
    registry=SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    graph={'schema':COUPLING_SCHEMA,'id':'ccx_steps','nodes':[
        {'id':'mechanics','solver_id':'calculix','analysis':analysis(mesh,'static_mechanical',mechanical_inputs())}],
        'bindings':[],'schedule':{'mode':'time_stepped','times':[0,1,2],'unit':'s',
            'advancement_operator':'load_increment','initial_state':{'pressure':{
                'quantity':'mechanics.pressure','unit':'MPa','value':1}},
            'state_inputs':[{'node':'mechanics','binding':'pressure','state_key':'pressure'}]}}
    operators=CouplingOperators()
    def advance(state,outputs,time,dt,registry,context):
        _,_,values=read_result(outputs['mechanics']['result_path'],field_ids=['displacement'])
        assert min(values['displacement'][2::3])==pytest.approx(-(time+1)*1e-6,abs=1e-8)
        state['pressure']['value']+=dt
        return state
    operators.register_advancer('load_increment',advance)
    receipt=run_coupling(graph,registry,{mesh.sha256:mesh},tmp_path/'ccx',operators=operators)
    assert receipt['status']=='completed',receipt
    assert receipt['step_count']==3
    assert receipt['final_state']['pressure']['value']==3
    final=receipt['steps'][-1]['outputs']['mechanics']
    _,_,values=read_result(tmp_path/'ccx'/final['artifact'],field_ids=['displacement'],expected_sha256=final['result_sha256'])
    assert min(values['displacement'][2::3])==pytest.approx(-3e-6,abs=1e-8)


def test_time_advanced_field_state_and_restart(tmp_path):
    from mcpfreecad.fem.coupling import AdvancedState
    mesh,registry,graph=fixture(tmp_path)
    initial=result(tmp_path/'initial',{'id':'initial'},mesh,registry.quantities,'initial',300,'K')
    reference={'kind':'field','quantity':'thermal.temperature','unit':'K',
               'result_sha256':initial['result_sha256'],'field':'temperature'}
    node=graph['nodes'][0]
    node['analysis']['inputs']=[{'id':'state','port':'input','target':{'mesh':'body','kind':'domain'},'data':reference}]
    graph['nodes']=[node]
    graph['bindings']=[]
    graph['schedule']={'mode':'time_stepped','times':[0,1,3],'unit':'s','advancement_operator':'field_euler',
        'initial_state':{'temperature':reference},
        'state_inputs':[{'node':'downstream','binding':'state','state_key':'temperature'}]}
    operators=CouplingOperators()
    calls=[]
    def advance(state,outputs,time,dt,registry,context):
        calls.append(time)
        _,manifest,values=read_result(outputs['downstream']['result_path'],field_ids=['temperature'])
        path=context['directory']/'advanced-state.zip'
        digest=write_result(path,manifest,{'temperature':array('d',(v+dt for v in values['temperature']))},registry)
        state['temperature']={**state['temperature'],'result_sha256':digest}
        return AdvancedState(state,{digest:path})
    operators.register_advancer('field_euler',advance)
    directory=tmp_path/'field-steps'
    dependencies={initial['result_sha256']:initial['result_path']}
    first=run_coupling(graph,registry,{mesh.sha256:mesh},directory,operators=operators,dependencies=dependencies,
                       cancelled=lambda:len(calls)>=1)
    assert first['status']=='cancelled' and first['step_count']==1
    assert len(first['steps'][0]['state_artifacts'])==1
    final=run_coupling(graph,registry,{mesh.sha256:mesh},directory,operators=operators,dependencies=dependencies)
    assert final['status']=='completed' and final['step_count']==3
    assert calls==[0,1]
    last=final['steps'][-1]['outputs']['downstream']
    _,_,values=read_result(directory/last['artifact'],field_ids=['temperature'])
    assert all(v==303 for v in values['temperature'])
