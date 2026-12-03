"""Typed measured-size dimension continuation attachments."""
from typing import Optional
from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
from .techdraw_thread_tools import ThreadNumber as AttachmentNumber


def register_techdraw_dimension_attachment_tools(server,checked_call):
    @structured_tool(server, description='Inspect a controlling measured diameter line using native arrow and arc witnesses. Returns a current pose/style/source token and outward sheet-mm continuation rays. Plain unrotated orthographic complete source circles only; arbitrary or theoretical size values are refused. Keep GPS/datum intent explicit and inspect rendered association.')
    def get_techdraw_dimension_attachment_geometry(page_name: str,dimension_name: str,
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'get_techdraw_dimension_attachment_geometry',page_name=page_name,
            dimension_name=dimension_name,document_name=document_name)

    @structured_tool(server, description='Connect a source-linked derived-axis tolerance frame or cylindrical datum to the continuation of its controlling measured diameter line. Requires a fresh dimension token and attachment_mm on an outward ray 1..100 paper mm beyond a diameter arrow. Creates native continuation linework; tolerance frames also need explicit waypoints_mm ending at a frame side midpoint with an outside horizontal final segment of at least3mm. Cylindrical datum triangle tip must already equal attachment_mm and needs no extra leader. Size values remain measured. Moving dimension/target or changing native routes retires the attachment. Perform whole-page and image review; this checks graphical association rather than physical GPS compliance.')
    def create_techdraw_dimension_attachment(page_name: str,dimension_name: str,
            reference_token: str,target_name: str,attachment_mm: list[AttachmentNumber],
            waypoints_mm: Optional[list[list[AttachmentNumber]]] = None,name: str = 'DimensionAttachment',
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'create_techdraw_dimension_attachment',page_name=page_name,
            dimension_name=dimension_name,reference_token=reference_token,target_name=target_name,
            attachment_mm=attachment_mm,waypoints_mm=waypoints_mm,name=name,document_name=document_name)

    @structured_tool(server, description='Recheck measured diameter, native dimension pose/style, outward continuation, source-linked target, native links and actual leader route. Saved/reopened bindings are snapshots; stale or unsupported geometry must be re-inspected and recreated. Review the rendered sheet and the mandatory page validation separately.')
    def get_techdraw_dimension_attachment(page_name: str,attachment_name: str,
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'get_techdraw_dimension_attachment',page_name=page_name,
            attachment_name=attachment_name,document_name=document_name)
