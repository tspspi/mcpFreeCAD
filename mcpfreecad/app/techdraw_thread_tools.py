"""Typed MCP thread specifications; explicit nominal intent and inspected sources."""
from typing import Optional,Literal

from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
from pydantic_core import core_schema


class ThreadNumber(float):
    """Keep boolean coercion out of explicit thread intent at MCP validation."""
    @classmethod
    def __get_pydantic_core_schema__(cls,source_type,handler):
        def explicit_number(value):
            if type(value) not in (int,float):
                raise ValueError('Thread values require explicit numeric input')
            return value
        return core_schema.no_info_before_validator_function(explicit_number,core_schema.float_schema())


def register_techdraw_thread_tools(server,checked_call):
    @structured_tool(server, description='Create a semantic ISO metric thread annotation bound to 1..64 inspected circular features. Nominal designation M<diameter>, pitch, case-correct class, handedness, extent, entry face and requirement provenance are mandatory explicit design intent; a tap-drill bore never implies a thread. Creates a native annotation with source/depth links, not a measured diameter override. Blind/internal or specified-length/external threads require explicit thread_depth_mm and a same-part measured available-depth/length dimension. Position is absolute sheet mm. Add a source-linked leader and inspect the rendered label. Thread tables, conventional linework and full standards compliance remain separate review obligations.')
    def create_techdraw_thread_callout(page_name: str,view_name: str,references: list[dict[str,str]],
            designation: str,pitch_mm: ThreadNumber,tolerance_class: str,
            thread_kind: Literal['internal','external'],handedness: Literal['right','left'],
            circle_role: Literal['tap_drill','nominal_envelope'],
            extent: Literal['through','blind','specified_length'],entry_face: str,specification_source: str,
            thread_depth_mm: Optional[ThreadNumber] = None,depth_dimension_name: Optional[str] = None,
            name: str = 'ThreadCallout',x_mm: float = 20.,y_mm: float = 30.,font_size_mm: float = 3.5,
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'create_techdraw_thread_callout',page_name=page_name,view_name=view_name,
            references=references,designation=designation,pitch_mm=pitch_mm,tolerance_class=tolerance_class,
            thread_kind=thread_kind,handedness=handedness,circle_role=circle_role,extent=extent,
            entry_face=entry_face,specification_source=specification_source,thread_depth_mm=thread_depth_mm,
            depth_dimension_name=depth_dimension_name,name=name,x_mm=x_mm,y_mm=y_mm,
            font_size_mm=font_size_mm,document_name=document_name)

    @structured_tool(server, description='Recheck a semantic thread annotation against its selected circle population, native source link, available-depth measurement and displayed specification. Nominal thread dimensions remain explicit engineering intent; inspect findings and perform image review. Source geometry, measured depth or label edits can retire the callout.')
    def get_techdraw_thread_callout(page_name: str,annotation_name: str,
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'get_techdraw_thread_callout',page_name=page_name,
            annotation_name=annotation_name,document_name=document_name)
