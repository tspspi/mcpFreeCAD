"""Serialized MCP client for freecad_gui_optics_fixture.py.

Use the same MCPFREECAD_OPTICS_FIXTURE_DIR and MCPFREECAD_OPTICS_FIXTURE_REPO.
Set MCPFREECAD_OPTICS_RENDER=1 only on a GUI display with OpenGL rendering.
"""
from pathlib import Path
import asyncio,json,sys,traceback,os
root=Path(os.environ['MCPFREECAD_OPTICS_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_OPTICS_FIXTURE_REPO']).resolve()))
from mcp import Client
from mcpfreecad.app.server import _build_fastmcp_server
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad.optics import COMMANDS
ready=json.loads((root/'bridge-ready.json').read_text())
config=Config();config.stdio.library_root=str(root/'library')
config.bridge.host='127.0.0.1';config.bridge.port=ready['port'];config.bridge.token=ready['token'];config.bridge.timeout_seconds=20.
server,state=_build_fastmcp_server(config)
async def run():
 async with Client(server) as client:
  tools={tool.name for tool in (await client.list_tools()).tools}
  assert COMMANDS<=tools
  base=dict(document_name=ready['document'])
  async def call(command,**params):
   result=await client.call_tool(command,dict(base,**params))
   assert not result.is_error
   return result.structured_content
  detector=(await call('create_optics_element',kind='absorber',base_names=[ready['base_name']],name='MCPDetector'))['object']['name']
  ray=(await call('create_optics_ray',name='MCPBeam',beam_columns=2,beam_rows=1,beam_spacing_mm=2.))['object']['name']
  objects=await call('list_optics_objects')
  assert len(objects['objects'])==2
  await call('trace_optics_rays',ray_names=[ray])
  first=await call('get_optics_hits',element_name=detector,limit=1)
  assert first['total_hits']==2 and first['returned']==1 and first['has_more'] and first['results_current']
  last=await call('get_optics_hits',element_name=detector,offset=first['next_offset'],limit=1)
  assert last['returned']==1 and not last['has_more'] and last['results_current']
  assert all(abs(item['point_mm'][0]-20.)<1e-6 for item in first['hits']+last['hits'])
  if os.environ.get('MCPFREECAD_OPTICS_RENDER')=='1':
   rendered=await client.call_tool('render_optics_scene',dict(base,width=1200,height=900,orientation='top'))
   import base64,hashlib
   image,=[item for item in rendered.content if item.type=='image']
   png=base64.b64decode(image.data)
   assert rendered.structured_content['sha256']==hashlib.sha256(png).hexdigest()
   (root/'optics-scene.png').write_bytes(png)
  return dict(qualified=True,inline_image=os.environ.get("MCPFREECAD_OPTICS_RENDER")=="1",target_capability_advertisement=True,typed_native_creation=True,
   gui_thread_trace=True,hit_paging=True,hits=first['hits']+last['hits'])
try:
 result=asyncio.run(run())
except BaseException:
 (root/'client-error.txt').write_text(traceback.format_exc())
 (root/'client-done.json').write_text(json.dumps(dict(qualified=False)))
 raise
else:
 (root/'client-done.json').write_text(json.dumps(result,indent=2))
 print('Qualified actual FreeCAD OpticsWorkbench creation, tracing and hit paging through serialized MCP and HTTP.')
