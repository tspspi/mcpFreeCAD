"""Typed measured hole coordinate tables and source-bound identification."""
from typing import Optional,Literal

from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
from pydantic import BaseModel,ConfigDict
from pydantic_core import core_schema


class HoleTableNumber(float):
    @classmethod
    def __get_pydantic_core_schema__(cls,source_type,handler):
        def explicit(value):
            if type(value) not in (int,float):raise ValueError('Coordinates require explicit numbers')
            return value
        return core_schema.no_info_before_validator_function(explicit,core_schema.float_schema())


class HoleTableReference(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name: str
    reference_token: str


class HoleTableHole(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reference: HoleTableReference
    identifier: str
    label_offset_mm: list[HoleTableNumber]


def register_techdraw_hole_table_tools(server,checked_call):
    @structured_tool(server, description='Create a native measured hole coordinate table from 1..64 explicitly inspected full circles in one orthographic view; mixed diameters are allowed. Each hole needs a unique identifier and two printed-mm label offsets; native leaders identify the chosen circles. Explicit origin_reference selects an actual inspected vertex or full-circle center. coordinate_axes must explicitly declare view_x_right_y_up. Coordinates and diameters use unscaled model-view millimetres. origin_description and specification_source document the chosen coordinate scheme. Table placement uses absolute sheet mm. Origin O and positive axes appear on the view. Tolerances, hole termination, GD&T datum certification and all-hole completeness require separate review. Recheck and inspect an exported page through MCP before delivery.')
    def create_techdraw_hole_table(page_name: str,view_name: str,holes: list[HoleTableHole],
            origin_reference: HoleTableReference,coordinate_axes: Literal['view_x_right_y_up'],
            origin_description: str,specification_source: str,name: str = 'HoleCoordinates',
            x_mm: HoleTableNumber = 200.,y_mm: HoleTableNumber = 150.,precision: int = 2,
            font_size_mm: HoleTableNumber = 3.5,document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'create_techdraw_hole_table',page_name=page_name,view_name=view_name,
            holes=[hole.model_dump() for hole in holes],origin_reference=origin_reference.model_dump(),
            coordinate_axes=coordinate_axes,origin_description=origin_description,
            specification_source=specification_source,name=name,x_mm=x_mm,y_mm=y_mm,
            precision=precision,font_size_mm=font_size_mm,document_name=document_name)

    @structured_tool(server, description='Validate a measured hole coordinate table against current selected circles, origin, view transform, actual spreadsheet cells, visible identifiers, native leaders and links. Source or layout edits retire this snapshot. Inspect findings and use render_techdraw_page for visual review. Success does not establish a GD&T datum scheme, tolerances or selection completeness.')
    def get_techdraw_hole_table(page_name: str,table_name: str,document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'get_techdraw_hole_table',page_name=page_name,table_name=table_name,document_name=document_name)
