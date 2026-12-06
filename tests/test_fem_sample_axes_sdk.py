"""Exercise time/mode selections through the public MCP SDK transport."""

import asyncio
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.fem_tools import register_fem_tools


@pytest.mark.parametrize('name, arguments', [
    ('get_fem_result_summary', {'run_id': 'transient', 'field_id': 'temperature',
                                'axis_selection': {'time': 2}}),
    ('show_fem_result_overlay', {'run_id': 'modes', 'field_id': 'displacement',
                                'axis_selection': {'mode': 1}, 'mode_amplitude_mm': .5}),
    ('create_fem_result_slice', {'run_id': 'transient', 'field_id': 'temperature',
                                'plane': {'origin_mm': [0, 0, 1], 'normal': [0, 0, 1]},
                                'axis_selection': {'time': 2}}),
])
def test_sample_selection_through_public_sdk(name, arguments):
    calls = []

    def checked_call(ctx, command, **params):
        calls.append((command, params))
        return {'received': True}

    server = MCPServer('FEM sample selection')
    register_fem_tools(server, checked_call, lambda ctx: SimpleNamespace(id='test-owner'))

    async def exercise():
        async with Client(server) as client:
            schema = next(tool.input_schema for tool in (await client.list_tools()).tools
                          if tool.name == name)
            assert 'axis_selection' in schema['properties']
            response = await client.call_tool(name, arguments)
            assert not response.is_error
            command, params = calls[-1]
            assert command == name
            assert params['axis_selection'] == arguments['axis_selection']
            if 'mode_amplitude_mm' in arguments:
                assert params['mode_amplitude_mm'] == .5
            if 'plane' in arguments:
                assert params['plane'] == arguments['plane']

    asyncio.run(exercise())
