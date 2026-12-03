"""Run isolated native drawing acceptance in an explicitly supplied GUI display.

Required environment: MCPFREECAD_WORKFLOW_FIXTURE_REPO points to the checkout;
MCPFREECAD_WORKFLOW_FIXTURE_DIR names a new output directory;
MCPFREECAD_WORKFLOW_FIXTURE_DISPLAY names a dedicated running X display.
The caller owns that display. This runner closes only its own FreeCAD worker.
Use the existing system Python/FreeCAD and dependencies; nothing is installed.

The fixture first saves/reopens two existing source solids, then drives typed
MCP drawing tools for dimension roles, source-linked GPS, diameter-continuation
attachments, sections/details, threads and hole coordinates. It checks declared
presentation intent against native units and formatted readback before/after
reopening, compares exported arrow/line/frame geometry, and verifies source/pose
witnesses with negative controls. An unsaved explicit-template probe exercises
factories without an adapter profile. Review the two PNGs and conformance JSON
receipts after the worker finishes. Decimal-marker conflicts, unsupported thread
representations and missing engineering approvals remain explicit limits.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile


def main():
    repo=Path(os.environ['MCPFREECAD_WORKFLOW_FIXTURE_REPO']).resolve()
    root=Path(os.environ['MCPFREECAD_WORKFLOW_FIXTURE_DIR']).resolve()
    display=os.environ['MCPFREECAD_WORKFLOW_FIXTURE_DISPLAY']
    if not display:raise ValueError('Choose a dedicated running GUI display')
    root.mkdir(exist_ok=False)
    fixture=repo/'tests/freecad_gui_techdraw_workflow_fixture.py'
    client_script=repo/'tests/techdraw_workflow_mcp_client.py'
    paths=list((repo/'mcpfreecad/freecad').glob('techdraw*.py'))+[
        repo/'mcpfreecad/freecad/brep_identity.py',repo/'mcpfreecad/freecad/bridge_server.py',
        repo/'mcpfreecad/freecad/bridge_socket_io.py',repo/'mcpfreecad/bridge/client.py',
        repo/'mcpfreecad/app/server.py',repo/'mcpfreecad/app/structured_tools.py',
        repo/'mcpfreecad/app/optics_tools.py',repo/'mcpfreecad/app/material_tools.py',
        repo/'mcpfreecad/freecad/optics.py',repo/'mcpfreecad/freecad/cad_materials.py',
        fixture,client_script,Path(__file__).resolve()
    ]+list((repo/'mcpfreecad/app').glob('techdraw*.py'))
    pins={str(path.relative_to(repo)):hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    (root/'source-pins.json').write_text(json.dumps(pins,indent=2))
    with zipfile.ZipFile(root/'qualified-source.zip','w',zipfile.ZIP_DEFLATED) as archive:
        for path in paths:archive.write(path,str(path.relative_to(repo)))
    for name in ('config','data','cache'):(root/name).mkdir()
    macro=root/'fixture.FCMacro'
    macro.write_text('import runpy\nrunpy.run_path('+repr(str(fixture))+',run_name="isolated_drawing_workflow")\n')
    env=dict(os.environ,QT_QPA_PLATFORM='xcb',DISPLAY=display,
        XDG_CONFIG_HOME=str(root/'config'),XDG_DATA_HOME=str(root/'data'),XDG_CACHE_HOME=str(root/'cache'))
    with (root/'gui.log').open('w') as gui,(root/'client.log').open('w') as log:
        worker=subprocess.Popen([os.environ.get('MCPFREECAD_WORKFLOW_FREECAD','FreeCAD'),
            '-u',str(root/'user.cfg'),'-s',str(root/'system.cfg'),str(macro)],env=env,stdout=gui,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+80.
            while not (root/'bridge-ready.json').exists():
                if worker.poll() is not None:raise RuntimeError('Native startup failed: '+str(worker.returncode))
                if time.monotonic()>deadline:raise TimeoutError('Native readiness deadline')
                time.sleep(.2)
            client=subprocess.run([sys.executable,str(client_script),str(root)],env=env,
                stdout=log,stderr=subprocess.STDOUT,timeout=350.)
            status=worker.wait(timeout=20.)
            if client.returncode!=0 or status!=0:
                raise RuntimeError('Drawing workflow failed; inspect output diagnostics: '+str((client.returncode,status)))
            if any(hashlib.sha256((repo/path).read_bytes()).hexdigest()!=digest for path,digest in pins.items()):
                raise RuntimeError('Source changed during qualification')
            (root/'source-pins-verified.json').write_text(json.dumps(dict(verified=True,count=len(pins))))
            print((root/'native-summary.json').read_text())
        finally:
            if worker.poll() is None:
                worker.terminate()
                try:worker.wait(timeout=5.)
                except subprocess.TimeoutExpired:worker.kill();worker.wait()


if __name__=='__main__':main()
