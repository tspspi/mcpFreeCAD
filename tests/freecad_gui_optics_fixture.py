"""Private native OpticsWorkbench proof; run in an isolated FreeCAD GUI.

Set MCPFREECAD_OPTICS_FIXTURE_DIR and MCPFREECAD_OPTICS_FIXTURE_REPO. The
optional HTTP/MCP client handshake is enabled by MCPFREECAD_OPTICS_HTTP=1.
"""
import json
import math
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

ROOT=Path(os.environ["MCPFREECAD_OPTICS_FIXTURE_DIR"]).resolve()
sys.path.insert(0,str(Path(os.environ["MCPFREECAD_OPTICS_FIXTURE_REPO"]).resolve()))
from mcpfreecad.freecad import optics, bridge_server


def run():
    docs=[]
    try:
        def scene(name):
            doc=App.newDocument(name);docs.append(doc.Name)
            def call(command,**params):
                result=optics.execute(command,params,App,Gui,doc)
                with (ROOT/"native-calls.jsonl").open("a") as out:
                    out.write(json.dumps(dict(command=command,result=result))+"\n")
                return result
            return doc,call
        def slab(doc,name,x,width=1.):
            obj=doc.addObject("Part::Box",name)
            obj.Length=width;obj.Width=20.;obj.Height=20.
            obj.Placement.Base=App.Vector(x,-10.,-10.);doc.recompute()
            return obj
        results={}
        doc,call=scene("OpticsAbsorption")
        base=slab(doc,"DetectorPlane",20.)
        before=(base.Shape.Volume,base.Shape.hashCode())
        detector=call("create_optics_element",kind="absorber",name="Detector",base_names=[base.Name])["object"]["name"]
        ray=call("create_optics_ray",name="AbsorptionRay")["object"]["name"]
        assert not doc.getObject(ray).Power
        call("trace_optics_rays",ray_names=[ray])
        hits=call("get_optics_hits",element_name=detector)
        assert hits["results_current"] and hits["total_hits"]==1
        assert math.dist(hits["hits"][0]["point_mm"],[20.,0.,0.])<1.e-6
        assert before==(base.Shape.Volume,base.Shape.hashCode())
        results["absorption"]=hits

        doc,call=scene("OpticsReflection")
        mirror_base=slab(doc,"MirrorPlane",20.)
        detector_base=slab(doc,"DetectorPlane",-10.)
        mirror=call("create_optics_element",kind="mirror",name="MirrorSurface",base_names=[mirror_base.Name])["object"]["name"]
        detector=call("create_optics_element",kind="absorber",name="ReflectionDetector",base_names=[detector_base.Name])["object"]["name"]
        ray=call("create_optics_ray",name="ReflectionRay")["object"]["name"]
        call("trace_optics_rays",ray_names=[ray])
        mirror_hits=call("get_optics_hits",element_name=mirror)
        hits=call("get_optics_hits",element_name=detector)
        assert mirror_hits["total_hits"]==hits["total_hits"]==1
        assert math.dist(hits["hits"][0]["point_mm"],[-9.,0.,0.])<1.e-6
        results["reflection"]=hits

        doc,call=scene("OpticsRefraction")
        lens_base=slab(doc,"GlassSlab",10.,5.)
        detector_base=slab(doc,"DetectorPlane",30.)
        lens=call("create_optics_element",kind="lens",name="Glass",base_names=[lens_base.Name],refraction_index=1.5)["object"]["name"]
        assert math.isclose(doc.getObject(lens).RefractionIndex,1.5)
        detector=call("create_optics_element",kind="absorber",name="RefractionDetector",base_names=[detector_base.Name])["object"]["name"]
        ray=call("create_optics_ray",name="RefractionRay",direction=[1.,.1,0.])["object"]["name"]
        call("trace_optics_rays",ray_names=[ray])
        hits=call("get_optics_hits",element_name=detector)
        expected_y=1.+5.*math.tan(math.asin(math.sin(math.atan(.1))/1.5))+15.*.1
        assert hits["total_hits"]==1 and hits["results_current"]
        assert math.dist(hits["hits"][0]["point_mm"],[30.,expected_y,0.])<1.e-5,(hits,expected_y)
        results["refraction"]=hits
        detector_base.Placement.Base.x=31.;doc.recompute()
        assert not call("get_optics_hits",element_name=detector)["results_current"]
        call("trace_optics_rays",ray_names=[ray])
        assert call("get_optics_hits",element_name=detector)["results_current"]
        path=ROOT/"refraction.FCStd";doc.saveAs(str(path));old_name=doc.Name
        App.closeDocument(old_name);docs.remove(old_name)
        doc=App.openDocument(str(path));docs.append(doc.Name)
        call=lambda command,**params:optics.execute(command,params,App,Gui,doc)
        call("trace_optics_rays",ray_names=[ray])
        assert call("get_optics_hits",element_name=detector)["results_current"]
        worker=doc.getObject(ray).Proxy;original=worker.traceRay
        def fail(*args,**kwargs):raise ValueError("injected native trace failure")
        worker.traceRay=fail
        try:
            try:call("trace_optics_rays",ray_names=[ray])
            except RuntimeError as exc:assert "injected native trace failure" in str(exc)
            else:raise AssertionError("Workbench swallowed exception was accepted")
            assert not call("get_optics_hits",element_name=detector)["results_current"]
        finally:
            del worker.traceRay
        call("trace_optics_rays",ray_names=[ray])
        results.update(saved_reopen=True,geometry_change_retires_hits=True,swallowed_exception_refused=True)
        (ROOT/"native-summary.json").write_text(json.dumps(dict(qualified=True,results=results),indent=2))
        if os.environ.get("MCPFREECAD_OPTICS_HTTP")!="1":
            for name in docs:App.closeDocument(name)
            os._exit(0)
        doc,_=scene("OpticsHTTP")
        base=slab(doc,"DetectorPlane",20.)
        token=secrets.token_urlsafe(24)
        # Prime embedded GUI modules before HTTP workers start; a new private
        # listener avoids unrelated addon state and uses the production server.
        bridge_server._require_freecad_modules()
        server=bridge_server._BridgeHTTPServer(("127.0.0.1",0),bridge_server._BridgeHandler)
        server.bridge_token=token
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        bridge_server._bridge_state.update(server=server,thread=worker,
            dispatcher=bridge_server._BridgeDispatcher(),host="127.0.0.1",
            port=server.server_address[1],token=token)
        worker.start()
        status=dict(port=server.server_address[1])
        (ROOT/"bridge-ready.json").write_text(json.dumps(dict(port=status["port"],token=token,
            document=doc.Name,base_name=base.Name)))
        deadline=time.monotonic()+120.
        def finish():
            receipt=ROOT/"client-done.json"
            if not receipt.exists() and time.monotonic()<deadline:
                QtCore.QTimer.singleShot(100,finish);return
            status=1
            try:
                assert receipt.exists() and json.loads(receipt.read_text())["qualified"]
                status=0
            except BaseException:
                (ROOT/"native-error.txt").write_text(traceback.format_exc())
            finally:
                bridge_server.stop_bridge_server()
                for name in docs:App.closeDocument(name)
                os._exit(status)
        QtCore.QTimer.singleShot(100,finish)
    except BaseException:
        (ROOT/"native-error.txt").write_text(traceback.format_exc())
        os._exit(1)


QtCore.QTimer.singleShot(0,run)
