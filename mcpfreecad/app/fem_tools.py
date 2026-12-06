"""MCP surface for executing registered FEM analyses and retrieving results."""

from hashlib import sha256
from base64 import b64decode
from struct import unpack


def register_fem_tools(server, checked_call, key_config):
    from .structured_tools import structured_tool
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver.exceptions import ToolError
    from mcp.types import CallToolResult, ImageContent

    def tool(**options):
        return structured_tool(server, **options)

    def call(ctx, command, **params):
        try:
            return checked_call(ctx, command, mesh_owner=sha256(key_config(ctx).id.encode('utf-8')).hexdigest(),
                                **params)
        except RuntimeError as error:
            raise ToolError(str(error)) from error

    def image_response(response):
        encoded = response.get('data_base64')
        if encoded is None:
            return response
        if type(encoded) is not str or len(encoded) > 4*((4*1024*1024+2)//3):
            raise ToolError('FEM image exceeds its inline payload budget.')
        data = b64decode(encoded, validate=True)
        if (len(data) < 33 or data[:8] != b'\x89PNG\r\n\x1a\n' or data[12:16] != b'IHDR'
                or unpack('>II', data[16:24]) != (response['width'], response['height'])
                or len(data) != response['byte_length'] or sha256(data).hexdigest() != response['sha256']):
            raise ToolError('FEM image identity or dimensions differ from its frame receipt.')
        metadata = {key: value for key, value in response.items() if key != 'data_base64'}
        return CallToolResult(content=[ImageContent(type='image', data=encoded, mime_type='image/png')], structured_content=metadata)

    @tool(description='Discover registered executable FEM solvers and their supported studies, typed input ports and result fields.')
    def get_fem_solver_capabilities(ctx: Context = None):
        return call(ctx, 'get_fem_solver_capabilities')

    @tool(description='Discover coupling scheduling and transfer contracts and available typed field-input solver ports.')
    def get_fem_coupling_capabilities(ctx: Context = None):
        return call(ctx, 'get_fem_coupling_capabilities')

    @tool(description='Discover headless FEM parameter-study methods, CAD targets, metrics and resume availability.')
    def get_fem_study_capabilities(ctx: Context = None):
        return call(ctx, 'get_fem_study_capabilities')

    @tool(description=('Start an asynchronous study from a private copy of the selected CAD document. '
                       'Use mcpfreecad.fem.study.v1 with typed variables, candidate generation, '
                       'metrics, objectives, constraints and optional analysis/solver. Requires library write permission.'))
    def start_fem_study(study: dict, document_name: str | None = None, visualization: dict | None = None,
                        ctx: Context = None):
        return call(ctx, 'start_fem_study', require_library_write=True, require_snapshots=visualization is not None,
                    study=study, document_name=document_name, visualization=visualization)

    @tool(description='Read asynchronous study progress, terminal receipt and selected candidate.')
    def get_fem_study_status(study_id: str, ctx: Context = None):
        return call(ctx, 'get_fem_study_status', study_id=study_id)

    @tool(description='Read the immutable study specification and snapshot identity.')
    def get_fem_study_specification(study_id: str, ctx: Context = None):
        return call(ctx, 'get_fem_study_specification', study_id=study_id)

    @tool(description='Read one committed candidate receipt, including parameters, metrics, mesh and analysis run identities.')
    def get_fem_study_candidate(study_id: str, index: int, ctx: Context = None):
        return call(ctx, 'get_fem_study_candidate', study_id=study_id, index=index)

    @tool(description='Request cooperative cancellation of a running FEM study.')
    def cancel_fem_study(study_id: str, ctx: Context = None):
        return call(ctx, 'cancel_fem_study', require_library_write=True, study_id=study_id)

    @tool(description='Resume an interrupted study from its immutable model and committed candidate journal.')
    def resume_fem_study(study_id: str, render_frames: bool = False, ctx: Context = None):
        return call(ctx, 'resume_fem_study', require_library_write=True, require_snapshots=render_frames,
                    study_id=study_id, render_frames=render_frames)

    @tool(description='Independently reproduce a recorded candidate using its original model, analysis and parameters.')
    def reproduce_fem_study_candidate(study_id: str, index: int, ctx: Context = None):
        return call(ctx, 'reproduce_fem_study_candidate', require_library_write=True, study_id=study_id,index=index)

    @tool(description=(
        'Start a FEM analysis using a previously generated native mesh artifact in the current library. '
        'Use schema mcpfreecad.fem.analysis.v1, the mesh SHA-256, solver study family, typed input '
        'port values and named CAD regions. Returns a run ID immediately. Poll get_fem_analysis_status. '
        'Requires library write permission.'))
    def start_fem_analysis(solver_id: str, analysis: dict, timeout_seconds: int = 120,
                           memory_mib: int = 512, file_mib: int = 128, ctx: Context = None):
        return call(ctx, 'start_fem_analysis', require_library_write=True, solver_id=solver_id,
                    analysis=analysis, limits={'timeout_seconds': timeout_seconds, 'memory_mib': memory_mib,
                                              'file_mib': file_mib})

    @tool(description='Read the status, diagnostics and result artifact receipt of an FEM analysis run.')
    def get_fem_analysis_status(run_id: str, ctx: Context = None):
        return call(ctx, 'get_fem_analysis_status', run_id=run_id)

    @tool(description='Request cancellation of an active FEM analysis run in the current library.')
    def cancel_fem_analysis(run_id: str, ctx: Context = None):
        return call(ctx, 'cancel_fem_analysis', run_id=run_id)

    @tool(description='Read the result manifest, quantities, units, mesh identities and field descriptors for an FEM run.')
    def get_fem_result_manifest(run_id: str, ctx: Context = None):
        return call(ctx, 'get_fem_result_manifest', run_id=run_id)

    @tool(description=('Build a shareable FEM report with exact analysis inputs, mesh source and quality, '
                       'solver diagnostics, original-sample numerical summaries and selected frame receipts. '
                       'Single-mesh reports explicitly leave convergence unassessed.'))
    def get_fem_analysis_report(run_id: str, summaries: list[dict] | None = None,
                                frame_ids: list[str] | None = None, ctx: Context = None):
        return call(ctx, 'get_fem_analysis_report', run_id=run_id, summaries=summaries, frame_ids=frame_ids)

    @tool(description='Retrieve a bounded base64 chunk of an FEM result archive. Verify the assembled archive using its SHA-256.')
    def read_fem_result_chunk(run_id: str, sha256: str, chunk_index: int = 0, ctx: Context = None):
        return call(ctx, 'read_fem_result_chunk', run_id=run_id, sha256=sha256, chunk_index=chunk_index)

    @tool(description=(
        'Summarize original FEM field samples with their units and extrema locations. Select a component '
        'or Cartesian vector magnitude, optionally a named material or boundary region. Boundary selection '
        'of integration-point fields uses the samples of incident volume elements. Use axis_selection for explicit time/mode/frequency indices.'))
    def get_fem_result_summary(run_id: str, field_id: str, component: str | None = None,
                               region: dict | None = None, complex_projection: str | None = None,
                               axis_selection: dict[str,int] | None = None, ctx: Context = None):
        return call(ctx, 'get_fem_result_summary', run_id=run_id, field_id=field_id, component=component,
                    region=region, complex_projection=complex_projection, axis_selection=axis_selection)

    @tool(description='Read a bounded packed auxiliary window (entity IDs, offsets, track IDs, validity or independent axis coordinates).')
    def read_fem_field_auxiliary(run_id: str, field_id: str, member: str, first: int = 0,
                                 count: int = 1, ctx: Context = None):
        return call(ctx, 'read_fem_field_auxiliary', run_id=run_id, field_id=field_id, member=member,
                    first=first, count=count)

    @tool(description='Read a bounded window of original field samples in row-major sample order, with components and units.')
    def read_fem_field_samples(run_id: str, field_id: str, first_sample: int = 0,
                               sample_count: int = 1, ctx: Context = None):
        return call(ctx, 'read_fem_field_samples', run_id=run_id, field_id=field_id,
                    first_sample=first_sample, sample_count=sample_count)

    @tool(description=(
        'Create a native FreeCAD FEM result overlay in document coordinates. Select a field/component, '
        'optional display unit and fixed color range. A deformation scale of 1 shows the physical displacement; '
        '0 displays the reference geometry. Integration-point fields display a weighted element mean. '
        'Raw solver samples remain available through result queries.'))
    def show_fem_result_overlay(run_id: str, field_id: str, component: str | None = None,
                                display_unit: str | None = None, value_range: list[float] | None = None,
                                deformation_scale: float = 0., complex_projection: str | None = None,
                                hide_source: bool = False, wireframe: bool = False,
                                show_vectors: bool = False, vector_only: bool = False,
                                max_vectors: int = 200, arrow_length_mm: float = 1.,
                                vector_reference: float | None = None,
                                axis_selection: dict[str,int] | None = None, mode_amplitude_mm: float | None = None,
                                document_name: str | None = None, ctx: Context = None):
        return call(ctx, 'show_fem_result_overlay', run_id=run_id, field_id=field_id, component=component,
                    display_unit=display_unit, value_range=value_range, deformation_scale=deformation_scale,
                    complex_projection=complex_projection, hide_source=hide_source, wireframe=wireframe,
                    show_vectors=show_vectors, vector_only=vector_only, max_vectors=max_vectors,
                    arrow_length_mm=arrow_length_mm, vector_reference=vector_reference,
                    document_name=document_name, axis_selection=axis_selection, mode_amplitude_mm=mode_amplitude_mm)

    @tool(description=('Cut a planar contour through a FEM result mesh in document millimetres. '
                       'Specify plane origin_mm and normal triples. Tet10 uses eight linear subtetrahedra; '
                       'nodal scalar samples are linearly interpolated and element fields retain their display mean. '
                       'Use the standard overlay capture, inspection and clear tools.'))
    def create_fem_result_slice(run_id: str, field_id: str, plane: dict, component: str | None = None,
                                display_unit: str | None = None, value_range: list[float] | None = None,
                                deformation_scale: float = 0., complex_projection: str | None = None,
                                hide_source: bool = False, wireframe: bool = False, max_triangles: int = 200000,
                                axis_selection: dict[str,int] | None = None, mode_amplitude_mm: float | None = None,
                                document_name: str | None = None, ctx: Context = None):
        return call(ctx, 'create_fem_result_slice', run_id=run_id, field_id=field_id, plane=plane,
                    component=component, display_unit=display_unit, value_range=value_range,
                    deformation_scale=deformation_scale, complex_projection=complex_projection,
                    hide_source=hide_source, wireframe=wireframe, max_triangles=max_triangles,
                    document_name=document_name, axis_selection=axis_selection, mode_amplitude_mm=mode_amplitude_mm)

    @tool(description='Inspect the numerical result identity, display method, units, color range and deformation scale of a FEM overlay.')
    def get_fem_overlay_info(overlay_id: str, document_name: str | None = None, ctx: Context = None):
        return call(ctx, 'get_fem_overlay_info', overlay_id=overlay_id, document_name=document_name)

    @tool(description='Remove a FEM overlay owned by this API key and restore source visibility if the overlay managed it.')
    def clear_fem_result_overlay(overlay_id: str, document_name: str | None = None, ctx: Context = None):
        return call(ctx, 'clear_fem_result_overlay', overlay_id=overlay_id, document_name=document_name)

    @tool(description=(
        'Capture a native FEM overlay with a scalar color legend and deformation factor as an inline PNG. '
        'Returns a retained frame ID and digest for animation or later retrieval. Requires snapshot permission.'))
    def capture_fem_result_overlay(overlay_id: str, width: int = 1200, height: int = 900,
                                   orientation: str | None = None, fit_view: bool = True,
                                   camera: dict | None = None,
                                   document_name: str | None = None, ctx: Context = None):
        response = call(ctx, 'capture_fem_result_overlay', require_snapshots=True, overlay_id=overlay_id,
                        width=width, height=height, orientation=orientation, fit_view=fit_view, camera=camera,
                        document_name=document_name)
        return image_response(response)

    @tool(description='Read one bounded chunk of a retained FEM visualization frame by run ID, frame ID and digest.')
    def read_fem_frame_chunk(run_id: str, frame_id: str, sha256: str, chunk_index: int = 0, ctx: Context = None):
        return call(ctx, 'read_fem_frame_chunk', require_snapshots=True, run_id=run_id, frame_id=frame_id,
                    sha256=sha256, chunk_index=chunk_index)

    @tool(description=('Start ordered CAD or FEM frame rendering from committed study candidates. '
                       'Use fixed image dimensions and camera; FEM frames use a common field range. '
                       'Requires library write and snapshot permission.'))
    def start_fem_study_frames(study_id: str, visualization: dict, ctx: Context = None):
        return call(ctx, 'start_fem_study_frames', require_library_write=True, require_snapshots=True,
                    study_id=study_id, visualization=visualization)

    @tool(description='Read study frame sequence progress, shared camera, color range and terminal status.')
    def get_fem_study_frames_status(study_id: str, sequence_id: str, ctx: Context = None):
        return call(ctx, 'get_fem_study_frames_status', require_snapshots=True,
                    study_id=study_id, sequence_id=sequence_id)

    @tool(description='Retrieve a study frame with candidate provenance and an inline PNG when available.')
    def get_fem_study_frame(study_id: str, sequence_id: str, index: int, ctx: Context = None):
        return image_response(call(ctx, 'get_fem_study_frame', require_snapshots=True,
                                   study_id=study_id, sequence_id=sequence_id, index=index))

    @tool(description='Read one bounded chunk of a retained study frame by its digest.')
    def read_fem_study_frame_chunk(study_id: str, sequence_id: str, index: int, sha256: str,
                                   chunk_index: int = 0, ctx: Context = None):
        return call(ctx, 'read_fem_study_frame_chunk', require_snapshots=True, study_id=study_id,
                   sequence_id=sequence_id, index=index, sha256=sha256, chunk_index=chunk_index)

    @tool(description='Request cancellation of an active study frame sequence; missing frames are recorded.')
    def cancel_fem_study_frames(study_id: str, sequence_id: str, ctx: Context = None):
        return call(ctx, 'cancel_fem_study_frames', require_library_write=True, require_snapshots=True,
                    study_id=study_id, sequence_id=sequence_id)
