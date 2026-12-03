"""Typed source-linked native drawing leader operations."""
from typing import Optional
from mcp.server.mcpserver import Context

from .structured_tools import structured_tool


def register_techdraw_leader_tools(server,checked_call):
    @structured_tool(server, description='Create a native TechDraw leader from an inspected projected edge or vertex. anchor_mm uses unscaled projected-view coordinates and must lie on the selection; vertex anchors can be omitted. waypoints_mm supplies 1..15 subsequent absolute sheet-mm points from the bottom-left. Optionally associate an existing page annotation/symbol by target_name. The name is a preferred label; use the returned actual leader.name. Source/route/target snapshots are checked after changes; regenerate stale leaders. Review arrow attachment and annotation connection in the MCP image.')
    def create_techdraw_leader(page_name: str, view_name: str, reference: dict[str,str],
            waypoints_mm: list[list[float]], name: str='DrawingLeader',
            anchor_mm: Optional[list[float]]=None, target_name: Optional[str]=None,
            start_symbol: str='Filled Arrow', document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'create_techdraw_leader',page_name=page_name,view_name=view_name,
            reference=reference,waypoints_mm=waypoints_mm,name=name,anchor_mm=anchor_mm,
            target_name=target_name,start_symbol=start_symbol,document_name=document_name)

    @structured_tool(server, description='Inspect a source-linked drawing leader after projection preparation. Reports stale source geometry, view transforms, native route edits or a moved/deleted associated annotation. A valid snapshot still needs visual arrow/connection review.')
    def get_techdraw_leader(page_name: str,leader_name: str,document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'get_techdraw_leader',page_name=page_name,leader_name=leader_name,document_name=document_name)
