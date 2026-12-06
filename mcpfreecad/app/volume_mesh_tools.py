"""MCP tools for generating and downloading solver-ready volume meshes."""

from hashlib import sha256
from typing import Literal, Optional

def register_volume_mesh_tools(server, checked_call, key_config):
    from .structured_tools import structured_tool
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver.exceptions import ToolError

    def tool(**options):
        return structured_tool(server, **options)

    def owner(ctx):
        return sha256(key_config(ctx).id.encode('utf-8')).hexdigest()

    def call(ctx, command, **params):
        try:
            return checked_call(ctx, command, **params)
        except RuntimeError as error:
            raise ToolError(str(error)) from error

    @tool(description=(
        'Discover volume mesh formats and external FEM solvers on the target FreeCAD host. '
        'Lists solver study families separately from availability of MCP solver execution.'))
    def get_fem_mesh_capabilities(ctx: Context = None):
        return call(ctx, 'get_fem_mesh_capabilities')

    @tool(description=(
        'Save named FEM boundary regions on one CAD object. Replaces its previous definitions. '
        'Use outer_plane with a direction, cylinder with an axis origin, direction and optional radius, '
        'plane with origin and outward direction, inner_shell with a seed inside an enclosed cavity, or union of selectors. '
        'Cylinders accept axial_interval in millimetres along the direction from origin. Selectors use object-local millimetres. '
        'Set expected_faces when a region intentionally spans more than one CAD face.'))
    def set_fem_mesh_regions(object_name: str, definitions: dict[str, dict],
                             document_name: Optional[str] = None, ctx: Context = None):
        return call(ctx, 'set_fem_mesh_regions', object_name=object_name, definitions=definitions,
                    document_name=document_name)

    @tool(description='Read saved FEM boundary regions, current CAD face matches, and unresolved selectors.')
    def get_fem_mesh_regions(object_name: str, document_name: Optional[str] = None, ctx: Context = None):
        return call(ctx, 'get_fem_mesh_regions', object_name=object_name, document_name=document_name)

    @tool(description=(
        'Generate a tetrahedral FEM mesh for a straight extrusion including through-holes, '
        'a stack of extrusion regions with a common cross-section, full single-face revolutions, '
        'coaxial stepped cylindrical solids, small planar solids or blind pockets, '
        'star-shaped solids, and supported partitioned solids such as a torus or a box with disjoint cavities. '
        'Order 1 produces tet4 and order 2 produces tet10. Lengths are in mm. '
        'Set size for cross-section or shell edges and layer_size for axial, angular chord, or radial layer spacing. '
        'Set local_sizes by analysis region or CAD face for local refinement. '
        'min_size and max_size bound the finished tetrahedron corner-to-corner edges. '
        'Returns downloadable native mesh '
        'and CalculiX include artifacts, with CAD boundary groups and quality metadata. '
        'Requires permission to write to the object library.'))
    def generate_fem_volume_mesh(
        object_name: str, document_name: Optional[str] = None, order: Literal[1, 2] = 1,
        deflection: float = 0.1, size: Optional[float] = None, layer_size: Optional[float] = None,
        local_sizes: Optional[dict[str, float]] = None, material_region: str = 'Solid1',
        material_regions: Optional[dict[str, str]] = None,
        formats: Optional[list[Literal['native', 'calculix']]] = None,
        max_nodes: int = 300_000, max_elements: int = 200_000, max_memory_mib: int = 96,
        min_size: Optional[float] = None, max_size: Optional[float] = None,
        ctx: Context = None,
    ):
        return call(ctx, 'generate_fem_volume_mesh', require_library_write=True,
                            mesh_owner=owner(ctx), object_name=object_name, document_name=document_name,
                            order=order, deflection=deflection, size=size, layer_size=layer_size,
                            local_sizes=local_sizes, material_region=material_region, formats=formats,
                            material_regions=material_regions,
                            min_size=min_size, max_size=max_size,
                            max_nodes=max_nodes, max_elements=max_elements, max_memory_mib=max_memory_mib)

    @tool(description=(
        'Read one bounded base64 chunk of a FEM mesh artifact returned by generate_fem_volume_mesh. '
        'Fetch chunks in index order starting at zero and verify the assembled file against the SHA-256.'))
    def read_fem_mesh_chunk(sha256: str, format: Literal['native', 'calculix'],
                            chunk_index: int = 0, ctx: Context = None):
        return call(ctx, 'read_fem_mesh_chunk', mesh_owner=owner(ctx),
                            sha256=sha256, format=format, chunk_index=chunk_index)
