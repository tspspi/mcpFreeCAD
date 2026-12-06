"""Entry point for the isolated headless CAD study process."""

import fcntl
import json
import os
from pathlib import Path
import sys


def main():
    import FreeCAD as App
    import Part

    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from mcpfreecad.fem.cad_study import run_cad_study
    from mcpfreecad.fem.studies import _atomic_json

    directory=Path(os.environ['MCPFREECAD_FEM_STUDY_DIRECTORY'])
    # Inherit the bridge's locked open file description. The lock is
    # continuously held from launch admission through worker completion,
    # even if the bridge exits while FreeCAD is starting.
    fd=int(os.environ['MCPFREECAD_FEM_STUDY_LOCK_FD'])
    with os.fdopen(fd,'a+b') as lock:
        if os.fstat(lock.fileno()).st_ino != (directory/'worker.lock').stat().st_ino:
            raise RuntimeError('Study worker lock identity differs.')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        request=json.loads((directory/'request.json').read_bytes())
        state=json.loads((directory/'state.json').read_bytes())
        launch_id=state['launch_id']
        cancelled=lambda:(directory/'cancel').exists()
        try:
            result=run_cad_study(request['specification'],directory,request['params'],App,Part,
                                 request['solver_executable'],cancelled=cancelled)
            status='cancelled' if result['reason']=='cancelled' else 'completed'
            receipt={'status':status,'reason':result['reason'],'launch_id':launch_id}
        except Exception as error:
            receipt={'status':'failed','reason':str(error),'launch_id':launch_id}
        _atomic_json(directory/'worker-result.json',receipt)
    return 0 if receipt['status']!='failed' else 1


if __name__ in ('__main__','study_worker'):
    try:
        code=main()
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    os._exit(code)
