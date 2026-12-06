"""Asynchronous, owner-scoped CAD study execution through the FreeCAD bridge."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from . import bridge
from .cad_study import validate_cad_study, _hash
from .quantities import ContractError
from .studies import _atomic_json, _identity
from ..volume_mesh.runtime import _freecadcmd


COMMANDS = frozenset({'get_fem_study_capabilities','start_fem_study','get_fem_study_status',
                      'get_fem_study_specification','get_fem_study_candidate','cancel_fem_study',
                      'resume_fem_study','reproduce_fem_study_candidate'})
_MAX_SNAPSHOT_BYTES = 128*1024*1024


def _base(params):
    analysis,_=bridge._directories(params)
    return (analysis.parent.parent/'.fem-study'/analysis.name).resolve()


def _directory(params):
    study_id=params.get('study_id')
    if not isinstance(study_id,str) or not bridge._RUN_ID.fullmatch(study_id):
        raise ContractError('Invalid FEM study identifier.')
    directory=_base(params)/study_id
    if not (directory/'request.json').is_file():
        raise ContractError('FEM study is unavailable in this library.')
    return directory


def _read(path):
    return json.loads(path.read_bytes())


def _worker_active(directory):
    if os.name!='posix':
        return False
    import fcntl

    with (directory/'worker.lock').open('a+b') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True


def _candidate(directory,index):
    if type(index) is not int or not 0 <= index < 10000:
        raise ContractError('Candidate index must be in 0..9999.')
    try:
        row=_read(directory/'candidates'/f'{index:06d}.json')
        digest=row.pop('record_sha256',None)
        if row.get('index')!=index or _identity(row)!=digest:
            raise ContractError('Study candidate receipt identity differs.')
        return {**row,'record_sha256':digest}
    except FileNotFoundError as error:
        raise ContractError('FEM study candidate is unavailable.') from error


def _state(directory):
    state=_read(directory/'state.json')
    launch_id=state['launch_id']
    worker_result=directory/'worker-result.json'
    with bridge._LOCK:
        active=directory in bridge._ACTIVE
    if state['status']=='running' and not active and not _worker_active(directory):
        # Reconcile a worker that completed after the bridge process stopped.
        result=_read(worker_result) if worker_result.exists() else {}
        if result.get('launch_id')==launch_id:
            state={**state,**result}
        else:
            state={**state,'status':'untracked','reason':'Study worker is no longer running.'}
    count=sum(1 for path in (directory/'candidates').glob('*.json'))
    response={**state,'study_id':directory.name,'candidate_count':count}
    result_path=directory/'status.json'
    if state['status']!='running' and result_path.exists():
        response['study_result']=_read(result_path)
    return response


def _watch(directory, executable, timeout_seconds, cancel, launch_id, lock, app, gui, on_cad_thread, render_frames):
    state={'status':'running','launch_id':launch_id}
    process=None
    try:
        env=os.environ|{'MCPFREECAD_FEM_STUDY_DIRECTORY':str(directory),
                        'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1',
                        'MCPFREECAD_FEM_STUDY_LOCK_FD':str(lock.fileno())}
        script=Path(__file__).with_name('study_worker.py').resolve()
        args=[executable,'-u',str(directory/'user.cfg'),'-s',str(directory/'system.cfg'),str(script)]
        with (directory/f'worker-{launch_id}.log').open('wb') as log:
            process=subprocess.Popen(args,env=env,cwd=directory,stdin=subprocess.DEVNULL,
                                     stdout=log,stderr=subprocess.STDOUT,start_new_session=True,
                                     pass_fds=(lock.fileno(),))
            deadline=monotonic()+timeout_seconds+15
            stop_deadline=None
            while process.poll() is None:
                if cancel.is_set() or (directory/'cancel').exists() or monotonic()>=deadline:
                    (directory/'cancel').touch()
                    if stop_deadline is None:
                        stop_deadline=monotonic()+15
                    if monotonic()>=stop_deadline:
                        os.killpg(process.pid,signal.SIGKILL)
                        process.wait()
                        break
                try:
                    process.wait(timeout=.1)
                except subprocess.TimeoutExpired:
                    continue
        result_path=directory/'worker-result.json'
        result=_read(result_path) if result_path.exists() else {}
        if result.get('launch_id')==launch_id:
            state={**state,**result}
        else:
            state.update(status='cancelled' if (directory/'cancel').exists() else 'failed',
                         reason='Study worker stopped without a terminal receipt.',exit_code=process.returncode)
        if render_frames and state['status']=='completed' and not cancel.is_set():
            try:
                from . import study_frames
                request=_read(directory/'request.json')
                sequence=study_frames._start(directory,{**request['params'],'visualization':request['visualization']},
                    app,gui,on_cad_thread,parent_active=True)
                state['frame_sequence_id']=sequence['sequence_id']
            except Exception as error:
                state['frame_export_error']=str(error)
    except Exception as error:
        state.update(status='failed',reason=str(error))
    finally:
        if process is not None and process.poll() is None:
            (directory/'cancel').touch()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid,signal.SIGKILL)
                process.wait()
        try:
            _atomic_json(directory/'state.json',state)
        finally:
            lock.close()
            with bridge._LOCK:
                bridge._ACTIVE.pop(directory,None)


def _launch(directory, app, gui=None, on_cad_thread=None, render_frames=False):
    executable=_freecadcmd(app)
    if os.name!='posix' or executable is None:
        raise ContractError('Headless study execution requires POSIX FreeCADCmd.')
    request=_read(directory/'request.json')
    if _hash(directory/'model.FCStd')!=request['specification']['snapshot_sha256']:
        raise ContractError('Study snapshot identity differs.')
    cancel=Event()
    launch_id=uuid4().hex
    with bridge._LOCK:
        if bridge._ACTIVE:
            raise ContractError('A FEM solver or study run is already active.')
        import fcntl
        lock=(directory/'worker.lock').open('a+b')
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:
            lock.close()
            raise ContractError('Study worker is already active.') from error
        state={'status':'running','launch_id':launch_id}
        try:
            (directory/'cancel').unlink(missing_ok=True)
            _atomic_json(directory/'state.json',state)
            bridge._ACTIVE[directory]=cancel
            Thread(target=_watch,args=(directory,executable,request['specification']['limits']['timeout_seconds'],
                                       cancel,launch_id,lock,app,gui,on_cad_thread,render_frames),daemon=True).start()
        except Exception:
            lock.close()
            bridge._ACTIVE.pop(directory,None)
            _atomic_json(directory/'state.json',{**state,'status':'failed','reason':'Could not start study worker.'})
            raise
    return {**state,'study_id':directory.name}


def _create(params,spec,app,on_cad_thread,get_document,source=None,gui=None):
    spec=validate_cad_study(spec)
    visualization=params.get('visualization')
    if visualization is not None:
        from .study_frames import validate_visualization
        if gui is None or not getattr(app,'GuiUp',False):
            raise ContractError('Automatic frame export requires a FreeCAD GUI.')
        visualization=validate_visualization(visualization)
    directory=(_base(params)/uuid4().hex).resolve()
    directory.mkdir(mode=0o700,parents=True)
    try:
        snapshot=directory/'model.FCStd'
        if source is None:
            def save():
                document=get_document(params.get('document_name'))
                if document.getObject(spec['model']['object']) is None:
                    raise ContractError('Study model object is unavailable.')
                # A saved independent copy leaves the original document
                # filename and its in-memory parameters untouched.
                document.saveCopy(str(snapshot))
            on_cad_thread(save)
        else:
            shutil.copyfile(source,snapshot)
        if not snapshot.is_file() or not 0 < snapshot.stat().st_size <= _MAX_SNAPSHOT_BYTES:
            raise ContractError('Study document snapshot exceeds its byte budget.')
        snapshot_size=snapshot.stat().st_size
        if snapshot_size >= spec['limits']['artifact_bytes']:
            raise ContractError('Study document snapshot exceeds the retained artifact budget.')
        spec['snapshot_sha256']=_hash(snapshot)
        # Reserve immutable model bytes from the candidate-artifact budget.
        spec['limits']['artifact_bytes']-=snapshot_size
        request={'specification':spec,'snapshot_bytes':snapshot_size,
                 'params':{'library_root':str(Path(params['library_root']).expanduser().resolve()),
                           'mesh_owner':params['mesh_owner']},
                 'solver_executable':on_cad_thread(lambda:bridge._solver_executables(app))}
        if visualization is not None:
            request['visualization']=visualization
        _atomic_json(directory/'request.json',request)
        return _launch(directory,app,gui,on_cad_thread,visualization is not None)
    except Exception:
        shutil.rmtree(directory)
        raise


def execute(command,params,app,on_cad_thread,get_document,gui=None):
    if command=='get_fem_study_capabilities':
        return {'execution_available':os.name=='posix' and _freecadcmd(app) is not None,
                'generators':['explicit','grid','coordinate_search'],
                'targets':['cad_property','analysis_constant'],
                'metrics':['geometry','field_summary'],'resume':True,'cad_only':True,
                'adaptive_refinement':{'method':'material_local_component_recovery',
                                       'association':'integration_point','available':True}}
    if command=='start_fem_study':
        return _create(params,params.get('study'),app,on_cad_thread,get_document,gui=gui)
    directory=_directory(params)
    if command=='get_fem_study_status':
        return _state(directory)
    if command=='get_fem_study_specification':
        request=_read(directory/'request.json')
        return {'study':request['specification'],'snapshot_bytes':request['snapshot_bytes'],
                'visualization':request.get('visualization')}
    if command=='get_fem_study_candidate':
        return _candidate(directory,params.get('index'))
    if command=='cancel_fem_study':
        with bridge._LOCK:
            event=bridge._ACTIVE.get(directory)
            active=event is not None or _worker_active(directory)
            if active:
                (directory/'cancel').touch()
                if event is not None:
                    event.set()
        return {'study_id':directory.name,'cancellation_requested':active}
    if command=='resume_fem_study':
        state=_state(directory)
        if state['status']=='running':
            raise ContractError('Study is already running.')
        if state.get('study_result',{}).get('reason') in ('sequence_exhausted','evaluation_limit','artifact_limit','timeout'):
            raise ContractError('Study has reached its defined stopping condition.')
        render_frames=params.get('render_frames',False)
        if render_frames and ('visualization' not in _read(directory/'request.json') or gui is None):
            raise ContractError('Resume frame export requires a saved visualization and GUI.')
        return _launch(directory,app,gui,on_cad_thread,render_frames)
    if command=='reproduce_fem_study_candidate':
        row=_candidate(directory,params.get('index'))
        request=_read(directory/'request.json')
        spec=deepcopy(request['specification'])
        spec['generation']={'method':'explicit','candidates':[row['parameters']]}
        spec['limits']['max_evaluations']=1
        spec['limits']['artifact_bytes']+=request['snapshot_bytes']
        source=directory/'model.FCStd'
        if _hash(source)!=spec['snapshot_sha256']:
            raise ContractError('Study snapshot identity differs.')
        return _create(params,spec,app,on_cad_thread,get_document,source=source)
    raise ContractError('Unsupported FEM study command.')
