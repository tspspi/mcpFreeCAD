from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace

import pytest

from mcpfreecad.fem import bridge
from mcpfreecad.fem.contracts import ANALYSIS_SCHEMA
from mcpfreecad.fem.quantities import ContractError
from mcpfreecad.fem.results import write_result


def test_bridge_job_cancellation_and_owner_scope(tmp_path, monkeypatch):
    entered = Event()

    class Registry:
        def run(self, solver, definition, meshes, directory, limits, *, cancelled):
            entered.set()
            deadline = monotonic() + 5
            while not cancelled() and monotonic() < deadline:
                sleep(.01)
            assert cancelled()
            directory.mkdir()
            manifest = {'schema': 'mcpfreecad.fem.result.v1', 'id': definition['id'],
                        'analysis_sha256': 'a' * 64, 'status': 'cancelled', 'fields': [],
                        'backend': {'id': 'test', 'version': '1', 'adapter_revision': '1'}}
            result_path = directory / 'result.zip'
            from mcpfreecad.fem.quantities import standard_registry
            digest = write_result(result_path, manifest, {}, standard_registry())
            return {'status': 'cancelled', 'result_sha256': digest, 'result_path': str(result_path)}

    monkeypatch.setattr(bridge, '_registry', lambda executable: Registry())
    monkeypatch.setattr(bridge, 'read_native', lambda *args, **kwargs: object())
    app = SimpleNamespace(ParamGet=lambda name: SimpleNamespace(GetBool=lambda *args: True))
    params = {'library_root': str(tmp_path), 'mesh_owner': 'a'*64}
    analysis = {'schema': ANALYSIS_SCHEMA, 'id': 'test', 'study_family': 'static_mechanical',
                'meshes': [{'id': 'body', 'sha256': 'b'*64}], 'inputs': []}
    started = bridge.execute('start_fem_analysis', {**params, 'analysis': analysis, 'solver_id': 'calculix'}, app, None)
    query = {**params, 'run_id': started['run_id']}
    try:
        assert entered.wait(timeout=2)
        with pytest.raises(ContractError, match='already active'):
            bridge.execute('start_fem_analysis', {**params, 'analysis': analysis, 'solver_id': 'calculix'}, app, None)
        with pytest.raises(ContractError, match='unavailable'):
            bridge.execute('cancel_fem_analysis', {**query, 'mesh_owner': 'c'*64}, app, None)
    finally:
        assert bridge.execute('cancel_fem_analysis', query, app, None)['cancellation_requested']
    deadline = monotonic() + 3
    while monotonic() < deadline:
        status = bridge.execute('get_fem_analysis_status', query, app, None)
        if status['status'] != 'running':
            break
        sleep(.01)
    assert status['status'] == 'cancelled'
    assert bridge.execute('get_fem_result_manifest', query, app, None)['status'] == 'cancelled'


def test_bridge_reads_packed_auxiliary_windows(tmp_path):
    from array import array
    from mcpfreecad.fem.quantities import standard_registry
    owner='a'*64
    run_id='b'*32
    directory=tmp_path/'.fem-analysis'/owner/run_id
    (directory/'solver').mkdir(parents=True)
    field={'id':'temperature','quantity':'thermal.temperature','unit':'K','frame':'document_world',
           'association':'node','domain':{'kind':'mesh','id':'body','sha256':'c'*64},
           'components':['value'],'shape':[2,1],'dtype':'f64le',
           'axes':[{'id':'node','kind':'entity','count':2}],
           'layout':{'kind':'sparse','domain_count':10}}
    manifest={'schema':'mcpfreecad.fem.result.v1','id':'run','analysis_sha256':'d'*64,
              'backend':{'id':'test','version':'1','adapter_revision':'1'},'status':'completed','fields':[field]}
    path=directory/'solver'/'result.zip'
    identity=write_result(path,manifest,{'temperature':array('d',[280,290])},standard_registry(),
                          auxiliary={'temperature':{'entity_ids':array('Q',[2,7])}})
    bridge._save_status(directory,{'status':'completed','result':{'sha256':identity,'max_decoded_bytes':1024*1024}})
    params={'library_root':str(tmp_path),'mesh_owner':owner,'run_id':run_id,'field_id':'temperature',
            'member':'entity_ids','first':1,'count':1}
    result=bridge.execute('read_fem_field_auxiliary',params,SimpleNamespace(),None)
    assert result['values']==[7]
    with pytest.raises(ContractError,match='response budget'):
        bridge.execute('read_fem_field_auxiliary',{**params,'count':16385},SimpleNamespace(),None)


def test_calculix_discovery_without_installed_solver(tmp_path, monkeypatch):
    """A missing custom executable or empty standard PATH leaves meshing usable."""
    from mcpfreecad.volume_mesh.solver_capabilities import external_solvers

    class Preferences:
        def __init__(self, standard):
            self.standard = standard

        def GetBool(self, key, default):
            return self.standard

        def GetString(self, key, default):
            return str(tmp_path/'missing-ccx')

    monkeypatch.setenv('PATH', str(tmp_path))
    for standard in (True, False):
        app = SimpleNamespace(ParamGet=lambda name: Preferences(standard))
        solver, = bridge._registry(bridge._executable(app)).discover()
        assert solver['id'] == 'calculix'
        assert not solver['detected'] and not solver['execution_available']
        mesh = next(s for s in external_solvers(app) if s['id'] == 'calculix')
        assert not mesh['detected'] and not mesh['mcp_execution_available']
        assert 'calculix' in mesh['mesh_formats']


def test_calculix_discovery_standard_and_custom_preferences(tmp_path, monkeypatch):
    import os
    from pathlib import Path
    import shutil
    from mcpfreecad.volume_mesh.solver_capabilities import external_solvers

    actual = os.environ.get('MCPFREECAD_FEM_TEST_CCX') or shutil.which('ccx')
    if not actual or os.name != 'posix':
        pytest.skip('Requires an installed CalculiX executable on POSIX.')
    actual = str(Path(actual).resolve())
    (tmp_path/'ccx').symlink_to(actual)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ.get('PATH', ''))

    class Preferences:
        def __init__(self, standard):
            self.standard = standard

        def GetBool(self, key, default):
            return self.standard

        def GetString(self, key, default):
            return actual

    for standard in (True, False):
        app = SimpleNamespace(ParamGet=lambda name: Preferences(standard))
        registry = bridge._registry(bridge._executable(app))
        assert registry.adapter('calculix').executable == actual
        solver, = registry.discover()
        assert solver['detected'] and solver['execution_available']
        assert solver['backend_version'] != 'unknown'
        assert {s['id'] for s in solver['studies']} == {'static_mechanical', 'transient_mechanical', 'steady_thermal', 'transient_thermal', 'steady_thermoelastic'}
        mesh = next(s for s in external_solvers(app) if s['id'] == 'calculix')
        assert mesh['detected'] and mesh['mcp_execution_available']


def test_fem_api_index_matches_exported_tools():
    import ast
    from pathlib import Path
    import re

    root = Path(__file__).resolve().parents[1]
    names = set()
    for name in ('fem_tools.py', 'volume_mesh_tools.py'):
        source = ast.parse((root/'mcpfreecad'/'app'/name).read_text())
        names.update(node.name for node in ast.walk(source)
                     if isinstance(node, ast.FunctionDef) and '_fem_' in node.name
                     and not node.name.startswith('register_'))
    documented = re.findall(r'^\| `([a-z_]+)` \|',
                           (root/'docs/fem-mcp-api.md').read_text(), re.M)
    assert len(documented) == len(names) == 35
    assert set(documented) == names
