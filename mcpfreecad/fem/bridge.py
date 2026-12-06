"""FreeCAD-host FEM execution and per-client result artifact delivery."""

from base64 import b64encode
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
from threading import Event, Lock, Thread
from uuid import uuid4

from .adapters import SolverRegistry
from .calculix import CalculixAdapter
from .elmer import ElmerAdapter
from .contracts import identifier, object_record, validate_analysis
from .inspection import field_descriptor, summarize, select_display_axes
from .quantities import ContractError, standard_registry
from .results import read_result, read_result_auxiliary
from .solver_process import RunLimits
from .slices import prepare_slice
from .visualization import capture_overlay, clear_overlay, create_overlay, overlay_info, prepare_overlay, prepare_vectors
from ..volume_mesh.handoff import read_native


COMMANDS = frozenset({'get_fem_solver_capabilities', 'get_fem_coupling_capabilities', 'start_fem_analysis', 'get_fem_analysis_status',
                      'cancel_fem_analysis', 'get_fem_result_manifest', 'read_fem_result_chunk',
                      'get_fem_result_summary', 'read_fem_field_samples', 'read_fem_field_auxiliary', 'show_fem_result_overlay', 'create_fem_result_slice',
                      'get_fem_overlay_info', 'clear_fem_result_overlay', 'capture_fem_result_overlay',
                      'read_fem_frame_chunk', 'get_fem_analysis_report',
                      'get_fem_study_capabilities', 'start_fem_study', 'get_fem_study_status',
                      'get_fem_study_specification', 'get_fem_study_candidate', 'cancel_fem_study',
                      'resume_fem_study', 'reproduce_fem_study_candidate',
                      'start_fem_study_frames', 'get_fem_study_frames_status', 'get_fem_study_frame',
                      'read_fem_study_frame_chunk', 'cancel_fem_study_frames'})
_OWNER = re.compile(r'[0-9a-f]{64}')
_RUN_ID = re.compile(r'[0-9a-f]{32}')
_CHUNK_BYTES = 192 * 1024
_MAX_INLINE_IMAGE = 4 * 1024 * 1024
_ACTIVE = {}
_LOCK = Lock()


def _executable(app):
    preferences = app.ParamGet('User parameter:BaseApp/Preferences/Mod/Fem/Ccx')
    return ('ccx' if preferences.GetBool('UseStandardCcxLocation', True)
            else preferences.GetString('ccxBinaryPath', ''))


def _solver_executables(app):
    preferences = app.ParamGet('User parameter:BaseApp/Preferences/Mod/Fem/Elmer')
    elmer = ('ElmerSolver' if preferences.GetBool('UseStandardElmerLocation', True)
             else preferences.GetString('elmerBinaryPath', ''))
    return {'calculix': _executable(app), 'elmer': elmer}


def _registry(executable):
    registry = SolverRegistry(standard_registry())
    # Older persistent studies recorded just the CalculiX executable.
    if isinstance(executable, str):
        registry.register(CalculixAdapter(executable))
    else:
        registry.register(CalculixAdapter(executable['calculix']))
        registry.register(ElmerAdapter(executable['elmer']))
    return registry


def _directories(params):
    owner = params.get('mesh_owner')
    if not isinstance(owner, str) or not _OWNER.fullmatch(owner):
        raise ContractError('A valid FEM artifact owner is required.')
    library = Path(params['library_root']).expanduser()
    return library / '.fem-analysis' / owner, library / '.fem-volume-mesh' / owner


def _run_directory(params):
    base, _ = _directories(params)
    run_id = params.get('run_id')
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise ContractError('Invalid FEM run identifier.')
    directory = base / run_id
    if not (directory / 'status.json').is_file():
        raise ContractError('FEM run is unavailable in this library.')
    return directory


def _save_status(directory, status):
    temporary = directory / 'status.tmp'
    temporary.write_text(json.dumps(status, allow_nan=False), encoding='utf-8')
    temporary.replace(directory / 'status.json')


def _status(directory):
    with _LOCK:
        status = json.loads((directory / 'status.json').read_text(encoding='utf-8'))
        if status['status'] == 'running':
            if directory not in _ACTIVE:
                status = {**status, 'status': 'untracked', 'reason': 'Run is no longer tracked by this bridge.'}
    return status


