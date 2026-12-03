"""Typed MCP access to source-linked datum and geometrical specification symbols."""
from typing import Optional

from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
from pydantic_core import core_schema


class SpecificationNumber(float):
    """Preserve explicit numeric engineering intent at the MCP boundary."""
    @classmethod
    def __get_pydantic_core_schema__(cls,source_type,handler):
        def explicit(value):
            if type(value) not in (int,float):
                raise ValueError('Specification values require explicit numeric input')
            return value
        return core_schema.no_info_before_validator_function(explicit,core_schema.float_schema())


def register_techdraw_specification_tools(server,checked_call):
    @structured_tool(server, description='Create a source-linked DIN/ISO datum identifier for a complete planar or cylindrical source face. Pass a current inspected projected edge reference and explicit engineering provenance. For a plane, anchor_mm lies on that projected edge. A cylinder additionally requires its measured diameter dimension and an explicit sheet attachment_point_mm on its dimension extension/reference line. The native SVG includes identifier box, datum triangle and connection; source face and projected geometry are checked for changes. Visual review must establish the correct 3D feature/attachment. Datums, fits and approvals are never inferred from geometry.')
    def create_techdraw_datum(page_name:str,view_name:str,source_name:str,face_name:str,
            reference:dict[str,str],datum_identifier:str,specification_source:str,
            name:str='DatumIdentifier',anchor_mm:Optional[list[float]]=None,
            size_dimension_name:Optional[str]=None,attachment_point_mm:Optional[list[float]]=None,
            x_mm:float=100.,y_mm:float=100.,font_size_mm:float=3.5,
            document_name:Optional[str]=None,ctx:Context=None):
        return checked_call(ctx,'create_techdraw_datum',page_name=page_name,view_name=view_name,
            source_name=source_name,face_name=face_name,reference=reference,datum_identifier=datum_identifier,
            specification_source=specification_source,name=name,anchor_mm=anchor_mm,
            size_dimension_name=size_dimension_name,attachment_point_mm=attachment_point_mm,
            x_mm=x_mm,y_mm=y_mm,font_size_mm=font_size_mm,document_name=document_name)

    @structured_tool(server, description='Create a source-linked DIN/ISO geometrical-tolerance frame with explicit characteristic, positive zone width in mm, source face, inspected projected edge and engineering provenance. Supported scope is surface or axis; axis specifications require their measured diameter dimension. Datums are 0..3 ordered existing semantic datum symbol names. Supported combinations are checked, including form without datums, planar/axis orientation, position with datum(s) and measured TED support, coaxiality, surface profile and radial runout. Zone shapes: parallel_planes,cylindrical,concentric_circles,coaxial_cylinders,equidistant_surfaces. Unsupported modifiers, datum targets/common datums, composite or ASME specifications require separate tooling. Attach a source-linked leader to the returned frame-side midpoint and inspect/export the drawing; the frame does not certify inspection results or complete standard conformance.')
    def create_techdraw_geometric_tolerance(page_name:str,view_name:str,source_name:str,face_name:str,
            reference:dict[str,str],characteristic:str,tolerance_mm:SpecificationNumber,zone_shape:str,
            specification_source:str,feature_scope:str='surface',datum_names:Optional[list[str]]=None,
            size_dimension_name:Optional[str]=None,nominal_dimension_names:Optional[list[str]]=None,
            name:str='GeometricTolerance',precision:int=3,x_mm:float=100.,y_mm:float=100.,
            font_size_mm:float=3.5,document_name:Optional[str]=None,ctx:Context=None):
        return checked_call(ctx,'create_techdraw_geometric_tolerance',page_name=page_name,
            view_name=view_name,source_name=source_name,face_name=face_name,reference=reference,
            characteristic=characteristic,tolerance_mm=tolerance_mm,zone_shape=zone_shape,
            specification_source=specification_source,feature_scope=feature_scope,
            datum_names=[] if datum_names is None else datum_names,size_dimension_name=size_dimension_name,
            nominal_dimension_names=[] if nominal_dimension_names is None else nominal_dimension_names,
            name=name,precision=precision,x_mm=x_mm,y_mm=y_mm,font_size_mm=font_size_mm,
            document_name=document_name)

    @structured_tool(server, description='Inspect a typed datum or geometrical-tolerance symbol and recheck source face, projected geometry, linked datum/diameter/TED objects, native SVG content and placement. Broken or changed specifications return explicit errors; printed attachment and engineering completeness still require visual/design review.')
    def get_techdraw_specification(page_name:str,symbol_name:str,document_name:Optional[str]=None,ctx:Context=None):
        return checked_call(ctx,'get_techdraw_specification',page_name=page_name,
            symbol_name=symbol_name,document_name=document_name)
