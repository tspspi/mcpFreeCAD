import asyncio
import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import time

import pytest
from mcp import Client

from mcpfreecad.app import server as app
from mcpfreecad.config.schema import Config
from test_volume_mesh_mcp import exercise_solver, _result
from test_fem_cad_study import study_specification


CCX = os.environ.get('MCPFREECAD_FEM_TEST_CCX') or shutil.which('ccx')


def _stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


@pytest.mark.skipif(os.name != 'posix' or not CCX or not all(shutil.which(name) for name in ('Xvnc', 'xauth', 'FreeCAD')),
                    reason='Requires CalculiX, native FreeCAD GUI and isolated Xvnc display')
def test_native_fem_overlay_through_mcp(tmp_path):
    display = next(i for i in range(90, 120) if not Path(f'/tmp/.X11-unix/X{i}').exists()
                   and not Path(f'/tmp/.X{i}-lock').exists())
    auth = tmp_path/'Xauthority'
    subprocess.run(['xauth', '-f', str(auth), 'add', f':{display}', '.', secrets.token_hex(16)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for name in ('config', 'data', 'cache'):
        (tmp_path/name).mkdir()
    token = secrets.token_urlsafe(24)
    env = os.environ | {'DISPLAY': f':{display}', 'XAUTHORITY': str(auth),
        'XDG_CONFIG_HOME': str(tmp_path/'config'), 'XDG_DATA_HOME': str(tmp_path/'data'),
        'XDG_CACHE_HOME': str(tmp_path/'cache'), 'MCPFREECAD_FEM_TEST_CCX': str(Path(CCX).resolve()),
        'MCPFREECAD_FEM_GUI_TEST_DIRECTORY': str(tmp_path),
        'MCPFREECAD_FEM_GUI_TEST_REPO': str(Path(__file__).resolve().parents[1]),
        'MCPFREECAD_FEM_GUI_TEST_TOKEN': token}
    env.pop('QT_QPA_PLATFORM', None)
    fixture = tmp_path/'fixture.FCMacro'
    shutil.copyfile(Path(__file__).with_name('freecad_gui_fem_overlay_fixture.py'), fixture)
    gui = screen = None
    try:
        with (tmp_path/'xvnc.log').open('w') as xlog, (tmp_path/'gui.log').open('w') as glog:
            screen = subprocess.Popen(['Xvnc', f':{display}', '-geometry', '1280x800', '-depth', '24',
                '-rfbport', '0', '-localhost', '-nolisten', 'tcp', '-auth', str(auth)],
                env=env, stdout=xlog, stderr=subprocess.STDOUT)
            deadline = time.monotonic()+10
            while not Path(f'/tmp/.X11-unix/X{display}').exists():
                assert screen.poll() is None and time.monotonic() < deadline
                time.sleep(.1)
            gui = subprocess.Popen(['FreeCAD', '-u', str(tmp_path/'user.cfg'), '-s', str(tmp_path/'system.cfg'),
                                    str(fixture)], env=env, stdout=glog, stderr=subprocess.STDOUT)
            ready = tmp_path/'ready.json'
            deadline = time.monotonic()+60
            while not ready.exists():
                assert gui.poll() is None and time.monotonic() < deadline, (tmp_path/'gui.log').read_text()[-2000:]
                time.sleep(.1)
            receipt = json.loads(ready.read_text())
            config = Config()
            config.stdio.library_root = str(tmp_path/'library')
            config.bridge.port = receipt['port']
            config.bridge.token = token
            server, state = app._build_fastmcp_server(config)
            asyncio.run(_exercise(server, state, tmp_path))
            asyncio.run(_exercise_study_frames(server, tmp_path))
            from fem_skill_workflow import exercise_skill
            asyncio.run(exercise_skill(server, tmp_path))
            (tmp_path/'stop').touch()
            assert gui.wait(timeout=15) == 0
            assert json.loads((tmp_path/'native-done.json').read_text())['source_restored']
    finally:
        _stop(gui)
        _stop(screen)
        auth.unlink(missing_ok=True)


async def _exercise(server, state, directory):
    async with Client(server) as client:
        run_id = await exercise_solver(client, state, directory)

        async def call(name, **params):
            return _result(await client.call_tool(name, params))

        summary = await call('get_fem_result_summary', run_id=run_id, field_id='displacement', component='z',
                             region={'kind': 'boundary_region', 'name': 'load'})
        assert summary['minimum'] == pytest.approx(-.000005, abs=1e-8)
        sample = await call('read_fem_field_samples', run_id=run_id, field_id='displacement', sample_count=4)
        assert len(sample['values']) == 12
        camera = None
        frame_ids = []
        for field, scale, limits in (('displacement', 1., [0., .005]), ('von_mises', 100., [0., 6.])):
            overlay = await call('show_fem_result_overlay', run_id=run_id, field_id=field, deformation_scale=scale,
                                 value_range=limits, hide_source=True, wireframe=True,
                                 show_vectors=field == 'displacement', max_vectors=12, arrow_length_mm=.3)
            if field == 'displacement':
                assert overlay['vectors']['count'] == 12
                assert overlay['vectors']['reference_magnitude'] > 0
                assert overlay['vector_object']
            overlay_id = overlay['overlay_id']
            info = await call('get_fem_overlay_info', overlay_id=overlay_id)
            assert info == overlay
            check = directory/'check.json'
            answer = directory/'check-result.json'
            answer.unlink(missing_ok=True)
            (directory/'check.tmp').write_text(json.dumps({'overlay_id': overlay_id}))
            (directory/'check.tmp').replace(check)
            deadline = time.monotonic()+5
            while not answer.exists() and time.monotonic() < deadline:
                await asyncio.sleep(.05)
            native = json.loads(answer.read_text())
            check.unlink()
            assert native['maximum_z'] == pytest.approx(2.-.005*scale, abs=.002)
            assert native['glyph_edges'] == (36 if field == 'displacement' else 0)
            assert native['nodes'] > 0 and native['elements'] > 0
            assert native['source_visible'] is False
            assert native['color_mode'] == ('ByNode' if field == 'displacement' else 'ByElement')
            if field=='von_mises':
                assert native['surface_faces']==overlay['surface_face_count']>0
                assert native['surface_color_mode']=='ByElement'
            else:
                assert native['surface_faces']==0
            result = await client.call_tool('capture_fem_result_overlay', {'overlay_id': overlay_id,
                **({'camera': camera} if camera else {'orientation': 'isometric'}), 'width': 900, 'height': 700})
            frame = _result(result)
            if camera is not None:
                assert not frame['fit_view']
                for key, value in camera.items():
                    assert frame['camera'][key] == (value if isinstance(value, str) else pytest.approx(value))
            camera = frame['camera']
            frame_ids.append(frame['frame_id'])
            image, = (block for block in result.content if block.type == 'image')
            data = base64.b64decode(image.data, validate=True)
            assert frame['value_range'] == limits and frame['deformation_scale'] == scale
            chunks = []
            for index in range(frame['chunk_count']):
                chunk = await call('read_fem_frame_chunk', run_id=run_id, frame_id=frame['frame_id'],
                                   sha256=frame['sha256'], chunk_index=index)
                chunks.append(base64.b64decode(chunk['data_base64'], validate=True))
            assert b''.join(chunks) == data
            (directory/f'{field}.png').write_bytes(data)
            assert (await call('clear_fem_result_overlay', overlay_id=overlay_id))['cleared']
        report = await call('get_fem_analysis_report', run_id=run_id, frame_ids=frame_ids)
        assert report['analysis']['study_family'] == 'static_mechanical'
        assert report['meshes'][0]['metadata']['source']['brep_sha256']
        assert report['meshes'][0]['metadata']['source']['parameters']
        assert len(report['frames']) == 2
        assert report['convergence']['status'] == 'not_assessed'
        assert any(summary['quantity'] == 'mechanics.displacement' for summary in report['summaries'])
        (directory/'analysis-report.json').write_text(json.dumps(report, indent=2))

        for field in ('displacement', 'von_mises'):
            overlay = await call('create_fem_result_slice', run_id=run_id, field_id=field,
                                 plane={'origin_mm':[0,0,1], 'normal':[0,0,1]},
                                 hide_source=True, wireframe=True)
            overlay_id = overlay['overlay_id']
            assert overlay['slice']['triangle_count'] > 0
            assert overlay['slice']['geometry'] == 'tet10_eight_linear_subtetrahedra'
            answer.unlink(missing_ok=True)
            (directory/'check.tmp').write_text(json.dumps({'overlay_id':overlay_id}))
            (directory/'check.tmp').replace(check)
            deadline = time.monotonic()+5
            while not answer.exists() and time.monotonic() < deadline:
                await asyncio.sleep(.05)
            native = json.loads(answer.read_text())
            check.unlink()
            assert native['maximum_z'] == pytest.approx(1.)
            assert native['faces'] == overlay['slice']['triangle_count']
            assert native['backface_culling'] is False
            assert native['elements'] == 0
            result = await client.call_tool('capture_fem_result_overlay', {'overlay_id':overlay_id,
                'orientation':'top', 'width':900, 'height':700})
            frame = _result(result)
            assert frame['slice'] == overlay['slice']
            assert frame['camera']['orientation'][3] == pytest.approx(0., abs=1e-5)
            image, = (block for block in result.content if block.type == 'image')
            (directory/f'{field}-slice.png').write_bytes(base64.b64decode(image.data, validate=True))
            opposite=await client.call_tool('capture_fem_result_overlay',{'overlay_id':overlay_id,
                'orientation':'bottom','width':900,'height':700})
            opposite_image,=(block for block in opposite.content if block.type=='image')
            opposite_data=base64.b64decode(opposite_image.data,validate=True)
            (directory/f'{field}-slice-opposite.png').write_bytes(opposite_data)
            # A blank camera-facing field must never pass visual qualification.
            try:
                from PIL import Image
                from io import BytesIO
                for encoded in (base64.b64decode(image.data,validate=True),opposite_data):
                    picture=Image.open(BytesIO(encoded)).convert('RGB')
                    body=picture.crop((0,0,picture.width,picture.height-120))
                    assert sum(1 for r,g,b in body.getdata() if max(r,g,b)-min(r,g,b)>25)>1000
            except ImportError:
                pass

            assert (await call('clear_fem_result_overlay', overlay_id=overlay_id))['cleared']


async def _exercise_study_frames(server,directory):
    async with Client(server) as client:
        async def call(name,**params):
            return _result(await client.call_tool(name,params))

        async def wait(name,**params):
            deadline=time.monotonic()+90
            while time.monotonic()<deadline:
                result=await call(name,**params)
                if result['status']!='running':
                    assert result['status']=='completed',result
                    return result
                await asyncio.sleep(.05)
            pytest.fail('Study or frame sequence did not finish.')

        async def study_and_frames(spec,visualization,label,*,automatic=False,missing=()):
            started=await call('start_fem_study',study=spec,
                               **({'visualization':visualization} if automatic else {}))
            study_id=started['study_id']
            completed=await wait('get_fem_study_status',study_id=study_id)
            if automatic:
                assert 'frame_sequence_id' in completed,completed
                sequence_id=completed['frame_sequence_id']
            else:
                sequence=await call('start_fem_study_frames',study_id=study_id,visualization=visualization)
                sequence_id=sequence['sequence_id']
            state=await wait('get_fem_study_frames_status',study_id=study_id,sequence_id=sequence_id)
            count=completed['candidate_count']
            assert state['frame_count']==count and state['rendered_count']==count-len(missing),state
            frames=[]
            for index in range(count):
                result=await client.call_tool('get_fem_study_frame',{
                    'study_id':study_id,'sequence_id':sequence_id,'index':index})
                frame=_result(result)
                if index in missing:
                    assert frame['status']=='missing' and frame['candidate_status']!='completed'
                    assert not any(block.type=='image' for block in result.content)
                    frames.append(frame)
                    continue
                assert frame['status']=='rendered',frame
                image,=(block for block in result.content if block.type=='image')
                data=base64.b64decode(image.data,validate=True)
                row=await call('get_fem_study_candidate',study_id=study_id,index=index)
                assert frame['parameters']==row['parameters']
                assert frame['geometry_sha256']==row['geometry_sha256']
                assert frame['camera_reference']==state['camera']
                for key in ('position','orientation','height','focalDistance'):
                    assert frame['camera'][key]==pytest.approx(state['camera'][key],abs=1e-5)
                if visualization['kind']=='fem':
                    assert frame['geometry_source']=='immutable_result_mesh'
                    assert frame['mesh_sha256']==row['mesh']['artifacts']['native']['sha256']
                    assert frame['result_sha256']==row['analysis_run']['result_sha256']
                    assert frame['value_range']==state['value_range']
                    assert frame['deformation_scale']==visualization['deformation_scale']
                else:
                    assert frame['geometry_source']=='retained_brep'
                    assert frame['mesh_sha256'] is None and frame['result_sha256'] is None
                    assert row['geometry_artifact']['sha256']==frame['geometry_sha256']
                chunks=[]
                for chunk in range(frame['chunk_count']):
                    reply=await call('read_fem_study_frame_chunk',study_id=study_id,sequence_id=sequence_id,
                                      index=index,sha256=frame['sha256'],chunk_index=chunk)
                    chunks.append(base64.b64decode(reply['data_base64'],validate=True))
                assert b''.join(chunks)==data
                (directory/f'{label}-{index:02d}.png').write_bytes(data)
                frames.append(frame)
            (directory/f'{label}-frames.json').write_text(json.dumps({'state':state,'frames':frames},indent=2))
            return frames

        await call('set_fem_mesh_regions',object_name='Beam',definitions={
            'support':{'kind':'outer_plane','direction':[0,0,-1]},
            'load':{'kind':'outer_plane','direction':[0,0,1]}})
        assert (await call('get_fem_study_capabilities'))['frame_rendering_available']
        load=study_specification()
        load['variables']=[{'id':'load','type':'real','unit':'N','values':[-10,-20,-30],
                           'target':{'kind':'analysis_constant','binding':'load','component':2}}]
        load['objectives']=[]; load['constraints']=[]
        visual={'kind':'fem','field_id':'displacement','display_unit':'mm','deformation_scale':100,
                'width':900,'height':700,'orientation':'isometric'}
        frames=await study_and_frames(load,visual,'load',automatic=True)
        assert len({frame['mesh_sha256'] for frame in frames})==1
        assert len({frame['result_sha256'] for frame in frames})==3
        assert frames[0]['value_range'][1]==pytest.approx(.005,rel=.002)
        design=study_specification()
        design['generation']={'method':'explicit','candidates':[{'width':2,'height':1},{'width':3,'height':2}]}
        frames=await study_and_frames(design,{**visual,'value_range':[0,.005]},'design')
        assert len({frame['mesh_sha256'] for frame in frames})==2
        cad=study_specification()
        del cad['analysis']; del cad['solver']
        cad['metrics']=[{'id':'volume','unit':'mm3','source':{'kind':'geometry','measure':'volume'}}]
        cad['constraints']=[]
        cad['variables'][1]['values']=[1,-1,2]
        cad['generation']={'method':'explicit','candidates':[{'width':2,'height':1},
                                                            {'width':2,'height':-1},{'width':3,'height':2}]}
        frames=await study_and_frames(cad,{'kind':'cad','width':900,'height':700,'orientation':'isometric'},
                                    'cad',missing=(1,))
        assert len({frame['geometry_sha256'] for frame in frames if frame['status']=='rendered'})==2
