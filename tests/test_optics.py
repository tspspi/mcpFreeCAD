"""Target-side OpticsWorkbench discovery, bounded traces and result semantics."""
import asyncio
import base64
import hashlib
import struct
from types import SimpleNamespace
import zlib

from mcp import Client
import pytest

from mcpfreecad.app import server as app
from mcpfreecad.app.optics_tools import target_available
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad import optics, bridge_server


def target(tmp_path, installed=True):
    root = tmp_path / "Mod/OpticsWorkbench"
    if installed:
        root.mkdir(parents=True)
        (root / "OpticsWorkbench.py").write_text("\n".join("def " + name + "(): pass" for name in optics.REQUIRED_API))
        for name in ("Ray.py", "OpticalObject.py"):
            (root / name).write_text("")
        (root/'OpticalObject.py').write_text('def getMaterials(): pass\ndef refraction_index_from_sellmeier(): pass\n')
    return SimpleNamespace(GuiUp=True,getUserAppDataDir=lambda:str(tmp_path))


def test_missing_target_never_imports_server_local_workbench(tmp_path, monkeypatch):
    monkeypatch.setattr(optics.sys, "path", [])
    status = optics.capabilities(target(tmp_path,False),object())
    assert not status["installed"] and not status["available"] and status["commands"] == []


def test_installed_compatible_target_and_missing_gui(tmp_path, monkeypatch):
    monkeypatch.setattr(optics.importlib.util,"find_spec",lambda name:object())
    App=target(tmp_path)
    status=optics.capabilities(App,object())
    assert status["available"] and set(status["commands"]) == optics.COMMANDS
    assert not optics.capabilities(App,None)["available"]
    App.GuiUp=False
    assert not optics.capabilities(App,object())["available"]


def test_incompatible_installed_api_is_not_advertised(tmp_path):
    App=target(tmp_path)
    (tmp_path/"Mod/OpticsWorkbench/OpticsWorkbench.py").write_text("def makeRay(): pass")
    assert optics.capabilities(App,object())["reason"] == "unsupported_workbench_api"


def test_missing_target_dependency_is_reported(tmp_path,monkeypatch):
    monkeypatch.setattr(optics.importlib.util,"find_spec",lambda name: None if name=="numpy" else object())
    status=optics.capabilities(target(tmp_path),object())
    assert not status["available"] and status["missing_dependencies"]==["numpy"]


def test_target_without_catalog_keeps_constant_optics_commands(tmp_path,monkeypatch):
    monkeypatch.setattr(optics.importlib.util,'find_spec',lambda name:object())
    App=target(tmp_path)
    (tmp_path/'Mod/OpticsWorkbench/OpticalObject.py').write_text('class ConstantLensWorker: pass\n')
    status=optics.capabilities(App,object())
    assert status['available']
    assert status['optical_material_models']==['constant_index']
    assert 'list_optics_materials' not in status['commands']
    assert optics.COMMANDS-{'list_optics_materials'}==set(status['commands'])


@pytest.mark.parametrize("value",[None,[0,0],[0,0,float("nan")],[True,0,0],[0,0,0]])
def test_ray_direction_validation(value):
    with pytest.raises(ValueError):optics._vector(value,"direction",True)


def test_trace_guard_records_workbench_swallowed_exceptions_and_restores_worker():
    class Worker:
        def traceRay(self):raise ValueError("bad geometry")
    proxy=Worker()
    ray=SimpleNamespace(Name="Ray",Proxy=proxy,MCPOpticsTraceSignature="old")
    with pytest.raises(RuntimeError,match="bad geometry"):
        with optics._trace_guard([ray]):
            try:proxy.traceRay()
            except ValueError:pass # This reproduces the installed workbench's catch.
    assert "traceRay" not in proxy.__dict__
    assert ray.MCPOpticsTraceSignature == ""


def test_trace_guard_restores_existing_instance_override():
    original=lambda:42
    proxy=SimpleNamespace(traceRay=original)
    with optics._trace_guard([SimpleNamespace(Name="Ray",Proxy=proxy)]):
        assert proxy.traceRay()==42
    assert proxy.traceRay is original


