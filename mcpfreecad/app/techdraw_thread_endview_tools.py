"""Typed tools for bounded conventional visible-thread end representations."""
from typing import Optional
from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
from .techdraw_thread_tools import ThreadNumber


def register_techdraw_thread_endview_tools(server, checked_call):
    @structured_tool(server, description='Add native continuous thin 270-degree root arcs to a valid source-linked thread callout. Explicit approved crest/root diameters and provenance are required. Thin width defaults to half the current source-view visible line width. The projected full circle must already represent the crest. Plain visible orthographic ends only; rejects concentric contours, hidden geometry, per-edge formatting, and insufficient paper spacing. Internal major/root diameter equals explicit nominal; external minor/root diameter is user-supplied. Does not infer thread tables. Recheck and inspect the saved/exported sheet.')
    def create_techdraw_thread_endview(page_name: str, annotation_name: str,
            crest_diameter_mm: ThreadNumber, root_diameter_mm: ThreadNumber,
            specification_source: str, thin_width_mm: Optional[ThreadNumber] = None,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'create_techdraw_thread_endview',page_name=page_name,
            annotation_name=annotation_name,crest_diameter_mm=crest_diameter_mm,
            root_diameter_mm=root_diameter_mm,specification_source=specification_source,
            thin_width_mm=thin_width_mm,document_name=document_name)

    @structured_tool(server, description='Verify managed native thread end-view root arcs, source-linked semantic specification, explicit diameters, paper spacing, line widths and unique geometry after FCStd restoration. Review mandatory page findings and rendered image as well.')
    def get_techdraw_thread_endview(page_name: str, annotation_name: str,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'get_techdraw_thread_endview',page_name=page_name,
            annotation_name=annotation_name,document_name=document_name)
