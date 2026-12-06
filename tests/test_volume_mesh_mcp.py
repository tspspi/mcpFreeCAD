import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import time
from zipfile import ZipFile

from mcp import Client
import pytest

from mcpfreecad.app import server as app
from mcpfreecad.config.schema import Config
from mcpfreecad.fem.contracts import ANALYSIS_SCHEMA
from mcpfreecad.fem.results import read_result
from mcpfreecad.volume_mesh.handoff import read_native


FREECAD = shutil.which("FreeCADCmd") or shutil.which("freecadcmd")


@pytest.mark.skipif(FREECAD is None or os.name != "posix", reason="requires POSIX FreeCADCmd")
def test_mcp_volume_mesh_through_headless_freecad(tmp_path):
    fixture = Path(__file__).with_name("freecadcmd_fem_volume_fixture.py")
    env = os.environ | {"MCPFREECAD_FEM_TEST_DIRECTORY": str(tmp_path)}
    with (tmp_path / "bridge.log").open("w+") as log:
        process = subprocess.Popen([FREECAD, "-u", str(tmp_path / "user.cfg"),
                                    "-s", str(tmp_path / "system.cfg"), str(fixture)],
                                   env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            ready = tmp_path / "ready.json"
            deadline = time.monotonic() + 20
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            if not ready.exists():
                log.seek(0)
                pytest.fail(log.read())
            receipt = json.loads(ready.read_text())
            config = Config()
            config.stdio.library_root = str(tmp_path / "library")
            config.bridge.port = receipt["port"]
            config.bridge.token = "fem-fixture"
            server, state = app._build_fastmcp_server(config)
            asyncio.run(exercise_mesh(server, state, tmp_path))
        finally:
            (tmp_path / "stop").touch()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


async def _mesh(client, **request):
    return _result(await client.call_tool('generate_fem_volume_mesh', request))


def _result(response):
    if response.is_error:
        raise RuntimeError(response.content[0].text)
    if response.structured_content is not None:
        return response.structured_content
    return json.loads(response.content[0].text)


async def _download(client, metadata, fmt):
    blocks = []
    for index in range(metadata['chunk_count']):
        chunk = await client.call_tool('read_fem_mesh_chunk', {
            'format': fmt, 'chunk_index': index, 'sha256': metadata['sha256']})
        data = _result(chunk)
        assert data['offset'] == index * metadata['chunk_bytes']
        blocks.append(base64.b64decode(data['data_base64'], validate=True))
    artifact = b''.join(blocks)
    assert len(artifact) == metadata['size_bytes']
    assert hashlib.sha256(artifact).hexdigest() == metadata['sha256']
    return artifact


async def _check_live_event_loop(mesh_task, directory):
    pulse = directory / "pulse"
    deadline = time.monotonic() + 10
    while not mesh_task.done() and time.monotonic() < deadline:
        jobs = list((directory / "library").glob(".fem-volume-mesh/*/mesh-*/request.json"))
        for request in jobs:
            result = request.with_name("result.json")
            if not result.exists():
                initial = pulse.read_text()
                await asyncio.sleep(0.10)
                if request.exists() and not result.exists() and pulse.read_text() != initial:
                    return
        await asyncio.sleep(0.05)
    if mesh_task.done():
        mesh_task.result()
    pytest.fail("The Qt event loop did not advance while the FEM worker was active.")


async def exercise_mesh(server, state, directory):
    async with Client(server) as client:
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert {'get_fem_mesh_capabilities', 'generate_fem_volume_mesh', 'read_fem_mesh_chunk'} <= tools
        assert 'simulate_cam_job' not in tools
        capabilities = _result(await client.call_tool('get_fem_mesh_capabilities', {}))
        assert capabilities['mesh_generation_available']
        assert set(capabilities['element_types']) == {'tet4', 'tet10'}
        assert {entry['id'] for entry in capabilities['external_solvers']} == {'calculix', 'elmer'}
        if os.environ.get('MCPFREECAD_FEM_TEST_CCX'):
            assert next(item for item in capabilities['external_solvers'] if item['id'] == 'calculix')['detected']
        saved = _result(await client.call_tool('set_fem_mesh_regions', {
            'object_name': 'Plate', 'definitions': {
                'support': {'kind': 'outer_plane', 'direction': [-1, 0, 0]},
                'bore': {'kind': 'cylinder', 'direction': [0, 0, 1], 'origin': [6, 4, 0]},
            }}))
        assert saved['resolved'] == {'support': ['Face1'], 'bore': ['Face7']}
        assert _result(await client.call_tool('get_fem_mesh_regions', {'object_name': 'Plate'})) == saved
        linear = await _mesh(client, object_name='Plate', order=1, layer_size=1.5)
        fine = await _mesh(client, object_name='Plate', order=1, size=1, layer_size=1, max_size=2)
        assert fine['mesh']['elements']['count'] > linear['mesh']['elements']['count']
        assert fine['mesh']['quality']['maximum_edge_mm'] <= 2
        pending = asyncio.create_task(_mesh(client, object_name='Plate', order=2, layer_size=1.5,
                                           local_sizes={'bore': 0.06}, min_size=0.0001, max_size=5,
                                           material_region='PlateAluminium'))
        try:
            await _check_live_event_loop(pending, directory)
        finally:
            mesh = await pending
        assert mesh['mesh']['elements']['count'] > linear['mesh']['elements']['count']
        assert mesh['mesh']['elements']['type'] == 'tet10'
        assert mesh['mesh']['quality']['minimum_jacobian_mm3'] > 0
        assert 0.0001 <= mesh['mesh']['quality']['minimum_edge_mm']
        assert mesh['mesh']['quality']['maximum_edge_mm'] <= 5
        assert mesh['mesh']['quality']['volume_mm3'] == pytest.approx(
            mesh['mesh']['source']['cad_volume_mm3'], rel=1e-3)
        assert mesh['calculix']['material_regions']['PlateAluminium'] == 'SOLID_1'
        native = await _download(client, mesh['artifacts']['native'], 'native')
        calculix = await _download(client, mesh['artifacts']['calculix'], 'calculix')
        (directory / 'named.zip').write_bytes(native)
        handed_off = read_native(directory / 'named.zip', expected_sha256=mesh['artifacts']['native']['sha256'])
        assert len(list(handed_off.region_sides('bore'))) == len(handed_off.boundary['Face7']) // 2
        assert mesh['calculix']['analysis_regions']['bore']['surface'].startswith('REGION_')
        with ZipFile(BytesIO(native)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest == mesh['mesh']
            points = list(struct.iter_unpack('<ddd', archive.read(manifest['nodes']['file'])))
            assert min(z for x, y, z in points) == pytest.approx(20)
            assert max(z for x, y, z in points) == pytest.approx(28)
            assert min(y for x, y, z in points) == pytest.approx(-8)
        assert b'*ELEMENT,TYPE=C3D10,ELSET=SOLID_1' in calculix
        stack = await _mesh(client, object_name='LayeredPlate', order=2, layer_size=1.5,
                            local_sizes={'Solid1/Face7': 0.07},
                            material_regions={'Solid1': 'Aluminium', 'Solid2': 'Copper'})
        assert {region['name'] for region in stack['mesh']['material_regions']} == {'Aluminium', 'Copper'}
        interfaces = [group for group in stack['mesh']['boundary_groups'] if group['location'] == 'interface']
        assert len(interfaces) == 2 and interfaces[0]['count'] == interfaces[1]['count']
        stack_bytes = await _download(client, stack['artifacts']['native'], 'native')
        with ZipFile(BytesIO(stack_bytes)) as archive:
            tets = list(struct.iter_unpack('<10I', archive.read(stack['mesh']['elements']['file'])))
            nodes = []
            for interface in interfaces:
                pairs = struct.iter_unpack('<II', archive.read(interface['file']))
                positions = ((0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3))
                nodes.append({tuple(sorted(tets[index][i] for i in positions[side])) for index, side in pairs})
            assert nodes[0] == nodes[1]
        with pytest.raises(Exception, match="Element limit"):
            await _mesh(client, object_name='Plate', max_elements=3)
        with pytest.raises(Exception, match="memory budget"):
            await _mesh(client, object_name='Plate', order=2, size=0.03, max_memory_mib=1,
                        max_elements=500_000, max_nodes=500_000)
        pocket = await _mesh(client, object_name='Pocket', order=2)
        assert pocket['mesh']['source']['meshing_method'] == 'sampled_delaunay'
        assert pocket['mesh']['source']['boundary_recovery'] == 'coplanar_patches'
        assert pocket['mesh']['source']['relative_volume_error'] < .001
        assert pocket['mesh']['quality']['minimum_jacobian_mm3'] > 0
        assert len(pocket['calculix']['boundary_groups']) == 8
        pocket_native = await _download(client, pocket['artifacts']['native'], 'native')
        (directory / 'pocket.zip').write_bytes(pocket_native)
        assert len(read_native(directory / 'pocket.zip').boundary) == 8
        saved = _result(await client.call_tool('set_fem_mesh_regions', {
            'object_name': 'CurvedCavity', 'definitions': {
                'cavity_wall': {'kind': 'inner_shell', 'seed': [0, 0, 0]},
            }}))
        assert len(saved['resolved']['cavity_wall']) == 1
        curved = await _mesh(client, object_name='CurvedCavity', order=2, deflection=0.15,
                             size=5, local_sizes={'cavity_wall': 1.3}, max_size=7.5)
        details = curved['mesh']['source']
        assert details['meshing_method'] == 'radial_curved_cavity'
        assert details['cavity_boundary_max_edge_mm'] <= 1.3
        assert details['first_radial_layer_max_mm'] < details['last_radial_layer_max_mm']
        assert details['sampled_cavity_chord_error_mm'] + details['sampled_cad_witness_error_mm'] <= .15
        assert curved['mesh']['analysis_regions'] == saved['resolved']
        assert curved['mesh']['quality']['maximum_edge_mm'] <= 7.5
        rounded = await _mesh(client, object_name='CurvedEnclosure', order=2, deflection=.25)
        rounded_source = rounded['mesh']['source']
        assert rounded_source['boundary_recovery'] == 'projected_cavity'
        assert rounded_source['relative_volume_error'] < .02
        assert rounded['mesh']['quality']['minimum_jacobian_mm3'] > 0
        assert len(rounded['calculix']['boundary_groups']) == 2
        await client.call_tool('list_documents', {})
        original = state.stdio_key
        state.stdio_key = original.model_copy(update={'id': 'other-key'})
        try:
            with pytest.raises(Exception, match="unavailable"):
                _result(await client.call_tool('read_fem_mesh_chunk', {
                    'format': 'native', 'sha256': mesh['artifacts']['native']['sha256']
                }))
        finally:
            state.stdio_key = original
        solvers = _result(await client.call_tool('get_fem_solver_capabilities', {}))['solvers']
        calculix = next(item for item in solvers if item['id'] == 'calculix')
        if os.environ.get('MCPFREECAD_FEM_TEST_CCX'):
            assert calculix['execution_available']
        if calculix['execution_available']:
            await exercise_solver(client, state, directory)


async def exercise_solver(client, state, directory):
    await client.call_tool('set_fem_mesh_regions', {'object_name': 'ReferenceBeam', 'definitions': {
        'support': {'kind': 'outer_plane', 'direction': [0, 0, -1]},
        'load': {'kind': 'outer_plane', 'direction': [0, 0, 1]},
    }})
    mesh = await _mesh(client, object_name='ReferenceBeam', order=2, layer_size=.7, material_region='solid')
    digest = mesh['artifacts']['native']['sha256']

    def binding(name, port, quantity, unit, value, kind, region):
        return {'id': name, 'port': port, 'target': {'mesh': 'body', 'kind': kind, 'name': region},
                'data': {'kind': 'constant', 'quantity': quantity, 'unit': unit, 'value': value}}

    analysis = {'schema': ANALYSIS_SCHEMA, 'id': 'compression', 'study_family': 'static_mechanical',
                'meshes': [{'id': 'body', 'sha256': digest}], 'inputs': [
                    binding('E', 'young_modulus', 'mechanics.young_modulus', 'MPa', 2000, 'material_region', 'solid'),
                    binding('nu', 'poisson_ratio', 'mechanics.poisson_ratio', '1', 0, 'material_region', 'solid'),
                    binding('support', 'displacement', 'mechanics.displacement', 'm', [0, 0, 0], 'boundary_region', 'support'),
                    binding('load', 'pressure', 'mechanics.pressure', 'MPa', 5, 'boundary_region', 'load'),
                ]}
    started = _result(await client.call_tool('start_fem_analysis', {'solver_id': 'calculix', 'analysis': analysis}))
    run_id = started['run_id']
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status = _result(await client.call_tool('get_fem_analysis_status', {'run_id': run_id}))
        if status['status'] != 'running':
            break
        await asyncio.sleep(.05)
    assert status['status'] == 'completed', status
    manifest = _result(await client.call_tool('get_fem_result_manifest', {'run_id': run_id}))
    assert {field['id'] for field in manifest['fields']} == {'displacement', 'stress', 'strain', 'von_mises'}
    assert all(field['domain']['sha256'] == digest for field in manifest['fields'])
    result = status['result']
    path = directory / 'result.zip'
    with path.open('wb') as stream:
        for index in range(result['chunk_count']):
            chunk = _result(await client.call_tool('read_fem_result_chunk', {
                'run_id': run_id, 'sha256': result['sha256'], 'chunk_index': index}))
            assert chunk['offset'] == index * result['chunk_bytes']
            stream.write(base64.b64decode(chunk['data_base64'], validate=True))
    _, _, fields = read_result(path, expected_sha256=result['sha256'], field_ids=['displacement'])
    assert min(fields['displacement'][2::3]) == pytest.approx(-.000005, abs=1e-8)
    original = state.stdio_key
    state.stdio_key = original.model_copy(update={'id': 'other-key'})
    try:
        with pytest.raises(Exception, match='unavailable'):
            _result(await client.call_tool('get_fem_result_manifest', {'run_id': run_id}))
    finally:
        state.stdio_key = original
    return run_id
