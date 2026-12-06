"""Exercise the published FEM skill through MCP alone, using its JSON examples."""

import asyncio
import base64
from hashlib import sha256
import json
from pathlib import Path
import re
import time

import pytest
from mcp import Client

from test_volume_mesh_mcp import _result


def example(name):
    reference = (Path(__file__).resolve().parents[1] / 'skill/freecad-mcp-fem/references/MCP_EXECUTION.md')
    match = re.search(r'<!-- '+name+r'-example -->\s*```json\s*(.*?)\s*```',
                      reference.read_text(), re.S)
    assert match, name
    return json.loads(match.group(1))


async def exercise_skill(server, directory):
    async with Client(server) as client:
        async def call(tool, **params):
            return _result(await client.call_tool(tool, params))

        async def wait(name, **params):
            deadline = time.monotonic()+90
            while time.monotonic() < deadline:
                status = await call(name, **params)
                if status['status'] != 'running':
                    assert status['status'] == 'completed', status
                    return status
                await asyncio.sleep(.05)
            pytest.fail(f'{name} deadline exceeded.')

        tools = {t.name for t in (await client.list_tools()).tools}
        solver = next(s for s in (await call('get_fem_solver_capabilities'))['solvers']
                      if s['id'] == 'calculix')
        assert solver['execution_available']
        assert {s['id'] for s in solver['studies']} == {'static_mechanical', 'transient_mechanical', 'steady_thermal', 'transient_thermal', 'steady_thermoelastic'}
        assert (await call('get_fem_mesh_capabilities'))['mesh_generation_available']
        assert (await call('get_fem_study_capabilities'))['execution_available']
        doc = 'FEMReference'
        await call('new_document', name=doc)
        try:
            await call('create_parametric_primitive', kind='box', name='Coupon',
                       params={'length':3, 'width':2, 'height':2}, document_name=doc)
            await call('set_fem_mesh_regions', object_name='Coupon', document_name=doc, definitions={
                'support': {'kind':'outer_plane','direction':[0,0,-1]},
                'load': {'kind':'outer_plane','direction':[0,0,1]}})
            regions = await call('get_fem_mesh_regions', object_name='Coupon', document_name=doc)
            assert all(len(regions['resolved'][name]) == 1 for name in ('support','load'))
            assert regions['resolved']['support'] != regions['resolved']['load']
            mesh = await call('generate_fem_volume_mesh', object_name='Coupon', document_name=doc,
                              order=2, layer_size=.7, material_region='solid', formats=['native'])
            assert mesh['mesh']['elements']['type'] == 'tet10'
            assert mesh['mesh']['quality']['minimum_jacobian_mm3'] > 0
            assert mesh['mesh']['quality']['volume_mm3'] == pytest.approx(12)
            digest = mesh['artifacts']['native']['sha256']
            results = {}
            for family, field, component, expected in (
                    ('mechanical','displacement','z',-5e-6),
                    ('thermal','heat_flux','z',-50000)):
                analysis = example(family)
                analysis['meshes'][0]['sha256'] = digest
                started = await call('start_fem_analysis', solver_id='calculix', analysis=analysis)
                run_id = started['run_id']
                status = await wait('get_fem_analysis_status', run_id=run_id)
                manifest = await call('get_fem_result_manifest', run_id=run_id)
                assert all(f['domain']['sha256'] == digest for f in manifest['fields'])
                summary = await call('get_fem_result_summary', run_id=run_id, field_id=field, component=component)
                assert summary['minimum'] == pytest.approx(expected, rel=.002)
                if family == 'thermal':
                    temperature = await call('get_fem_result_summary', run_id=run_id, field_id='temperature')
                    assert temperature['minimum'] == pytest.approx(300, abs=.001)
                    assert temperature['maximum'] == pytest.approx(310, abs=.001)
                else:
                    stress = await call('get_fem_result_summary',run_id=run_id,field_id='von_mises')
                    assert stress['maximum'] == pytest.approx(5e6, rel=.002)
                overlay = await call('show_fem_result_overlay', run_id=run_id,
                    field_id='displacement' if family=='mechanical' else 'temperature',
                    display_unit='mm' if family=='mechanical' else 'K',
                    deformation_scale=100 if family=='mechanical' else 0, document_name=doc)
                response = await client.call_tool('capture_fem_result_overlay', {
                    'overlay_id':overlay['overlay_id'],'orientation':'isometric','document_name':doc})
                receipt = _result(response)
                image, = (block for block in response.content if block.type=='image')
                data = base64.b64decode(image.data, validate=True)
                assert sha256(data).hexdigest() == receipt['sha256']
                (directory/f'skill-{family}.png').write_bytes(data)
                report = await call('get_fem_analysis_report', run_id=run_id)
                assert report['convergence']['status'] == 'not_assessed'
                await call('clear_fem_result_overlay', overlay_id=overlay['overlay_id'], document_name=doc)
                results[family] = {'summary':summary,'report':report,'frame':receipt,'result':status['result']}
            elmer = next(s for s in (await call('get_fem_solver_capabilities'))['solvers']
                         if s['id']=='elmer')
            if elmer['execution_available']:
                reference = Path(__file__).resolve().parents[1] / 'skill/freecad-mcp-fem/references/SOLVER_DOMAINS.md'
                analysis = json.loads(re.search(r'```json\s*(.*?)\s*```', reference.read_text(), re.S).group(1))
                analysis['meshes'][0]['sha256'] = digest
                for name, spec, field, component, expected in (
                        ('electrostatic',analysis,'electric_field','z',-150000),
                        ('elmer-mechanical',example('mechanical'),'displacement','z',-5e-6)):
                    spec['meshes'][0]['sha256'] = digest
                    started = await call('start_fem_analysis', solver_id='elmer', analysis=spec)
                    run_id = started['run_id']
                    status = await wait('get_fem_analysis_status', run_id=run_id)
                    summary = await call('get_fem_result_summary', run_id=run_id, field_id=field, component=component)
                    assert summary['minimum'] == pytest.approx(expected, rel=.002)
                    manifest = await call('get_fem_result_manifest', run_id=run_id)
                    assert manifest['backend']['id'] == 'elmer'
                    assert all(f['domain']['sha256'] == digest for f in manifest['fields'])
                    results[name] = {'summary':summary,'result':status['result']}
                spec = analysis
                spec['meshes'][0].pop('sha256')
                study = example('study')
                study.update(id='voltage_sweep',solver={'id':'elmer'},analysis=spec)
                study['variables']=[{'id':'bias','type':'real','unit':'V','values':[0,300],
                                     'target':{'kind':'analysis_constant','binding':'bias'}}]
                metric={'id':'field','unit':'V/m','source':{'kind':'field_summary',
                        'field_id':'electric_field','component':'magnitude','reduction':'maximum'}}
                study['metrics']=[metric]
                study['objectives']=[{'direction':'minimize','expression':{'metric':'field'}}]
                started=await call('start_fem_study',study=study,document_name=doc)
                sid=started['study_id']
                await wait('get_fem_study_status',study_id=sid)
                for i,expected in enumerate((0,150000)):
                    row=await call('get_fem_study_candidate',study_id=sid,index=i)
                    assert row['metrics'][metric['id']]['value']==pytest.approx(expected,abs=.01)
                results['elmer-sweep']=sid
            started = await call('start_fem_study', study=example('study'), document_name=doc)
            study_id = started['study_id']
            completed = await wait('get_fem_study_status', study_id=study_id)
            assert completed['study_result']['evaluation_count'] == 2
            rows = [await call('get_fem_study_candidate', study_id=study_id, index=i) for i in range(2)]
            assert rows[0]['mesh']['artifacts']['native']['sha256'] == rows[1]['mesh']['artifacts']['native']['sha256']
            assert rows[0]['analysis_run']['run_id'] != rows[1]['analysis_run']['run_id']
            for row, expected in zip(rows,(.002,.005)):
                assert row['metrics']['displacement']['value'] == pytest.approx(expected,rel=.002)
            sequence = await call('start_fem_study_frames', study_id=study_id, visualization={
                'kind':'fem','field_id':'displacement','component':'magnitude','display_unit':'mm',
                'deformation_scale':100,'orientation':'isometric','width':1200,'height':900})
            seq_id = sequence['sequence_id']
            frames = await wait('get_fem_study_frames_status', study_id=study_id, sequence_id=seq_id)
            assert frames['rendered_count'] == 2
            for i in range(2):
                response = await client.call_tool('get_fem_study_frame', {
                    'study_id':study_id,'sequence_id':seq_id,'index':i})
                image, = (block for block in response.content if block.type=='image')
                data = base64.b64decode(image.data,validate=True)
                (directory/f'skill-sweep-{i}.png').write_bytes(data)
            (directory/'skill-workflow.json').write_text(json.dumps({
                'tools':sorted(name for name in tools if 'fem' in name),
                'solver':solver,'mesh':mesh,'results':results,'study':completed,'frames':frames},indent=2))
        finally:
            await call('close_document',name=doc)
