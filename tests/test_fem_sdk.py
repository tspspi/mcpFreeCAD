"""Verify native MCP image and error responses for FEM tools."""

import asyncio
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from struct import unpack
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.fem_tools import register_fem_tools


@pytest.mark.parametrize('tool, arguments', [
    ('capture_fem_result_overlay', {'overlay_id': 'example'}),
    ('get_fem_study_frame', {'study_id': 'example', 'sequence_id': 'frames', 'index': 0}),
])
def test_fem_inline_png_through_mcp(tool, arguments):
    data = (Path(__file__).resolve().parents[1]/'docs/_media/fem-optimization-poster.png').read_bytes()
    width, height = unpack('>II', data[16:24])
    receipt = {'data_base64': b64encode(data).decode('ascii'), 'sha256': sha256(data).hexdigest(),
               'width': width, 'height': height, 'byte_length': len(data), 'frame_id': 'frame'}
    calls = []

    def checked_call(ctx, command, **params):
        calls.append((command, params))
        return dict(receipt)

    server = MCPServer('FEM')
    register_fem_tools(server, checked_call, lambda ctx: SimpleNamespace(id='example-key'))

    async def exercise():
        async with Client(server) as client:
            response = await client.call_tool(tool, arguments)
            assert not response.is_error
            image, = response.content
            assert image.type == 'image' and image.mime_type == 'image/png'
            assert image.data == receipt['data_base64']
            assert response.structured_content == {k: v for k, v in receipt.items() if k != 'data_base64'}
            assert calls[-1][1]['require_snapshots'] is True
            assert calls[-1][1]['mesh_owner'] == sha256(b'example-key').hexdigest()
            receipt['sha256'] = '0'*64
            rejected = await client.call_tool(tool, arguments)
            assert rejected.is_error
            assert 'identity or dimensions' in rejected.content[0].text

    asyncio.run(exercise())
