"""Typed native material-card and per-solid assignment operations."""
from typing import Optional
from .structured_tools import structured_tool

from mcp.server.mcpserver import Context


def register_material_tools(server,checked_call):
    @structured_tool(server, description='Create a native CAD material card from explicit supplied properties and provenance. Supported scalar keys: Density, YoungsModulus, PoissonRatio, ThermalConductivity, SpecificHeat, ThermalExpansionCoefficient, YieldStrength, UltimateTensileStrength. Values must be quantity strings with dimensionally correct units (PoissonRatio dimensionless). Missing properties remain unspecified. This does not assign renderer colors, an FEM analysis or optical refractive behavior. Use returned material.name as identifier.')
    def create_cad_material(name: str,specification_source: str,properties: Optional[dict[str,str]]=None,
            document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'create_cad_material',name=name,properties=properties or {},
            specification_source=specification_source,document_name=document_name)

    @structured_tool(server, description='Update provided properties of an existing validated native CAD material card, retaining omitted values. Require an explicit specification source. Assignments retain their native card link; readback reports the changed material digest so downstream analyses can be revalidated.')
    def update_cad_material(material_name: str,properties: dict[str,str],specification_source: str,
            document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'update_cad_material',material_name=material_name,properties=properties,
            specification_source=specification_source,document_name=document_name)

    @structured_tool(server, description='List native material cards and supported property units. Managed cards return their supplied properties, internal numeric quantities, provenance and definition digest. Unknown external cards are identified for explicit review.')
    def list_cad_materials(document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'list_cad_materials',document_name=document_name)

    @structured_tool(server, description='Assign a validated native material card to selected SolidN subelements of one source object. Omitted solid_names selects all its solids. Different solids of a compound can use different cards. Existing assignments are refused unless replace_existing=true; replacement preserves unaffected assignments. Links and cleaned-geometry fingerprints persist in the document. This stores CAD material intent; solver and optical assignments require their own tools.')
    def assign_cad_material(material_name: str,source_name: str,solid_names: Optional[list[str]]=None,
            replace_existing: bool=False,name: str='Material assignment',
            document_name: Optional[str]=None,ctx: Context=None):
        return checked_call(ctx,'assign_cad_material',material_name=material_name,source_name=source_name,
            solid_names=solid_names,replace_existing=replace_existing,name=name,document_name=document_name)

    @structured_tool(server, description='Read persisted CAD per-solid material assignments and detect changed geometry, native links or unvalidated card edits. Optionally select a source object to list unassigned solids. Rigid owner placement does not change material identity. Compare material definition digests before reusing downstream analysis results.')
    def get_cad_material_assignments(source_name: Optional[str]=None,document_name: Optional[str]=None,
            ctx: Context=None):
        return checked_call(ctx,'get_cad_material_assignments',source_name=source_name,document_name=document_name)