def _run(directory, mesh_directory, definition, solver_id, executable, limits, cancel):
    status = {'run_id': directory.name, 'analysis_id': definition['id'], 'solver': solver_id, 'status': 'running'}
    try:
        registry = _registry(executable)
        meshes = {}
        for reference in definition['meshes']:
            mesh_hash = reference['sha256']
            path = mesh_directory / (mesh_hash + '.zip')
            meshes[reference['id']] = read_native(path, expected_sha256=mesh_hash)
        receipt = registry.run(solver_id, definition, meshes, directory / 'solver', limits,
                               cancelled=cancel.is_set)
        result = Path(receipt.pop('result_path'))
        size = result.stat().st_size
        status.update(receipt)
        status['result'] = {'sha256': receipt['result_sha256'], 'size_bytes': size,
                            'chunk_bytes': _CHUNK_BYTES, 'chunk_count': (size + _CHUNK_BYTES-1)//_CHUNK_BYTES,
                            'max_decoded_bytes': limits.file_mib * 1024 * 1024}
    except Exception as error:
        status.update(status='cancelled' if cancel.is_set() else 'failed', reason=str(error))
    finally:
        try:
            _save_status(directory, status)
        finally:
            with _LOCK:
                _ACTIVE.pop(directory, None)


def _start(params, executable):
    base, mesh_directory = _directories(params)
    definition = validate_analysis(params.get('analysis'), standard_registry())
    if len(json.dumps(definition, allow_nan=False).encode('utf-8')) > 1024 * 1024:
        raise ContractError('Analysis definition exceeds its byte budget.')
    solver_id = identifier(params.get('solver_id'), 'Solver ID')
    limits = RunLimits(**object_record(params.get('limits', {}), 'Solver limits'))
    directory = base / uuid4().hex
    cancel = Event()
    status = {'run_id': directory.name, 'analysis_id': definition['id'], 'solver': solver_id, 'status': 'running'}
    with _LOCK:
        if _ACTIVE:
            raise ContractError('A FEM solver run is already active on this bridge.')
        directory.mkdir(parents=True)
        _save_status(directory, status)
        _ACTIVE[directory] = cancel
        try:
            Thread(target=_run, args=(directory, mesh_directory, definition, solver_id, executable, limits, cancel),
                   daemon=True).start()
        except Exception:
            _ACTIVE.pop(directory, None)
            _save_status(directory, {**status, 'status': 'failed', 'reason': 'Could not start solver worker.'})
            raise
    return status


def _result(directory):
    status = _status(directory)
    result = status.get('result')
    if result is None:
        raise ContractError('This FEM run has no result artifact.')
    return directory / 'solver' / 'result.zip', result


def _field_result(path, result, field_id):
    identifier(field_id, 'Field ID')
    _, manifest, values = read_result(path, field_ids=[field_id], expected_sha256=result['sha256'],
                                      max_bytes=result['max_decoded_bytes'])
    return field_descriptor(manifest, field_id), values[field_id]


