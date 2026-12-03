"""Isolated native fixture for serialized MCP drawing specifications.

Run with MCPFREECAD_SPEC_FIXTURE_DIR and MCPFREECAD_SPEC_FIXTURE_REPO set.
Only the fixture's own document and private HTTP bridge are changed.
"""
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_SPEC_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_SPEC_FIXTURE_REPO']).resolve()))
from mcpfreecad.freecad import bridge_server,techdraw


def run():
    try:
        import Part
        from mcpfreecad.freecad import techdraw_specifications as specifications,brep_identity
        original_signature=specifications.face_signature
        def capture_face(face):
            signature=original_signature(face)
            path=ROOT/(signature['brep_sha256']+'.brep')
            if not path.exists():path.write_text(brep_identity.canonical_brep(face.cleaned().exportBrepToString()))
            return signature
        specifications.face_signature=capture_face
        doc=App.newDocument('SpecificationFixture')
        source=doc.addObject('Part::Feature','Plate')
        source.Shape=Part.makeBox(80.,50.,12.,App.Vector(-40.,-25.,0.))
        for x in (-20.,20.):
            source.Shape=source.Shape.cut(Part.makeCylinder(3.4,12.,App.Vector(x,0.,0.)))
        doc.recompute();volume=source.Shape.Volume
        faces={}
        for index,face in enumerate(source.Shape.Faces):
            if type(face.Surface).__name__=='Plane':
                axis=list(face.normalAt(0.,0.))
                if axis[2]<-.99:faces['bottom']='Face'+str(index+1)
                elif axis[2]>.99:faces['top']='Face'+str(index+1)
                elif axis[0]>.99:faces['side']='Face'+str(index+1)
        assert set(faces)=={'bottom','top','side'}
        bridge_server._require_freecad_modules()
        bridge_server._bridge_state['dispatcher']=bridge_server._BridgeDispatcher()
        http=bridge_server._BridgeHTTPServer(('127.0.0.1',0),bridge_server._BridgeHandler)
        http.bridge_token=secrets.token_urlsafe(24)
        worker=threading.Thread(target=http.serve_forever,daemon=True)
        bridge_server._bridge_state.update(server=http,thread=worker,host='127.0.0.1',
            port=http.server_address[1],token=http.bridge_token)
        worker.start()
        (ROOT/'bridge-ready.json').write_text(json.dumps(dict(port=http.server_address[1],
            token=http.bridge_token,document=doc.Name,faces=faces)))
        state=dict(document=doc,reopened=False);deadline=time.monotonic()+240.
        def finish():
            try:
                current=state['document']
                if (ROOT/'request-reopen.json').exists() and not state['reopened']:
                    techdraw._wait_for_projection(QtCore,time.monotonic()+10.)
                    path=ROOT/'specifications.FCStd';current.saveAs(str(path));App.closeDocument(current.Name)
                    state['document']=App.openDocument(str(path));state['reopened']=True
                    assert abs(state['document'].Plate.Shape.Volume-volume)<1.e-7
                    (ROOT/'reopened.json').write_text(json.dumps(dict(document=state['document'].Name)))
                done=ROOT/'client-done.json'
                if not done.exists() and time.monotonic()<deadline:
                    QtCore.QTimer.singleShot(100,finish);return
                assert done.exists() and json.loads(done.read_text())['qualified']
                assert state['reopened']
                current=state['document'];assert abs(current.Plate.Shape.Volume-volume)<1.e-7
                assert not current.Sheet.ViewObject.ShowFrames
                # Inspect the actual exported coordinate transforms, separately
                # from the semantic generator's requested dimensions.
                import math,xml.etree.ElementTree as ET
                from PySide import QtGui
                from mcpfreecad.freecad import techdraw_svg_overlap as svg_geometry
                exported=ET.fromstring((ROOT/'sheet.svg').read_bytes())
                box=[float(value) for value in exported.get('viewBox').split()]
                sheet_height=float(exported.get('height').removesuffix('mm'))
                units_per_mm=box[3]/sheet_height;caps=[];frames=[]
                stack=[(exported,svg_geometry.IDENTITY)]
                while stack:
                    node,parent=stack.pop()
                    transform=svg_geometry._multiply(parent,svg_geometry._parse_matrix(node.get('transform')))
                    tag=node.tag.rsplit('}',1)[-1]
                    if tag=='text' and ''.join(node.itertext()).strip() in ('0,020','0,030'):
                        font=QtGui.QFont(node.get('font-family'))
                        font.setPixelSize(round(float(node.get('font-size'))))
                        font.setHintingPreference(QtGui.QFont.PreferNoHinting)
                        cap=QtGui.QFontMetricsF(font).capHeight()*math.hypot(transform[2],transform[3])/units_per_mm
                        assert math.isclose(cap,3.5,abs_tol=.002),cap
                        caps.append(cap)
                    if tag=='rect' and node.get('width') in ('23.625','30.625') and node.get('height')=='7':
                        width=float(node.get('width'))*math.hypot(transform[0],transform[1])/units_per_mm
                        height=7*math.hypot(transform[2],transform[3])/units_per_mm
                        assert math.isclose(width,float(node.get('width')),abs_tol=.002)
                        assert math.isclose(height,7.,abs_tol=.002)
                        frames.append([width,height])
                    stack.extend((child,transform) for child in node)
                assert len(caps)==len(frames)==2,(caps,frames)
                current.saveAs(str(ROOT/'specifications.FCStd'))
                (ROOT/'summary.json').write_text(json.dumps(dict(qualified=True,
                    native_gui_serialized_mcp_http=True,save_reopen=True,source_volume_preserved=True,
                    source_linked_datums_tolerance_frames_leaders_and_threads=True,
                    exported_lettering_cap_heights_mm=caps,exported_frame_extents_mm=frames),indent=2))
                status=0
            except BaseException:
                (ROOT/'error.txt').write_text(traceback.format_exc());status=1
            http.shutdown();http.server_close();worker.join(2)
            App.closeDocument(state['document'].Name);os._exit(status)
        QtCore.QTimer.singleShot(100,finish)
    except BaseException:
        (ROOT/'error.txt').write_text(traceback.format_exc());os._exit(1)

QtCore.QTimer.singleShot(0,run)
