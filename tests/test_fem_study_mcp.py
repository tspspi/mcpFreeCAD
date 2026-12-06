"""Actual asynchronous study control through the headless MCP bridge."""

import asyncio
import json
import os
from pathlib import Path
import subprocess
import time

import pytest
from mcp import Client

from mcpfreecad.app import server as app
from mcpfreecad.config.schema import Config
from test_fem_cad_study import study_specification, FREECAD, CCX
from test_volume_mesh_mcp import _result


@pytest.mark.skipif(not FREECAD or not CCX or os.name!='posix',reason='Requires FreeCADCmd and CalculiX')
def test_async_study_control(tmp_path):
    fixture=Path(__file__).with_name('freecadcmd_fem_volume_fixture.py')
    env=os.environ|{'MCPFREECAD_FEM_TEST_DIRECTORY':str(tmp_path),'MCPFREECAD_FEM_TEST_CCX':str(Path(CCX).resolve())}
    with (tmp_path/'bridge.log').open('w') as log:
        process=subprocess.Popen([FREECAD,'-u',str(tmp_path/'user.cfg'),'-s',str(tmp_path/'system.cfg'),str(fixture)],
                                 env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            ready=tmp_path/'ready.json'
            deadline=time.monotonic()+30
            while not ready.exists():
                assert process.poll() is None and time.monotonic()<deadline
                time.sleep(.05)
            config=Config()
            config.stdio.library_root=str(tmp_path/'library')
            config.bridge.port=json.loads(ready.read_text())['port']
            config.bridge.token='fem-fixture'
            server,state=app._build_fastmcp_server(config)
            asyncio.run(_exercise(server,state,tmp_path))
        finally:
            (tmp_path/'stop').touch()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


async def _exercise(server,state,directory):
    async with Client(server) as client:
        async def call(name,**params):
            return _result(await client.call_tool(name,params))

        async def wait(study_id):
            deadline=time.monotonic()+60
            while time.monotonic()<deadline:
                status=await call('get_fem_study_status',study_id=study_id)
                if status['status']!='running':
                    return status
                await asyncio.sleep(.05)
            pytest.fail('Study did not finish.')

        capabilities=await call('get_fem_study_capabilities')
        assert capabilities['execution_available']
        coupling=await call('get_fem_coupling_capabilities')
        assert coupling['schedules']['sequential']
        assert not coupling['field_coupled_solver_available']
        assert coupling['transfer_methods']==['identity']
        await call('set_fem_mesh_regions',object_name='Beam',definitions={
            'support':{'kind':'outer_plane','direction':[0,0,-1]},
            'load':{'kind':'outer_plane','direction':[0,0,1]}})
        spec=study_specification()
        started=await call('start_fem_study',study=spec)
        study_id=started['study_id']
        assert started['status']=='running'
        pulse=(directory/'pulse').read_text()
        # Stop during a later candidate, not merely before worker startup.
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            progress=await call('get_fem_study_status',study_id=study_id)
            mesh_jobs=list((directory/'library').glob('.fem-volume-mesh/*/mesh-*/request.json'))
            if progress['candidate_count']>=1 and any(not job.with_name('result.json').exists() for job in mesh_jobs):
                break
            assert progress['status']=='running'
            await asyncio.sleep(.03)
        else:
            pytest.fail('No subsequent live meshing candidate observed.')
        assert (await call('cancel_fem_study',study_id=study_id))['cancellation_requested']
        cancelled=await wait(study_id)
        assert cancelled['status']=='cancelled',cancelled
        assert (await call('resume_fem_study',study_id=study_id))['status']=='running'
        completed=await wait(study_id)
        assert completed['status']=='completed',completed
        assert completed['study_result']['evaluation_count']==4
        assert completed['candidate_count']>=4
        if cancelled['study_result']['candidate_count']>cancelled['study_result']['evaluation_count']:
            assert completed['candidate_count']>4
        assert completed['study_result']['selected']['parameters']=={'width':2,'height':1}
        assert pulse!=(directory/'pulse').read_text()
        selected=completed['study_result']['selected']
        row=await call('get_fem_study_candidate',study_id=study_id,index=selected['index'])
        assert row==selected
        manifest=await call('get_fem_result_manifest',run_id=row['analysis_run']['run_id'])
        assert manifest['status']=='completed'
        specification=await call('get_fem_study_specification',study_id=study_id)
        assert specification['study']['snapshot_sha256']==row['model_sha256']
        original=state.stdio_key
        state.stdio_key=original.model_copy(update={'id':'other-key'})
        try:
            with pytest.raises(Exception,match='unavailable'):
                await call('get_fem_study_status',study_id=study_id)
        finally:
            state.stdio_key=original
        replay=await call('reproduce_fem_study_candidate',study_id=study_id,index=selected['index'])
        reproduced=await wait(replay['study_id'])
        actual=reproduced['study_result']['selected']
        assert actual['metrics']==row['metrics']
        assert actual['mesh']['artifacts']['native']['sha256']==row['mesh']['artifacts']['native']['sha256']
        (directory/'study-receipt.json').write_text(json.dumps(completed,indent=2))
        # A follow-up mesh from the live document must still be the original box.
        mesh=await call('generate_fem_volume_mesh',object_name='Beam',formats=['native'],order=1)
        assert mesh['mesh']['source']['cad_volume_mm3']==pytest.approx(12)