def _report(directory, path, result, params):
    _, manifest, _ = read_result(path, expected_sha256=result['sha256'],
                                 max_bytes=result['max_decoded_bytes'])
    with (directory / 'solver' / 'analysis.json').open('rb') as stream:
        raw = stream.read(1024*1024+1)
    if len(raw) > 1024*1024 or sha256(raw).hexdigest() != manifest['analysis_sha256']:
        raise ContractError('Report analysis identity differs from the result.')
    analysis = json.loads(raw)
    _, mesh_directory = _directories(params)
    mesh_reports = []
    for reference in analysis['meshes']:
        mesh_hash = reference['sha256']
        mesh = read_native(mesh_directory / (mesh_hash+'.zip'), expected_sha256=mesh_hash)
        mesh_reports.append({'id': reference['id'], 'sha256': mesh_hash, 'metadata': mesh.manifest})
    requests = params.get('summaries')
    if requests is None:
        requests = [{'field_id': field['id'], 'component': component}
                    for field in manifest['fields']
                    for component in (['magnitude'] if field['components'] == ['x', 'y', 'z']
                                      else field['components'])]
    if not isinstance(requests, list) or len(requests) > 64:
        raise ContractError('Report accepts up to 64 summary selections.')
    summaries = []
    field = values = None
    for request in requests:
        request = object_record(request, 'Summary selection')
        if field is None or field['id'] != request.get('field_id'):
            field, values = _field_result(path, result, request.get('field_id'))
        region = request.get('region')
        mesh = None
        if region is not None:
            if field['domain'].get('kind') != 'mesh':
                raise ContractError('Region selection requires a mesh-associated field.')
            mesh_hash = field['domain']['sha256']
            mesh = read_native(mesh_directory / (mesh_hash+'.zip'), expected_sha256=mesh_hash)
        summaries.append(summarize(field, values, component=request.get('component'),
            complex_projection=request.get('complex_projection'), mesh=mesh, region=region,
            axis_selection=request.get('axis_selection')))
    frame_ids = params.get('frame_ids') or []
    if not isinstance(frame_ids, list) or len(frame_ids) > 64:
        raise ContractError('Report accepts up to 64 frame references.')
    frames = []
    for frame_id in frame_ids:
        if not isinstance(frame_id, str) or not _RUN_ID.fullmatch(frame_id):
            raise ContractError('Invalid FEM frame identifier.')
        try:
            frame = json.loads((directory/'frames'/(frame_id+'.json')).read_text(encoding='utf-8'))
        except FileNotFoundError as error:
            raise ContractError('Report frame is unavailable in this run.') from error
        if frame['result_sha256'] != result['sha256']:
            raise ContractError('Report frame result identity differs.')
        frames.append(frame)
    return {'schema': 'mcpfreecad.fem.report.v1', 'run_id': directory.name,
            'result_sha256': result['sha256'], 'analysis': analysis, 'meshes': mesh_reports,
            'result_manifest': manifest, 'summaries': summaries, 'frames': frames,
            'convergence': _status(directory).get('convergence', {'status': 'not_assessed', 'reason': 'Single mesh analysis.'})}



