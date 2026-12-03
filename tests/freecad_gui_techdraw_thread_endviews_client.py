"""Serialized MCP client for the isolated native thread-end fixture."""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys
import traceback
import xml.etree.ElementTree as ET

from mcp import Client

ROOT=Path(os.environ['MCPFREECAD_THREAD_ENDVIEW_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_THREAD_ENDVIEW_FIXTURE_REPO']).resolve()))
from mcpfreecad.app.server import _build_fastmcp_server
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad.techdraw_thread_endviews import COMMANDS

ready=json.loads((ROOT/'bridge-ready.json').read_text())
config=Config();config.stdio.library_root=str(ROOT/'library')
config.bridge.host='127.0.0.1';config.bridge.port=ready['port'];config.bridge.token=ready['token'];config.bridge.timeout_seconds=30.
server,state=_build_fastmcp_server(config)


async def run():
    document=ready['document']
    async with Client(server) as client:
        assert COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
        async def call(command,**params):
            result=await client.call_tool(command,params)
            assert not result.is_error
            return result.structured_content
        async def drawing(command,**params):
            return await call(command,page_name='Sheet',document_name=document,**params)
        result=await drawing('create_techdraw_thread_endview',annotation_name='TappedHoles',
            crest_diameter_mm=6.8,root_diameter_mm=8.,
            specification_source='Explicit approved conventional end-view fixture requirement')
        assert result['valid'] and result['endview']['native_persistent_line_number_checked']
        for reopened in (False,True):
            if reopened:
                path=ROOT/'serialized-thread-endviews.FCStd'
                await call('save_document',document_name=document,path=str(path))
                await call('close_document',name=document)
                document=(await call('open_document',path=str(path)))['document']
            for annotation in ('TappedHoles','ShaftThread'):
                result=await drawing('get_techdraw_thread_endview',annotation_name=annotation)
                assert result['valid'] and result['endview']['thin_width_mm']==.25
                assert result['endview']['native_persistent_line_number_checked']
                note=await drawing('get_techdraw_thread_callout',annotation_name=annotation)
                assert note['valid'] and note['endview'] and note['callout']['conventional_thread_endview_created']
            report=await drawing('check_techdraw_conformance',check_rendered_text=False)
            assert {row['annotation'] for row in report['thread_endviews']}=={'TappedHoles','ShaftThread'}
            assert not any(row['check']=='thread_endview_stale_or_invalid' for row in report['findings'])
        exported=await drawing('export_techdraw_drawing',format='svg')
        data=base64.b64decode(exported['data_base64']);(ROOT/'serialized-thread-endviews.svg').write_bytes(data)
        groups=[node for node in ET.fromstring(data).iter() if node.tag.endswith('g') and
            node.attrib.get('stroke')=='#000000' and node.attrib.get('stroke-width')=='2.5' and
            any(child.tag.endswith('path') for child in node)]
        assert len(groups)==3 and all('stroke-dasharray' not in group.attrib for group in groups)
    return dict(qualified=True,typed_creation=True,thread_getter_endview_validity=True,
        page_report_thread_endviews=True,persistent_style_readback=True,
        saved_reopened=True,three_continuous_exported_root_arcs=True)


try:
    result=asyncio.run(run())
except BaseException:
    (ROOT/'client-error.txt').write_text(traceback.format_exc())
    (ROOT/'client-done.json').write_text(json.dumps(dict(qualified=False)))
    raise
else:
    (ROOT/'client-done.json').write_text(json.dumps(result,indent=2))
    print('Qualified native thread end views through serialized MCP and HTTP.')
