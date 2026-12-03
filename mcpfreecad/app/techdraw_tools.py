"""MCP TechDraw tools, including direct multimodal page previews."""
import base64
import hashlib
import struct
from typing import Optional, Annotated, Literal

from pydantic import BeforeValidator

from mcp.server.mcpserver import Context

from .structured_tools import structured_tool
import json
from mcp.types import CallToolResult, ImageContent, TextContent

from mcpfreecad.freecad.techdraw import MAX_PNG_BYTES, MAX_SVG_BYTES, MAX_PDF_BYTES, image_size, _line_width

LineWidthNumber = Annotated[float, BeforeValidator(_line_width)]
from mcpfreecad.freecad import techdraw_section_styles as section_styles
HatchScaleNumber=Annotated[float,BeforeValidator(section_styles.hatch_scale)]
HatchRotationNumber=Annotated[float,BeforeValidator(section_styles.hatch_rotation)]
HatchWeightNumber=Annotated[float,BeforeValidator(section_styles.hatch_weight)]
HatchColorInput=Annotated[list[float],BeforeValidator(section_styles.hatch_color)]
CutSurfaceDisplay=Literal['hide','color','svg_hatch','pat_hatch']


def preview_result(response, width, height):
    """Check bridge image bytes before exposing them as MCP image content."""
    image_size(width, height)
    if not isinstance(response, dict) or response.get('mime_type') != 'image/png':
        raise ValueError('Invalid drawing preview response')
    encoded = response.get('data_base64')
    if type(encoded) is not str or len(encoded) > 4 * ((MAX_PNG_BYTES + 2) // 3):
        raise ValueError('Drawing preview payload exceeds its limit')
    data = base64.b64decode(encoded, validate=True)
    if (len(data) < 33 or len(data) > MAX_PNG_BYTES or data[:8] != b'\x89PNG\r\n\x1a\n' or
            data[12:16] != b'IHDR' or struct.unpack('>II', data[16:24]) != (width, height) or
            response.get('width') != width or response.get('height') != height or
            response.get('byte_length') != len(data) or response.get('sha256') != hashlib.sha256(data).hexdigest()):
        raise ValueError('Drawing preview dimensions, size or digest differ from the bridge response')
    metadata = {key: value for key, value in response.items() if key != 'data_base64'}
    return CallToolResult(content=[ImageContent(type='image',data=encoded,mime_type='image/png'),
        TextContent(type='text',text=json.dumps(metadata))],structured_content=metadata)


def register_techdraw_tools(server, checked_call):
    @structured_tool(server, description='Create a measured diameter callout for 1..64 explicitly inspected equal-size full circles. Quantity comes from distinct selected centres, using the multiplication symbol. Optional through/blind termination requires an explicit design source; blind depth additionally requires a controlling measured linear dimension along the full bore axis in a side/section view of the same source part. Geometry cannot infer thread specification, entry face or through termination. Mandatory checks detect changed population, depth or text; regenerate stale callouts. Positions use sheet mm relative to the parent view. Native measured presentation must verify mm; known unit conflicts are refused. Explicit allow_unverified_presentation keeps unknown contexts visible for legacy targets and never bypasses known conflicts.')
    def create_techdraw_hole_callout(page_name: str, view_name: str, references: list[dict[str,str]],
            name: str = 'HoleCallout', termination: str = 'unspecified',
            specification_source: str = '', depth_dimension_name: Optional[str] = None,
            x_mm: float = 25., y_mm: float = 25., precision: int = 2,
            style: str = 'ISO Oriented', font_size_mm: float = 3.5,
            allow_unverified_presentation: bool = False, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'create_techdraw_hole_callout',page_name=page_name,view_name=view_name,
            references=references,name=name,termination=termination,specification_source=specification_source,
            depth_dimension_name=depth_dimension_name,x_mm=x_mm,y_mm=y_mm,precision=precision,
            style=style,font_size_mm=font_size_mm,allow_unverified_presentation=allow_unverified_presentation,document_name=document_name)

    @structured_tool(server, description='Prepare the current projection and inspect a measured hole callout, including its selected-circle population, raw diameter, depth binding, specification provenance and stale/error findings. A valid callout does not prove complete source-feature coverage or termination geometry.')
    def get_techdraw_hole_callout(page_name: str, dimension_name: str,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'get_techdraw_hole_callout',page_name=page_name,
            dimension_name=dimension_name,document_name=document_name)

    @structured_tool(server, description='Update existing TechDraw title-block fields without recreating the sheet or its views/dimensions. Inspect get_techdraw_page for available editable keys. Only provided fields change; unknown keys are refused. Do not invent manufacturing specifications or approval data.')
    def update_techdraw_page(page_name: str, editable_texts: dict[str,str], document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'update_techdraw_page',page_name=page_name,editable_texts=editable_texts,document_name=document_name)

    @structured_tool(server, description='Show or hide the editing frames of views on a TechDraw page. Enable when needed for manual selection/editing; disable when editing is finished, before final review/save/delivery. This controls editing frames, not the printed template border. Read back show_frames to confirm.')
    def set_techdraw_view_frames(page_name: str, enabled: bool, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'set_techdraw_view_frames',page_name=page_name,enabled=enabled,document_name=document_name)

    @structured_tool(server, description='List installed metric DIN/ISO sheet presets from A4 to A0 and named orthographic/isometric view bases. Default is A4 portrait. Includes installed section SVG/FCPAT hatch identifiers. Template/style selection alone does not certify drawing conformance.')
    def list_techdraw_presets(ctx: Context = None):
        return checked_call(ctx, 'list_techdraw_presets')

    @structured_tool(server, description='List installed TechDraw SVG template names for drawing page creation.')
    def list_techdraw_templates(ctx: Context = None):
        return checked_call(ctx, 'list_techdraw_templates')

    @structured_tool(server, description='List TechDraw drawing pages with template fields and view placements.')
    def list_techdraw_pages(document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'list_techdraw_pages', document_name=document_name)

    @structured_tool(server, description='Inspect a TechDraw page, its editable template fields and projected view sources.')
    def get_techdraw_page(page_name: str, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'get_techdraw_page', page_name=page_name, document_name=document_name)

    @structured_tool(server, description='Create a TechDraw page. Defaults to metric DIN/ISO A4 portrait; choose a listed preset up to A0 or an explicit installed SVG template. Presets clear shipped example specifications and declare mm units; template/style selection does not certify the complete drawing.')
    def create_techdraw_page(name: str = 'DrawingPage', template: Optional[str] = None,
            preset: Optional[str] = None, scale: float = 1., editable_texts: Optional[dict[str, str]] = None,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'create_techdraw_page', name=name, template=template, preset=preset, scale=scale,
            editable_texts=editable_texts, document_name=document_name)

    @structured_tool(server, description='Add a source-linked part view using a named orthographic/isometric preset or explicit projection axes. Position uses sheet mm; omitted scale follows the page. Optional line_width_mm sets the visible source-outline weight in printed sheet mm, independent of view scale. Isometric projected lengths are foreshortened and are not true model dimensions.')
    def create_techdraw_view(page_name: str, source_names: list[str], name: str = 'DrawingView',
            direction: Optional[list[float]] = None, view_preset: Optional[str] = None, x_direction: Optional[list[float]] = None, x_mm: float = 100., y_mm: float = 120., scale: Optional[float] = None,
            document_name: Optional[str] = None, ctx: Context = None, line_width_mm: Optional[LineWidthNumber] = None):
        return checked_call(ctx, 'create_techdraw_view', page_name=page_name, source_names=source_names,
            name=name, direction=direction, view_preset=view_preset, x_direction=x_direction,
            x_mm=x_mm, y_mm=y_mm, scale=scale, line_width_mm=line_width_mm, document_name=document_name)

    @structured_tool(server, description='Render a TechDraw sheet or a detail region as an inline MCP PNG image for visual inspection. Optional region_mm=[x,y,width,height] uses sheet millimetres from the bottom-left; the region must fit inside the sheet. Use an overview plus detail previews to inspect text and linework. Requires snapshot permission and FreeCAD GUI rendering.')
    def render_techdraw_page(page_name: str, width: int = 1600, height: int = 1200,
            document_name: Optional[str] = None, region_mm: Optional[list[float]] = None,
            ctx: Context = None) -> CallToolResult:
        image_size(width, height)
        response = checked_call(ctx, 'render_techdraw_page', require_snapshots=True,
            page_name=page_name, width=width, height=height,region_mm=region_mm, document_name=document_name)
        return preview_result(response, width, height)

    @structured_tool(server, description='Inspect selectable projected edges or vertices on a TechDraw part view. Coordinates and lengths are unscaled projected millimetres. Use returned names and reference tokens to create measured dimensions; inspect again after geometry or view placement changes.')
    def get_techdraw_view_geometry(page_name: str, view_name: str, kind: str = 'edges',
            offset: int = 0, limit: int = 64, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'get_techdraw_view_geometry', page_name=page_name, view_name=view_name,
            kind=kind, offset=offset, limit=limit, document_name=document_name)

    @structured_tool(server, description='Create a measured projected TechDraw dimension from inspected geometry references. Lengths accept one straight edge, two vertices, two edges (closest-point separation), or one edge and one vertex (point-to-edge separation). Radii/diameters use circular edges; angles use two straight edges or three vertices. Position is in sheet millimetres relative to the parent-view centre, independent of its scale. Raw linear values/tolerances use mm; angles use degrees. Creation verifies native printed units and refuses known conflicts. Explicit allow_unverified_presentation permits legacy unknown contexts while retaining unverified readback; it never bypasses known conflicts. Styles use FreeCAD ISO/ASME conventions; this does not certify the complete drawing against a standard.')
    def create_techdraw_dimension(page_name: str, view_name: str, references: list[dict[str, str]],
            dimension_type: str = 'Distance', name: str = 'DrawingDimension',
            x_mm: float = 0., y_mm: float = 25., style: str = 'ISO Oriented', precision: int = 2,
            upper_tolerance: float = 0., lower_tolerance: float = 0.,
            document_name: Optional[str] = None, font_size_mm: Optional[float] = None,
            dimension_role: str = 'controlling', allow_unverified_presentation: bool = False, ctx: Context = None):
        return checked_call(ctx, 'create_techdraw_dimension', page_name=page_name, view_name=view_name,
            references=references, dimension_type=dimension_type, name=name, x_mm=x_mm, y_mm=y_mm,
            style=style, precision=precision, upper_tolerance=upper_tolerance, lower_tolerance=lower_tolerance,
            font_size_mm=font_size_mm,dimension_role=dimension_role,allow_unverified_presentation=allow_unverified_presentation,document_name=document_name)

    @structured_tool(server, description='Add a multiline text annotation to a TechDraw sheet at page coordinates in millimetres.')
    def create_techdraw_annotation(page_name: str, text: str, name: str = 'DrawingNote',
            x_mm: float = 20., y_mm: float = 30., font_size_mm: float = 3.5,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'create_techdraw_annotation', page_name=page_name, text=text, name=name,
            x_mm=x_mm, y_mm=y_mm, font_size_mm=font_size_mm, document_name=document_name)

    @structured_tool(server, description='Correct an existing TechDraw text annotation in place. Omitted text, position and font size stay unchanged. Coordinates use absolute sheet millimetres; preserve source specifications and recheck layout after edits.')
    def update_techdraw_annotation(page_name: str, annotation_name: str, text: Optional[str] = None,
            x_mm: Optional[float] = None, y_mm: Optional[float] = None,
            font_size_mm: Optional[float] = None, document_name: Optional[str] = None,
            ctx: Context = None):
        return checked_call(ctx,'update_techdraw_annotation',page_name=page_name,annotation_name=annotation_name,
            text=text,x_mm=x_mm,y_mm=y_mm,font_size_mm=font_size_mm,document_name=document_name)

    @structured_tool(server, description='Reposition, rescale, redirect or change visible outline weight of an existing TechDraw view in place. Position/scale apply to any view type; a new direction/view_preset is restricted to plain projected part views. Optional line_width_mm applies to part/section/detail views in printed sheet mm; per-edge overrides, hidden lines, dimensions and cosmetic line weights remain independent. Section-only cut_surface_display/hatch_pattern/scale/rotation/weight/color control native cut appearance; discover identifiers through list_techdraw_presets. Read section_hatching and inspect exported clipping, clear voids and print-scale strokes. Provide at least one field to change; omitted fields keep their current value.')
    def update_techdraw_view(page_name: str, view_name: str, x_mm: Optional[float] = None, y_mm: Optional[float] = None,
            scale: Optional[float] = None, direction: Optional[list[float]] = None, view_preset: Optional[str] = None,
            x_direction: Optional[list[float]] = None, document_name: Optional[str] = None, ctx: Context = None,
            line_width_mm: Optional[LineWidthNumber] = None,
            cut_surface_display: Optional[CutSurfaceDisplay] = None,hatch_pattern: Optional[str] = None,
            hatch_scale: Optional[HatchScaleNumber] = None,hatch_rotation_deg: Optional[HatchRotationNumber] = None,
            hatch_line_width_mm: Optional[HatchWeightNumber] = None,hatch_color: Optional[HatchColorInput] = None):
        return checked_call(ctx, 'update_techdraw_view', page_name=page_name, view_name=view_name, x_mm=x_mm,
            y_mm=y_mm, scale=scale, direction=direction, view_preset=view_preset, x_direction=x_direction,
            line_width_mm=line_width_mm,document_name=document_name,cut_surface_display=cut_surface_display,
            hatch_pattern=hatch_pattern,hatch_scale=hatch_scale,hatch_rotation_deg=hatch_rotation_deg,
            hatch_line_width_mm=hatch_line_width_mm,hatch_color=hatch_color)

    @structured_tool(server, description='Inspect a measured TechDraw dimension after preparing its current projection. Returns raw value, unit, symbols/format, tolerances, references and available native measurement geometry. Does not accept arbitrary display text as a measurement.')
    def get_techdraw_dimension(page_name: str, dimension_name: str, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'get_techdraw_dimension',page_name=page_name,dimension_name=dimension_name,document_name=document_name)

    @structured_tool(server, description='Edit an existing measured TechDraw dimension in place: position, numeric precision, font size in mm, ISO/ASME style or signed tolerances. Provide at least one field to change; omitted fields keep their current value. Does not change which projected geometry the dimension measures.')
    def update_techdraw_dimension(page_name: str, dimension_name: str, x_mm: Optional[float] = None,
            y_mm: Optional[float] = None, style: Optional[str] = None, precision: Optional[int] = None,
            upper_tolerance: Optional[float] = None, lower_tolerance: Optional[float] = None,
            document_name: Optional[str] = None, font_size_mm: Optional[float] = None,
            dimension_role: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'update_techdraw_dimension', page_name=page_name, dimension_name=dimension_name,
            x_mm=x_mm, y_mm=y_mm, style=style, precision=precision, upper_tolerance=upper_tolerance,
            lower_tolerance=lower_tolerance,font_size_mm=font_size_mm,dimension_role=dimension_role,
            document_name=document_name)

    @structured_tool(server, description='Create drawing-only dash-dot pitch-circle linework from 3..64 inspected circular hole edges in one plain projected view. Fits and verifies the pitch circle, identical hole sizes and optionally equal spacing. Returns measured pitch diameter, count and angular positions. This is a validated snapshot; mandatory conformance checks flag changed references/linework. Inspect geometry again to dimension the resulting circle. Hole size/depth, pattern location and angular orientation still need dimensions; no manufacturing completeness or standards certification is implied.')
    def create_techdraw_hole_pattern(page_name: str, view_name: str, references: list[dict[str,str]],
            name: str = 'HolePattern', require_equal_spacing: bool = True,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,'create_techdraw_hole_pattern',page_name=page_name,view_name=view_name,
            references=references,name=name,require_equal_spacing=require_equal_spacing,document_name=document_name)

    @structured_tool(server, description='Add a cutting-plane section view derived from an existing projected part view, using an explicit model-space section normal and origin. section_direction selects which side of the cut is drawn (Right/Left/Up/Down, default Right). Callers supply the 3D cutting geometry directly; this does not infer a cut line from 2D sheet coordinates or certify the section against a drawing standard. Optional cut_surface_display and installed hatch_pattern select cut appearance; hatch_scale is a native pattern ratio, hatch_rotation_deg adds rotation. pat_hatch supports explicit hatch_line_width_mm. Explicit hatch mode starts with opaque black unless hatch_color RGB is supplied. Inspect actual clipped hatch strokes and clear holes in MCP exports; native configuration alone does not verify rendering.')
    def create_techdraw_section_view(page_name: str, base_view_name: str, section_normal: list[float],
            section_origin: list[float], section_direction: str = 'Right', symbol: Optional[str] = None,
            name: str = 'DrawingSection', x_mm: Optional[float] = None, y_mm: Optional[float] = None,
            scale: Optional[float] = None, document_name: Optional[str] = None, ctx: Context = None,
            cut_surface_display: Optional[CutSurfaceDisplay] = None,hatch_pattern: Optional[str] = None,
            hatch_scale: Optional[HatchScaleNumber] = None,hatch_rotation_deg: Optional[HatchRotationNumber] = None,
            hatch_line_width_mm: Optional[HatchWeightNumber] = None,hatch_color: Optional[HatchColorInput] = None):
        return checked_call(ctx, 'create_techdraw_section_view', page_name=page_name, base_view_name=base_view_name,
            section_normal=section_normal, section_origin=section_origin, section_direction=section_direction,
            symbol=symbol, name=name, x_mm=x_mm, y_mm=y_mm, scale=scale, document_name=document_name,
            cut_surface_display=cut_surface_display,hatch_pattern=hatch_pattern,hatch_scale=hatch_scale,
            hatch_rotation_deg=hatch_rotation_deg,hatch_line_width_mm=hatch_line_width_mm,hatch_color=hatch_color)

    @structured_tool(server, description="Add a magnified detail view circling one anchor point on an existing projected part or section view. anchor_point_mm and radius_mm use that view's own unscaled projected millimetres, the same coordinate system returned by get_techdraw_view_geometry. scale is the detail view's own magnification, independent of the base view's scale.")
    def create_techdraw_detail_view(page_name: str, base_view_name: str, anchor_point_mm: list[float],
            radius_mm: float, name: str = 'DrawingDetail', scale: float = 2.0, x_mm: Optional[float] = None,
            y_mm: Optional[float] = None, document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'create_techdraw_detail_view', page_name=page_name, base_view_name=base_view_name,
            anchor_point_mm=anchor_point_mm, radius_mm=radius_mm, name=name, scale=scale, x_mm=x_mm, y_mm=y_mm,
            document_name=document_name)

    @structured_tool(server, description="Export a complete TechDraw sheet as SVG or PDF bytes, delivered inline with no client filesystem access needed. Requires snapshot permission and FreeCAD GUI rendering; does not certify the drawing against a standard.")
    def export_techdraw_drawing(page_name: str, format: str = 'svg', document_name: Optional[str] = None,
            ctx: Context = None):
        if format not in ('svg','pdf'):
            raise ValueError('Choose an export format: svg or pdf')
        response = checked_call(ctx, 'export_techdraw_drawing', require_snapshots=True, page_name=page_name,
            format=format, document_name=document_name)
        maximum = MAX_SVG_BYTES if format == 'svg' else MAX_PDF_BYTES
        mime = 'image/svg+xml' if format == 'svg' else 'application/pdf'
        if not isinstance(response,dict) or response.get('format') != format or response.get('mime_type') != mime:
            raise ValueError('Invalid drawing export response')
        encoded = response.get('data_base64')
        if type(encoded) is not str or len(encoded) > 4*((maximum+2)//3):
            raise ValueError('Drawing export payload exceeds its limit')
        data = base64.b64decode(encoded,validate=True)
        if (not 0 < len(data) <= maximum or response.get('byte_length') != len(data) or
                response.get('sha256') != hashlib.sha256(data).hexdigest()):
            raise ValueError('Drawing export size or digest differs from bridge response')
        if format == 'pdf' and not data.startswith(b'%PDF-'):
            raise ValueError('Invalid drawing PDF header')
        if format == 'svg':
            import xml.etree.ElementTree as ET
            if b'<!ENTITY' in data.upper():
                raise ValueError('Drawing SVG entity declarations are unsupported')
            if ET.fromstring(data).tag not in ('svg','{http://www.w3.org/2000/svg}svg'):
                raise ValueError('Invalid drawing SVG root')
        return response

    @structured_tool(server, description="Review a TechDraw page with bounded structural and optional SVG text-box heuristics. Returns findings, geometry/rendered-text coverage gaps and a visual-review checklist. Estimated bounds and character-count widths can be wrong; a clean result is neither dimensioning completeness nor DIN/ISO/ASME certification. Geometry inspection prepares current projections in the GUI. check_rendered_text defaults to true and requires snapshot permission; false skips SVG export. Inspect the PNG returned by render_techdraw_page to verify labels, leaders, frame, title block and section/detail intent.")
    def check_techdraw_conformance(page_name: str, check_rendered_text: bool = True,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, 'check_techdraw_conformance', require_snapshots=check_rendered_text, page_name=page_name,
            check_rendered_text=check_rendered_text, document_name=document_name)