def execute(command, params, app, dispatcher, get_document=None, gui=None):
    def on_cad_thread(callback):
        if dispatcher is not None and getattr(app, 'GuiUp', False):
            return dispatcher.call(callback, {})
        return callback()

    from . import study_bridge, study_frames
    if command in study_frames.COMMANDS:
        return study_frames.execute(command, params, app, gui, on_cad_thread)
    if command in study_bridge.COMMANDS:
        response = study_bridge.execute(command, params, app, on_cad_thread, get_document, gui)
        if command == 'get_fem_study_capabilities':
            response['frame_rendering_available'] = gui is not None and bool(getattr(app, 'GuiUp', False))
        return response
    if command == 'get_fem_coupling_capabilities':
        from .coupling import CouplingOperators
        solvers=_registry(on_cad_thread(lambda:_solver_executables(app))).discover()
        return {**CouplingOperators().capabilities(),'solvers':solvers,
                'field_coupled_solver_available':any(
                    solver['execution_available'] and 'field' in port['representations']
                    for solver in solvers for study in solver['studies'] for port in study['inputs'])}
    if command in ('get_fem_solver_capabilities', 'start_fem_analysis'):
        executable = on_cad_thread(lambda: _solver_executables(app))
        if command == 'get_fem_solver_capabilities':
            return {'solvers': _registry(executable).discover()}
        return _start(params, executable)
    if command in ('get_fem_overlay_info', 'clear_fem_result_overlay', 'capture_fem_result_overlay'):
        _directories(params)
        if get_document is None:
            raise ContractError('FEM overlay requires a CAD document.')
        owner = params['mesh_owner']
        overlay_id = identifier(params.get('overlay_id'), 'Overlay ID')
        def document():
            return get_document(params.get('document_name'))
        if command == 'get_fem_overlay_info':
            return on_cad_thread(lambda: overlay_info(document(), overlay_id, owner))
        if command == 'clear_fem_result_overlay':
            return on_cad_thread(lambda: clear_overlay(document(), overlay_id, owner))
        if gui is None:
            raise ContractError('FEM frame rendering requires FreeCADGui.')
        metadata = on_cad_thread(lambda: overlay_info(document(), overlay_id, owner))
        directory = _run_directory({**params, 'run_id': metadata['run_id']})
        frames = directory / 'frames'
        frames.mkdir(exist_ok=True)
        frame_id = uuid4().hex
        destination = frames / (frame_id + '.png')
        frame = on_cad_thread(lambda: capture_overlay(document(), gui, overlay_id, owner, destination,
                                                      width=params.get('width', 1200), height=params.get('height', 900),
                                                      orientation=params.get('orientation'), fit_view=params.get('fit_view', True),
                                                      camera=params.get('camera')))
        with destination.open('rb') as stream:
            content_hash = file_digest(stream, 'sha256').hexdigest()
        size = destination.stat().st_size
        frame.update(frame_id=frame_id, sha256=content_hash, byte_length=size, mime_type='image/png',
                     chunk_bytes=_CHUNK_BYTES, chunk_count=(size+_CHUNK_BYTES-1)//_CHUNK_BYTES)
        (frames / (frame_id+'.json')).write_text(json.dumps(frame, allow_nan=False), encoding='utf-8')
        if size <= _MAX_INLINE_IMAGE:
            frame['data_base64'] = b64encode(destination.read_bytes()).decode('ascii')
        return frame
    directory = _run_directory(params)
    if command == 'read_fem_frame_chunk':
        frame_id = params.get('frame_id')
        if not isinstance(frame_id, str) or not _RUN_ID.fullmatch(frame_id):
            raise ContractError('Invalid FEM frame identifier.')
        frames = directory / 'frames'
        try:
            frame = json.loads((frames / (frame_id+'.json')).read_text(encoding='utf-8'))
        except FileNotFoundError as error:
            raise ContractError('FEM frame is unavailable in this run.') from error
        index = params.get('chunk_index')
        if (type(index) is not int or not 0 <= index < frame['chunk_count']
                or params.get('sha256') != frame['sha256']):
            raise ContractError('Invalid FEM frame chunk or identity.')
        with (frames / (frame_id+'.png')).open('rb') as stream:
            stream.seek(index * _CHUNK_BYTES)
            data = stream.read(_CHUNK_BYTES)
        return {'sha256': frame['sha256'], 'chunk_index': index, 'offset': index*_CHUNK_BYTES,
                'size_bytes': len(data), 'data_base64': b64encode(data).decode('ascii')}
    if command == 'get_fem_analysis_status':
        return _status(directory)
    if command == 'cancel_fem_analysis':
        with _LOCK:
            event = _ACTIVE.get(directory)
            if event is not None:
                event.set()
        return {'run_id': directory.name, 'cancellation_requested': event is not None}
    path, result = _result(directory)
    if command == 'get_fem_analysis_report':
        return _report(directory, path, result, params)
    if command in ('show_fem_result_overlay', 'create_fem_result_slice'):
        if gui is None or get_document is None:
            raise ContractError('FEM overlay requires the FreeCAD GUI.')
        field_id = identifier(params.get('field_id'), 'Field ID')
        scale = params.get('deformation_scale', 0.)
        selected = [field_id]
        if scale and field_id != 'displacement':
            selected.append('displacement')
        amplitude=params.get('mode_amplitude_mm')
        if amplitude is not None and field_id!='mode_shape': selected.append('mode_shape')
        _, manifest, values = read_result(path, field_ids=selected, expected_sha256=result['sha256'],
                                          max_bytes=result['max_decoded_bytes'])
        fields = {field['id']: field for field in manifest['fields']}
        fields,values,axis_receipt=select_display_axes(fields,values,selected,params.get('axis_selection'))
        domain = fields[field_id]['domain']
        if domain.get('kind') != 'mesh':
            raise ContractError('FEM overlay requires a mesh-associated field.')
        _, mesh_directory = _directories(params)
        mesh_hash = domain['sha256']
        mesh = read_native(mesh_directory / (mesh_hash+'.zip'), expected_sha256=mesh_hash)
        points, scalars, metadata = prepare_overlay(mesh, manifest, fields, values, field_id,
            component=params.get('component'), display_unit=params.get('display_unit'),
            complex_projection=params.get('complex_projection'), value_range=params.get('value_range'),
            deformation_scale=scale,mode_amplitude_mm=amplitude)
        if axis_receipt: metadata['axis_selection']=axis_receipt
        if command == 'create_fem_result_slice':
            if params.get('show_vectors') or params.get('vector_only'):
                raise ContractError('Slice visualization currently supports scalar contours.')
            mesh, points, scalars, metadata = prepare_slice(mesh, points, scalars, metadata,
                params.get('plane'), max_triangles=params.get('max_triangles', 200000))
            if params.get('value_range') is None:
                metadata['value_range'] = metadata['actual_display_range'][:]
        arrows = None
        if params.get('show_vectors') or params.get('vector_only'):
            arrows, metadata['vectors'] = prepare_vectors(mesh, fields[field_id], values[field_id], points,
                max_vectors=params.get('max_vectors', 200), arrow_length_mm=params.get('arrow_length_mm', 1.),
                vector_reference=params.get('vector_reference'))
        return on_cad_thread(lambda: create_overlay(get_document(params.get('document_name')), mesh, points,
            scalars, metadata, params['mesh_owner'], directory.name, result['sha256'],
            hide_source=params.get('hide_source', False), wireframe=params.get('wireframe', False),
            arrows=arrows, vector_only=params.get('vector_only', False)))
    if command == 'get_fem_result_manifest':
        _, manifest, _ = read_result(path, expected_sha256=result['sha256'], max_bytes=result['max_decoded_bytes'])
        return manifest
    if command == 'read_fem_field_auxiliary':
        field_id=identifier(params.get('field_id'),'Field ID')
        key=identifier(params.get('member'),'Auxiliary member')
        first,count=params.get('first'),params.get('count')
        if type(first) is not int or type(count) is not int or first<0 or not 1<=count<=16384:
            raise ContractError('Auxiliary window is outside its response budget.')
        values=read_result_auxiliary(path,field_id,key,first=first,count=count,
            expected_sha256=result['sha256'],max_bytes=result['max_decoded_bytes'])
        return {'field_id':field_id,'member':key,'first':first,'count':count,'values':values.tolist()}
    if command in ('get_fem_result_summary', 'read_fem_field_samples'):
        field_id = identifier(params.get('field_id'), 'Field ID')
        if command == 'read_fem_field_samples':
            start, count = params.get('first_sample'), params.get('sample_count')
            _, manifest, values = read_result(path, field_ids=[field_id], field_windows={field_id: (start, count)},
                expected_sha256=result['sha256'], max_bytes=result['max_decoded_bytes'])
            return {'field': field_descriptor(manifest, field_id), 'first_sample': start, 'sample_count': count,
                    'values': values[field_id].tolist()}
        field, values = _field_result(path, result, field_id)
        if command == 'get_fem_result_summary':
            mesh = None
            region = params.get('region')
            if region is not None:
                _, mesh_directory = _directories(params)
                if field['domain'].get('kind') != 'mesh':
                    raise ContractError('Region selection requires a mesh-associated field.')
                mesh_hash = field['domain']['sha256']
                mesh = read_native(mesh_directory / (mesh_hash + '.zip'), expected_sha256=mesh_hash)
            return summarize(field, values, component=params.get('component'), mesh=mesh, region=region,
                             complex_projection=params.get('complex_projection'),axis_selection=params.get('axis_selection'))
    if command == 'read_fem_result_chunk':
        index = params.get('chunk_index')
        if type(index) is not int or not 0 <= index < result['chunk_count']:
            raise ContractError('Result chunk index is outside its range.')
        if params.get('sha256') != result['sha256']:
            raise ContractError('Result identity does not match this run.')
        with path.open('rb') as stream:
            stream.seek(index * _CHUNK_BYTES)
            data = stream.read(_CHUNK_BYTES)
        return {'sha256': result['sha256'], 'chunk_index': index, 'offset': index * _CHUNK_BYTES,
                'size_bytes': len(data), 'data_base64': b64encode(data).decode('ascii')}
    raise ContractError('Unsupported FEM solver command.')
