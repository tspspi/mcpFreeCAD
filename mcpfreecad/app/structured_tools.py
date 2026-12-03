"""Register tools that return structured data through the MCP SDK."""
import json
from functools import wraps

from mcp.types import CallToolResult, TextContent


def structured_tool(server, **options):
    def decorate(function):
        @wraps(function)
        def invoke(*args, **kwargs):
            result = function(*args, **kwargs)
            if isinstance(result, dict):
                return CallToolResult(
                    content=[TextContent(type="text", text=json.dumps(result))],
                    structured_content=result,
                )
            return result
        return server.tool(**options)(invoke)
    return decorate
