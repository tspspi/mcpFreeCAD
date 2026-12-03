"""Typed operations for a target-installed classic FreeCAD OpticsWorkbench."""
from typing import Optional, Literal

from .structured_tools import structured_tool

from mcp.server.mcpserver import Context
from mcp.types import CallToolResult
from pydantic_core import core_schema

from mcpfreecad.freecad.optics import COMMANDS


TOOL_NAMES = COMMANDS


class OpticalNumber(float):
    @classmethod
    def __get_pydantic_core_schema__(cls,source_type,handler):
        def explicit_number(value):
            if type(value) not in (int,float):
                raise ValueError('Optical parameters require explicit numeric input')
            return value
        return core_schema.no_info_before_validator_function(explicit_number,core_schema.float_schema())


def target_commands(client):
    """Never infer target availability from modules on the MCP server host."""
    try:
        support = client.optics_capabilities()
    except Exception:
        return frozenset()
    if not isinstance(support,dict) or type(support.get("commands")) is not list or any(
            type(name) is not str for name in support["commands"]):
        return frozenset()
    if support.get("available") is not True or support.get("implementation") != "classic-OpticsWorkbench":
        return frozenset()
    return COMMANDS.intersection(support['commands'])


def target_available(client):
    return bool(target_commands(client))


def register_optics_tools(server, checked_call):
    @structured_tool(server, description='List actual named Sellmeier material models from the target-installed OpticsWorkbench, including coefficients and evaluated refractive indices at wavelength_nm. Coefficient C values use nm squared. Spectral validity and measured physical suitability are not established by this numeric evaluation. User-defined constant indices are supported separately.')
    def list_optics_materials(wavelength_nm: OpticalNumber = 580.,ctx: Context = None):
        return checked_call(ctx,'list_optics_materials',wavelength_nm=wavelength_nm)

    @structured_tool(server, description='Inspect a source object containing up to256 solids and obtain paged SolidN geometry tokens for distinct optical material assignments within a compound. Pass object_name, solid_name and reference_token from each chosen row to create_optics_element.solid_references. Inspect again after source geometry or placement changes.')
    def get_optics_solid_geometry(object_name: str,offset: int = 0,limit: int = 64,
            document_name: Optional[str] = None,ctx: Context = None):
        return checked_call(ctx,'get_optics_solid_geometry',object_name=object_name,offset=offset,
            limit=limit,document_name=document_name)

    @structured_tool(server, description='Set an existing lens wrapper to one explicit constant refractive index or one actual installed named material. The assignment applies to this wrapper\'s base objects/selected solids only, preserving other wrappers. specification_source records the design/material requirement. Changed material settings invalidate prior trace evidence; explicitly retrace. Use distinct wrappers for differently specified solids.')
    def set_optics_material(element_name: str,specification_source: str,
            material_name: Optional[str] = None,refraction_index: Optional[OpticalNumber] = None,
            document_name: Optional[str] = None,ctx: Context = None,
            solid_references: Optional[list[dict[str,str]]] = None):
        if material_name is not None:
            capabilities=checked_call(ctx,'get_optics_capabilities')
            if not isinstance(capabilities,dict) or 'list_optics_materials' not in capabilities.get('commands',[]):
                raise RuntimeError('Target Optics Workbench has no supported named material catalog')
        return checked_call(ctx,'set_optics_material',element_name=element_name,
            specification_source=specification_source,material_name=material_name,
            refraction_index=refraction_index,solid_references=solid_references,document_name=document_name)

    @structured_tool(server, description="Render the target FreeCAD optics viewport as an inline MCP PNG for multimodal visual review without shared filesystem access. Requires snapshot permission. Review ray paths alongside get_optics_hits numerical evidence.")
    def render_optics_scene(width: int = 1600, height: int = 1200,
            orientation: Optional[str] = "isometric", fit_view: bool = True,
            document_name: Optional[str] = None, ctx: Context = None) -> CallToolResult:
        from .techdraw_tools import preview_result
        from mcpfreecad.freecad.techdraw import image_size
        image_size(width,height)
        response=checked_call(ctx,"render_optics_scene",require_snapshots=True,
            width=width,height=height,orientation=orientation,fit_view=fit_view,
            document_name=document_name)
        return preview_result(response,width,height)

    @structured_tool(server, description="Inspect rays and optical wrappers in the selected document. Available only when the target FreeCAD has the compatible classic OpticsWorkbench. Geometry uses mm and wavelengths nm. Use render_optics_scene for inline MCP visual review.")
    def list_optics_objects(document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, "list_optics_objects", document_name=document_name)

    @structured_tool(server, description="Create an initially powered-off ray or rectangular parallel beam in the target OpticsWorkbench. direction is a nonzero model-space vector; position and lengths use mm, wavelength nm. name supplies a unique label; returned object.name is the actual FreeCAD identifier. Explicitly trace after creating the optical scene.")
    def create_optics_ray(name: str = "OpticalRay", position_mm: Optional[list[float]] = None,
            direction: Optional[list[float]] = None, wavelength_nm: float = 580.,
            beam_columns: int = 1, beam_rows: int = 1, beam_spacing_mm: float = 1.,
            max_length_mm: float = 1000., max_reflections: int = 16,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx, "create_optics_ray", name=name,
            position_mm=[0.,0.,0.] if position_mm is None else position_mm,
            direction=[1.,0.,0.] if direction is None else direction,
            wavelength_nm=wavelength_nm, beam_columns=beam_columns, beam_rows=beam_rows,
            beam_spacing_mm=beam_spacing_mm, max_length_mm=max_length_mm,
            max_reflections=max_reflections, document_name=document_name)

    @structured_tool(server, description="Declare existing nonempty CAD shapes as a mirror, absorber or lens without changing their geometry. name supplies a unique label; use the returned object.name in subsequent calls. Lens requires either an explicit refractive index or a named material from list_optics_materials. Optionally select inspected solid_references to give different solids in one compound independent wrappers/materials. Statistics default on; transparency uses percent. Diffraction and polarization remain outside this adapter's current scope.")
    def create_optics_element(base_names: list[str], kind: Literal["mirror","absorber","lens"],
            name: str = "OpticalElement", collect_statistics: bool = True,
            transparency_percent: Optional[OpticalNumber] = None, refraction_index: Optional[OpticalNumber] = None,
            document_name: Optional[str] = None, ctx: Context = None,
            material_name: Optional[str] = None,material_source: Optional[str] = None,
            solid_references: Optional[list[dict[str,str]]] = None):
        params = dict(base_names=base_names,kind=kind,name=name,
            collect_statistics=collect_statistics,refraction_index=refraction_index,
            document_name=document_name)
        if material_name is not None or material_source is not None or solid_references is not None:
            capabilities=checked_call(ctx,'get_optics_capabilities')
            required={'set_optics_material'} if material_name is not None or material_source is not None else set()
            if material_name is not None:required.add('list_optics_materials')
            if solid_references is not None:required.add('get_optics_solid_geometry')
            if not isinstance(capabilities,dict) or not required<=set(capabilities.get('commands') or []):
                raise RuntimeError('Target Optics bridge does not support requested material/solid options')
            params.update(material_name=material_name,material_source=material_source,solid_references=solid_references)
        if transparency_percent is not None:
            params["transparency_percent"] = transparency_percent
        return checked_call(ctx,"create_optics_element",**params)

    @structured_tool(server, description="Power and recompute selected rays through the target-installed OpticsWorkbench. Preflights the complete document's ray budget because FreeCAD may recompute other touched rays. Trace results carry a scene fingerprint; geometry/settings edits retire that fingerprint. Does not perform physical validation. Inspect numerical hits and request a viewport snapshot after tracing.")
    def trace_optics_rays(ray_names: list[str], document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,"trace_optics_rays",ray_names=ray_names,document_name=document_name)

    @structured_tool(server, description="Read paged optical hit coordinates in model mm and workbench energy percentages from an optical element. results_current reports whether stored trace fingerprints still match the scene; stale hits require another trace. These are geometric-optics workbench results, not measured optical power or physical qualification.")
    def get_optics_hits(element_name: str, offset: int = 0, limit: int = 128,
            document_name: Optional[str] = None, ctx: Context = None):
        return checked_call(ctx,"get_optics_hits",element_name=element_name,offset=offset,
            limit=limit,document_name=document_name)