def test_ray_budget_refuses_large_existing_external_ray():
    ray=SimpleNamespace(BeamNrColumns=1000000,BeamNrRows=1,MaxNrReflections=1)
    with pytest.raises(ValueError):optics._ray_budget(ray)


def fake_ray(name,label=None):
    return SimpleNamespace(Name=name,Label=label or name,Power=True,BeamNrColumns=1,
        BeamNrRows=1,MCPOpticsTraceSignature="current")


def test_hit_paging_and_freshness(monkeypatch):
    ray1=fake_ray("Ray1");ray2=fake_ray("Ray2")
    detector=SimpleNamespace(Name="Detector",OpticalType="absorber",
        HitCoordsFromRay1=[[1,2,3],[4,5,6]],EnergyFromRay1=[100,90],
        HitCoordsFromRay2=[[7,8,9]],EnergyFromRay2=[80])
    doc=SimpleNamespace(Name="Fixture",Objects=[ray1,ray2,detector],getObject=lambda name:detector)
    monkeypatch.setattr(optics,"_signature",lambda doc:"current")
    result=optics._hits(doc,dict(element_name="Detector",offset=1,limit=1))
    assert result["results_current"] and result["total_hits"]==3 and result["next_offset"]==2
    assert result["hits"]==[dict(ray_name="Ray1",point_mm=[4.,5.,6.],energy_percent=90.)]
    ray2.MCPOpticsTraceSignature="old"
    assert not optics._hits(doc,dict(element_name="Detector"))["results_current"]


def test_hit_array_mismatch_is_refused(monkeypatch):
    detector=SimpleNamespace(Name="Detector",OpticalType="absorber",HitCoordsFromRay=[[1,2,3]],EnergyFromRay=[])
    doc=SimpleNamespace(Name="Fixture",Objects=[fake_ray("Ray"),detector],getObject=lambda name:detector)
    monkeypatch.setattr(optics,"_signature",lambda doc:"current")
    with pytest.raises(ValueError,match="different lengths"):
        optics._hits(doc,dict(element_name="Detector"))


def test_hit_labels_must_be_unique(monkeypatch):
    detector=SimpleNamespace(Name="Detector",OpticalType="absorber")
    doc=SimpleNamespace(Name="Fixture",Objects=[fake_ray("Ray1","shared"),fake_ray("Ray2","shared"),detector],getObject=lambda name:detector)
    with pytest.raises(ValueError,match="unique"):
        optics._hits(doc,dict(element_name="Detector"))


def test_lens_requires_explicit_index_and_integer_transparency():
    base=SimpleNamespace(Shape=SimpleNamespace(isNull=lambda:False))
    doc=SimpleNamespace(getObject=lambda name:base)
    with pytest.raises(ValueError,match="refraction index"):
        optics._create_element(SimpleNamespace(),doc,dict(kind="lens",base_names=["Body"]))
    with pytest.raises(ValueError,match="integer percent"):
        optics._create_element(SimpleNamespace(),doc,dict(kind="mirror",base_names=["Body"],transparency_percent=1.5))


def test_lens_index_survives_workbench_material_initialization():
    base=SimpleNamespace(Shape=SimpleNamespace(isNull=lambda:False))
    doc=SimpleNamespace(getObject=lambda name:base)
    module=SimpleNamespace(makeLens=lambda **kwargs:SimpleNamespace(OpticalType='lens',RefractionIndex=1.,
        Material='?',Sellmeier=[],addProperty=lambda *args:None))
    obj=optics._create_element(module,doc,dict(kind="lens",base_names=["Body"],refraction_index=1.5))
    assert obj.RefractionIndex==1.5


def test_all_optics_calls_use_gui_dispatch():
    for command in optics.COMMANDS:
        assert bridge_server._command_requires_gui_dispatch(command,{},object())


def test_remote_availability_uses_target_capabilities_only():
    calls=[]
    def call(command):
        calls.append(command)
        return dict(available=True,implementation="classic-OpticsWorkbench",commands=sorted(optics.COMMANDS))
    assert target_available(SimpleNamespace(optics_capabilities=lambda:call("get_optics_capabilities")))
    assert calls==["get_optics_capabilities"]
    assert not target_available(SimpleNamespace(optics_capabilities=lambda:{}))


@pytest.mark.parametrize("status",[None,[],{"optional_workbenches":[]},
    {"optional_workbenches":{"optics":{"available":True,"commands":[{}]}}}])
