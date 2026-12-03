"""Serialized MCP client for the isolated native CAD material fixture."""
import asyncio
import json
import os
from pathlib import Path
import sys
import traceback

from mcp import Client

ROOT=Path(os.environ['MCPFREECAD_MATERIAL_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_MATERIAL_FIXTURE_REPO']).resolve()))
from mcpfreecad.app.server import _build_fastmcp_server
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad.cad_materials import COMMANDS

ready=json.loads((ROOT/'bridge-ready.json').read_text())
config=Config();config.stdio.library_root=str(ROOT/'library')
config.bridge.host='127.0.0.1';config.bridge.port=ready['port'];config.bridge.token=ready['token'];config.bridge.timeout_seconds=20.
server,state=_build_fastmcp_server(config)


async def run():
    async with Client(server) as client:
        assert COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
        async def call(command,**params):
            result=await client.call_tool(command,dict(document_name=ready['document'],**params))
            assert not result.is_error
            return result.structured_content
        material=(await call('create_cad_material',name='Polymer example',properties={'Density':'1.2 g/cm^3'},specification_source='Explicit fixture data'))['material']
        assert abs(material['numeric_properties']['Density']['value']-1.2e-6)<1.e-14
        result=await call('assign_cad_material',material_name=material['name'],source_name=ready['source'],solid_names=['Solid2'],replace_existing=True)
        assert result['assignment']['valid']
        result=await call('get_cad_material_assignments',source_name=ready['source'])
        assert result['valid'] and not result['unassigned_solids']
        by_solid={solid['name']:row['material']['material_name'] for row in result['assignments'] for solid in row['solids']}
        assert by_solid=={'Solid1':'Steel example','Solid2':'Polymer example'}
        assert (await call('list_cad_materials'))['materials']
        await call('save_document',path=str(ROOT/'mcp-materials.FCStd'))
    return dict(qualified=True,source_linked_assignment=True,independent_materials=True,quantity_units_read_back=True)


try:
    result=asyncio.run(run())
except BaseException:
    (ROOT/'client-error.txt').write_text(traceback.format_exc())
    (ROOT/'client-done.json').write_text(json.dumps(dict(qualified=False)))
    raise
else:
    (ROOT/'client-done.json').write_text(json.dumps(result,indent=2))
    print('Qualified native per-solid CAD materials through serialized MCP and HTTP.')
