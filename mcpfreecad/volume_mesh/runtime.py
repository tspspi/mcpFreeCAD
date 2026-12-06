"""Bridge-side snapshot, isolated mesh generation, and artifact delivery."""

from base64 import b64encode
from hashlib import file_digest, sha256
import json
from math import isfinite
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from time import monotonic

from .solver_capabilities import external_solvers
from .sweep import MeshError, validate_edge_sizes
from .freecad_regions import snapshot_regions


CHUNK_BYTES = 192 * 1024
MAX_BREP_BYTES = 16 * 1024 * 1024
MAX_ARTIFACT_BYTES = 128 * 1024 * 1024
WORKER_SECONDS = 120
MIN_WORKER_AS_BYTES = 640 * 1024 * 1024
MAX_WORKER_AS_BYTES = 1024 * 1024 * 1024
_A_WORKER = BoundedSemaphore(1)
_DIGEST = re.compile(r'[a-f0-9]{64}')
_EXTENSIONS = {'native': 'zip', 'calculix': 'inp'}


def _freecadcmd(app=None):
    names = ('FreeCADCmd', 'freecadcmd')
    if app is not None:
        home = app.getHomePath()
        if home:
            for directory in (Path(home) / 'bin', Path(home)):
                for name in names:
                    executable = shutil.which(name, path=str(directory))
                    if executable is not None:
                        return executable
    return shutil.which(names[0]) or shutil.which(names[1])


def capabilities(app):
    return {'mesh_generation_available': os.name == 'posix' and _freecadcmd(app) is not None,
            'element_types': ['tet4', 'tet10'], 'export_formats': list(_EXTENSIONS),
            'external_solvers': external_solvers(app)}


def _key_directory(params):
    owner = params.get('mesh_owner', '')
    if not isinstance(owner, str) or not _DIGEST.fullmatch(owner):
        raise MeshError("A valid FEM artifact owner is required.")
    return Path(params['library_root']).expanduser() / '.fem-volume-mesh' / owner