def test_malformed_target_status_is_not_advertised(status):
    assert not target_available(SimpleNamespace(optics_capabilities=lambda:status))


def test_inline_render_permission_and_serialized_image(tmp_path,monkeypatch):
    config=Config();config.stdio.library_root=str(tmp_path/"library")
    instance,state=app._build_fastmcp_server(config)
    width,height=128,256
    def chunk(kind,data):
        return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data))
    png=(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',width,height,8,2,0,0,0))+
        chunk(b'IDAT',zlib.compress((b'\0'+b'\xff\xff\xff'*width)*height))+chunk(b'IEND',b''))
    def status():
        return {"optional_workbenches":{"optics":dict(available=True,
            implementation="classic-OpticsWorkbench",commands=sorted(optics.COMMANDS))}}
    calls=[]
    def call(command,**params):
        calls.append(command)
        return dict(document='Fixture',mime_type='image/png',width=width,height=height,
            sha256=hashlib.sha256(png).hexdigest(),byte_length=len(png),
            data_base64=base64.b64encode(png).decode())
    monkeypatch.setattr(app,"FreeCADBridgeClient",lambda *args:SimpleNamespace(call=call,optics_capabilities=lambda:status()["optional_workbenches"]["optics"]))
    async def run():
        async with Client(instance) as client:
            original_key = state.stdio_key
            state.stdio_key = original_key.model_copy(update={"allow_snapshots": False})
            denied = await client.call_tool('render_optics_scene',dict(width=width,height=height))
            assert denied.is_error
            assert not calls
            state.stdio_key = original_key
            result=await client.call_tool('render_optics_scene',dict(width=width,height=height))
            assert not result.is_error
            images=[item for item in result.content if item.type=='image']
            assert len(images)==1 and base64.b64decode(images[0].data)==png
            assert 'data_base64' not in result.structured_content
            assert 'path' not in result.structured_content
    asyncio.run(run())


def test_mcp_hides_and_refuses_optics_for_missing_or_disconnected_target(tmp_path,monkeypatch):
    config=Config();config.stdio.library_root=str(tmp_path/"library")
    instance,_=app._build_fastmcp_server(config)
    calls=[]
    def call(command,**params):
        calls.append(command)
        if command=="bridge_status":return {"optional_workbenches":{}}
        pytest.fail("Hidden optics operation reached bridge")
    monkeypatch.setattr(app,"FreeCADBridgeClient",lambda *args:SimpleNamespace(call=call,optics_capabilities=lambda:call("bridge_status")["optional_workbenches"].get("optics",{})))
    async def run():
        async with Client(instance) as client:
            assert not optics.COMMANDS & {tool.name for tool in (await client.list_tools()).tools}
            assert (await client.call_tool("list_optics_objects",{})).is_error
    asyncio.run(run())
    assert calls and set(calls)=={"bridge_status"}


def test_mcp_advertises_optics_then_rechecks_target_on_call(tmp_path,monkeypatch):
    config=Config();config.stdio.library_root=str(tmp_path/"library")
    instance,_=app._build_fastmcp_server(config)
    available=[True];calls=[]
    def call(command,**params):
        calls.append((command,params))
        if command=="bridge_status":
            return {"optional_workbenches":{"optics":dict(available=available[0],
                implementation="classic-OpticsWorkbench",commands=sorted(optics.COMMANDS))}}
        return dict(document="Fixture",objects=[])
    monkeypatch.setattr(app,"FreeCADBridgeClient",lambda *args:SimpleNamespace(call=call,optics_capabilities=lambda:call("bridge_status")["optional_workbenches"].get("optics",{})))
    async def run():
        async with Client(instance) as client:
            assert optics.COMMANDS <= {tool.name for tool in (await client.list_tools()).tools}
            result=await client.call_tool("list_optics_objects",dict(document_name="Fixture"))
            assert result.structured_content["document"]=="Fixture"
            available[0]=False
            assert not optics.COMMANDS & {tool.name for tool in (await client.list_tools()).tools}
            assert (await client.call_tool("list_optics_objects",{})).is_error
    asyncio.run(run())
    assert len([c for c,p in calls if c=="list_optics_objects"])==1
