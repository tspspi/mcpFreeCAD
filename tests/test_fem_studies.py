import json

import pytest

from mcpfreecad.fem.contracts import STUDY_SCHEMA
from mcpfreecad.fem.quantities import ContractError
from mcpfreecad.fem.studies import run_study, validate_study


def specification(method='grid'):
    variables = [{'id': name,'type':'real','unit':'mm','bounds':[0,10],
                  'target':{'kind':'cad_property','object':'Box','property':prop}}
                 for name,prop in [('x','Length'),('y','Width')]]
    if method == 'grid':
        for v in variables:
            v['values'] = [1,3,5]
        generation = {'method':'grid'}
    else:
        generation = {'method':'coordinate_search','initial':{'x':5,'y':5},
                      'step_fraction':.2,'minimum_step_fraction':.025}
    return {'schema':STUDY_SCHEMA,'id':'test','variables':variables,'generation':generation,
            'metrics':[{'id':'distance','unit':'mm','source':{'kind':'test'}},
                       {'id':'stress','unit':'MPa','source':{'kind':'test'}}],
            'objectives':[{'direction':'minimize','expression':{'metric':'distance'}}],
            'constraints':[{'expression':{'metric':'stress'},'operator':'<=','limit':5,'unit':'MPa'}],
            'limits':{'max_evaluations':100,'timeout_seconds':20,'artifact_bytes':10000}}


def evaluate(p, context):
    x,y = p['x'],p['y']
    return {'status':'completed','metrics':{'distance':{'value':((x-3)**2+(y-1)**2)**.5*.001,'unit':'m'},
                                            'stress':{'value':(x+y)*1e6,'unit':'Pa'}},
            'convergence':{'status':'converged'},'artifact_bytes':10,
            'provenance':{'candidate_id':context['candidate_id']}}


def test_grid_resume_and_hash_chain(tmp_path):
    spec = specification()
    calls = []
    def evaluator(p, context):
        calls.append(p)
        if p == {'x':1,'y':3}:
            return {'status':'failed','reason':'fixture error','artifact_bytes':2}
        return evaluate(p,context)
    first = run_study(spec,tmp_path,evaluator,cancelled=lambda:len(calls)>=3)
    assert first['reason']=='cancelled' and first['candidate_count']==3
    second = run_study(spec,tmp_path,evaluator)
    assert second['candidate_count']==9
    assert second['selected']['parameters']=={'x':3,'y':1}
    assert len(calls)==9
    assert second['artifact_bytes']==82
    assert run_study(spec,tmp_path,lambda *a:pytest.fail('replayed completed candidate')) == second
    path=tmp_path/'candidates'/'000001.json'
    row=json.loads(path.read_text()); row['reason']='changed'; path.write_text(json.dumps(row))
    with pytest.raises(ContractError,match='identity'):
        run_study(spec,tmp_path,evaluator)


def test_adaptive_search_replays_and_improves(tmp_path):
    spec=specification('coordinate_search')
    full=run_study(spec,tmp_path/'full',evaluate)
    assert full['selected']['parameters']=={'x':3,'y':1}
    calls=[]
    def interrupted(p,context):
        calls.append(p)
        return evaluate(p,context)
    first=run_study(spec,tmp_path/'resumed',interrupted,cancelled=lambda:len(calls)>=7)
    assert first['reason']=='cancelled'
    final=run_study(spec,tmp_path/'resumed',interrupted)
    expected=[json.loads(p.read_text())['parameters'] for p in sorted((tmp_path/'full'/'candidates').glob('*.json'))]
    assert calls==expected
    assert final['selected']['parameters']==full['selected']['parameters']


def test_study_validation_and_convergence(tmp_path):
    spec=specification()
    spec['generation']={'method':'explicit','candidates':[{'x':3,'y':1}]}
    spec['accuracy']={'require_convergence':True}
    result=run_study(spec,tmp_path,lambda p,c:{**evaluate(p,c),'convergence':{'status':'not_assessed'}})
    assert result['selected'] is None
    assert json.loads((tmp_path/'candidates'/'000000.json').read_text())['status']=='unconverged'
    spec['constraints'][0]['unit']='N'
    with pytest.raises(ContractError,match='units differ'):
        validate_study(spec)


def test_expressions_and_limits(tmp_path):
    spec=specification()
    spec['objectives'][0]['expression']={'op':'abs','args':[{'op':'sub','args':[
        {'metric':'distance'},{'value':1,'unit':'mm'}]}]}
    spec['limits']['max_evaluations']=2
    result=run_study(spec,tmp_path,evaluate)
    assert result['reason']=='evaluation_limit'
    assert result['candidate_count']==2
    assert result['selected']['objective_values_si'][0]==pytest.approx(.001)
    with pytest.raises(ContractError,match='identical'):
        run_study({**spec,'id':'changed'},tmp_path,evaluate)


def test_ordered_repeated_parameters_and_artifact_limit(tmp_path):
    spec = specification()
    spec['generation']={'method':'explicit','candidates':[
        {'x':3,'y':1},{'x':1,'y':1},{'x':3,'y':1}]}
    spec['limits']['artifact_bytes']=20
    visited=[]
    def evaluator(p,c):
        visited.append(p)
        assert c['artifact_bytes']==20-10*(len(visited)-1)
        return evaluate(p,c)
    receipt=run_study(spec,tmp_path,evaluator)
    assert visited==[{'x':3,'y':1},{'x':1,'y':1}]
    assert receipt['reason']=='artifact_limit'
    assert receipt['artifact_bytes']==20


def test_invalid_metric_preserves_artifact_provenance(tmp_path):
    spec=specification()
    spec['generation']={'method':'explicit','candidates':[{'x':3,'y':1}]}
    def evaluator(p,c):
        receipt=evaluate(p,c)
        receipt['metrics']['stress']['unit']='N'
        return receipt
    result=run_study(spec,tmp_path,evaluator)
    row=json.loads((tmp_path/'candidates'/'000000.json').read_text())
    assert row['status']=='invalid'
    assert row['artifact_bytes']==10
    assert row['provenance']['candidate_id']=='000000'
    assert result['selected'] is None


def test_cancelled_candidate_is_retried_without_losing_sequence(tmp_path):
    spec=specification()
    spec['generation']={'method':'explicit','candidates':[{'x':3,'y':1},{'x':1,'y':1}]}
    spec['limits']['max_evaluations']=2
    receipt=run_study(spec,tmp_path,lambda p,c:{'status':'cancelled','artifact_bytes':3})
    assert receipt['reason']=='cancelled' and receipt['evaluation_count']==0
    visits=[]
    def evaluator(p,c):
        visits.append(p)
        return evaluate(p,c)
    receipt=run_study(spec,tmp_path,evaluator)
    assert visits==[{'x':3,'y':1},{'x':1,'y':1}]
    assert receipt['candidate_count']==3 and receipt['evaluation_count']==2
    assert receipt['artifact_bytes']==23