def _file_sha256(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def _artifact_info(directory, path):
    size = path.stat().st_size
    if not 0 < size <= MAX_ARTIFACT_BYTES:
        raise MeshError("Mesh artifact file size limit exceeded.")
    digest = _file_sha256(path)
    saved = directory / f'{digest}{path.suffix}'
    try:
        os.link(path, saved)
    except FileExistsError:
        if _file_sha256(saved) != digest:
            raise MeshError("Existing FEM artifact failed its checksum.")
    return {'sha256': digest, 'size_bytes': size, 'chunk_bytes': CHUNK_BYTES,
            'chunk_count': (size + CHUNK_BYTES - 1) // CHUNK_BYTES}


def _read(params, directory):
    kind = params.get('format')
    digest = params.get('sha256', '')
    index = params.get('chunk_index')
    if kind not in _EXTENSIONS or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise MeshError("Invalid FEM artifact identifier.")
    if type(index) is not int or index < 0:
        raise MeshError("Chunk index must be a nonnegative integer.")
    path = directory / f'{digest}.{_EXTENSIONS[kind]}'
    try:
        with path.open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            if not 0 < size <= MAX_ARTIFACT_BYTES or index * CHUNK_BYTES >= size:
                raise MeshError("FEM artifact chunk is out of range.")
            stream.seek(index * CHUNK_BYTES)
            data = stream.read(CHUNK_BYTES)
    except FileNotFoundError as error:
        raise MeshError("FEM artifact is unavailable in this library.") from error
    return {'sha256': digest, 'format': kind, 'chunk_index': index,
            'offset': index * CHUNK_BYTES, 'size_bytes': len(data),
            'data_base64': b64encode(data).decode('ascii')}


def _options(params):
    def positive_int(name, default, maximum):
        value = params.get(name, default)
        if type(value) is not int or not 1 <= value <= maximum:
            raise MeshError(f'{name} must be an integer from 1 to {maximum}.')
        return value

    def length(name, value):
        if type(value) not in (int, float) or not isfinite(value) or value <= 0:
            raise MeshError(f'{name} must be a positive finite length in mm.')
        return value

    sizes = params.get('local_sizes') or {}
    if not isinstance(sizes, dict) or len(sizes) > 1024:
        raise MeshError("Specify local sizes as up to 1024 CAD face identifiers.")
    if any(not isinstance(face, str) or not re.fullmatch(
            r'(?:Solid[1-9][0-9]?/)?Face[1-9][0-9]{0,5}|[A-Za-z][A-Za-z0-9_.-]{0,63}', face)
           for face in sizes):
        raise MeshError("Local sizes must use a CAD face identifier or saved FEM region name.")
    region = params.get('material_region', 'Solid1')
    regions = params.get('material_regions')

    def region_name(value):
        return isinstance(value, str) and 1 <= len(value) <= 128 and value.isprintable()

    if not region_name(region):
        raise MeshError("Material region must be a nonempty printable name.")
    if regions is not None and (not isinstance(regions, dict) or len(regions) > 32
            or any(not isinstance(key, str) or not re.fullmatch(r'Solid[1-9][0-9]?', key)
                   or not region_name(value) for key, value in regions.items())):
        raise MeshError("Material regions must map SolidN identifiers to printable names.")
    parameters = {
        'order': positive_int('order', 1, 2),
        'deflection': length('deflection', params.get('deflection', 0.1)),
        'material_region': region,
        'material_regions': regions,
        'local_sizes': {face: length(face, value) for face, value in sizes.items()},
    }
    for name in ('size', 'layer_size', 'min_size', 'max_size'):
        if params.get(name) is not None:
            parameters[name] = length(name, params[name])
    validate_edge_sizes(parameters.get('min_size'), parameters.get('max_size'))
    formats = params.get('formats')
    if formats is None:
        formats = ['native', 'calculix']
    if (not isinstance(formats, list) or not formats or len(formats) > 2
            or any(not isinstance(kind, str) or kind not in _EXTENSIONS for kind in formats)):
        raise MeshError("FEM artifact formats must be native and/or calculix.")
    return {
        'parameters': parameters, 'formats': formats,
        'limits': {'max_elements': positive_int('max_elements', 200_000, 500_000),
                   'max_nodes': positive_int('max_nodes', 300_000, 500_000),
                   'max_bytes': positive_int('max_memory_mib', 96, 192) * 1024**2},
    }


def _snapshot(path, document, object_name, vector):
    obj = document.getObject(object_name)
    shape = getattr(obj, 'Shape', None)
    if shape is None or shape.isNull():
        raise MeshError("Select an object with a solid shape.")
    if obj.isDerivedFrom('App::Link'):
        raise MeshError("Select the source solid of the link.")
    if getattr(obj, 'State', ()) and 'Invalid' in obj.State:
        raise MeshError("Recompute and correct the selected object before meshing.")
    regions = snapshot_regions(obj, vector)
    shape = shape.copy(False, False)
    if hasattr(obj, 'getGlobalPlacement') and hasattr(obj, 'Placement'):
        shape.Placement = obj.getGlobalPlacement() * obj.Placement.inverse() * shape.Placement
    shape.exportBrep(str(path))
    return {'document': document.Name, 'object': obj.Name, 'analysis_regions': regions}


def _worker(directory, request, app, cancelled=None):
    if os.name != 'posix':
        raise MeshError("Isolated FEM generation requires a POSIX FreeCADCmd installation.")
    executable = _freecadcmd(app)
    if executable is None:
        raise MeshError("FreeCADCmd from the running FreeCAD installation must be on PATH.")
    (directory / 'request.json').write_text(json.dumps(request), encoding='utf-8')
    env = os.environ | {'MCPFREECAD_VOLUME_MESH_JOB': str(directory), 'OMP_NUM_THREADS': '1',
                       'OPENBLAS_NUM_THREADS': '1'}
    script = Path(__file__).with_name('worker.py').resolve()
    args = [executable, '-u', str(directory / 'user.cfg'), '-s',
            str(directory / 'system.cfg'), str(script)]
    with subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          cwd=directory, start_new_session=True) as process:
        try:
            deadline = monotonic()+request['timeout_seconds']
            while True:
                if cancelled is not None and cancelled():
                    raise MeshError('Mesh worker cancelled.')
                remaining = deadline-monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(args, request['timeout_seconds'])
                try:
                    code = process.wait(timeout=min(.1,remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except BaseException as error:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            if isinstance(error, subprocess.TimeoutExpired):
                raise MeshError("Mesh worker timed out. Use coarser sizing or simpler geometry.") from error
            raise
    result = directory / 'result.json'
    if code != 0 or not result.is_file() or result.stat().st_size > 1024 * 1024:
        raise MeshError(f"Mesh worker stopped without a result (exit {code}). Check worker limits and installation.")
    payload = json.loads(result.read_text(encoding='utf-8'))
    if 'error' in payload:
        raise MeshError(payload['error'])
    return payload


def retain_geometry(path, directory, identity, budget):
    """Retain the exact evaluated BREP bytes, without reconstructing geometry."""
    directory=Path(directory)
    size=path.stat().st_size
    if not 0<size<=MAX_BREP_BYTES or _file_sha256(path)!=identity:
        raise MeshError('Evaluated CAD geometry identity differs.')
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    destination=directory/(identity+'.brep')
    if destination.exists():
        if _file_sha256(destination)!=identity:
            raise MeshError('Retained CAD geometry identity differs.')
        reused=True
    else:
        if size>budget:
            raise MeshError('CAD geometry exceeds remaining study artifact budget.')
        try:
            os.link(path,destination)
            reused=False
        except FileExistsError:
            if _file_sha256(destination)!=identity:
                raise MeshError('Retained CAD geometry identity differs.')
            reused=True
    return {'sha256':identity,'size_bytes':size,'reused':reused}


def execute(command, params, document_lookup, part, run_on_gui, *, app=None, reuse_cache=None, cancelled=None, timeout_seconds=WORKER_SECONDS,
            max_artifact_bytes=MAX_ARTIFACT_BYTES,geometry_directory=None):
    directory = _key_directory(params)
    if command == 'read_fem_mesh_chunk':
        return _read(params, directory)
    request = _options(params)
    object_name = params.get('object_name')
    if not isinstance(object_name, str) or not object_name:
        raise MeshError("An object name is required.")
    if not _A_WORKER.acquire(blocking=False):
        raise MeshError("Another FEM mesh worker is active. Retry after it completes.")
    retained=None
    successful=False
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='mesh-', dir=directory) as work:
            work = Path(work).resolve()
            brep = work / 'solid.brep'

            def capture():
                document = document_lookup(params.get('document_name'))
                return _snapshot(brep, document, object_name, app.Vector if app is not None else None)

            source = run_on_gui(capture)
            if not brep.is_file() or not 0 < brep.stat().st_size <= MAX_BREP_BYTES:
                raise MeshError("CAD snapshot exceeds the FEM mesh input budget.")
            source['brep_sha256'] = _file_sha256(brep)
            source['parameters'] = request['parameters']
            if geometry_directory is not None:
                retained=retain_geometry(brep,geometry_directory,source['brep_sha256'],max_artifact_bytes)
                if not retained['reused']:
                    max_artifact_bytes-=retained['size_bytes']
            # Include the exact geometry, resolved region names, worker
            # parameters and limits in the cache identity.
            cache_key = sha256(json.dumps({'source':source, 'options':request,
                'occt_version':str(part.OCC_VERSION)}, sort_keys=True, allow_nan=False).encode()).hexdigest()
            if reuse_cache is not None and cache_key in reuse_cache:
                cached = reuse_cache[cache_key]
                for kind, receipt in cached['artifacts'].items():
                    file = directory / (receipt['sha256']+'.'+_EXTENSIONS[kind])
                    if not file.is_file() or _file_sha256(file) != receipt['sha256']:
                        raise MeshError('Cached FEM mesh artifact failed identity verification.')
                successful=True
                return {**cached,'cache_key':cache_key,'reused':True,
                        **({'geometry_artifact':retained} if retained else {})}
            request.update(source=source, occt_version=str(part.OCC_VERSION),
                           timeout_seconds=min(WORKER_SECONDS,timeout_seconds),
                           address_space_bytes=min(MAX_WORKER_AS_BYTES, MIN_WORKER_AS_BYTES
                                                   + request['limits']['max_bytes'] * 2),
                           file_limit_bytes=min(MAX_ARTIFACT_BYTES,max_artifact_bytes))
            result = _worker(work, request, app, cancelled)
            if sum((work / f'mesh.{_EXTENSIONS[kind]}').stat().st_size
                   for kind in request['formats']) > max_artifact_bytes:
                raise MeshError('Mesh artifacts exceed remaining study budget.')
            result['artifacts'] = {kind: _artifact_info(directory, work / f'mesh.{_EXTENSIONS[kind]}')
                                   for kind in request['formats']}
            successful=True
            if reuse_cache is not None:
                reuse_cache[cache_key] = result
                return {**result,'cache_key':cache_key,'reused':False,
                        **({'geometry_artifact':retained} if retained else {})}
            return {**result,**({'geometry_artifact':retained} if retained else {})}
    finally:
        if retained is not None and not retained['reused'] and not successful:
            (Path(geometry_directory)/(retained['sha256']+'.brep')).unlink(missing_ok=True)
        _A_WORKER.release()
