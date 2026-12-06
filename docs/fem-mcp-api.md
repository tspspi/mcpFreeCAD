# FEM MCP API

Discover arguments through MCP `tools/list`; the following is the functional index of the 35 FEM tools. See [FEM contracts](fem-contracts.md) for versioned payloads and [the operating skill](../skill/freecad-mcp-fem/SKILL.md) for step-by-step examples.

## Mesh generation and named regions

| Tool | Purpose |
| --- | --- |
| `get_fem_mesh_capabilities` | Supported mesh types, geometry, exports and optional external solver discovery |
| `set_fem_mesh_regions` | Persist object-local CAD boundary selectors |
| `get_fem_mesh_regions` | Resolve saved selectors to current CAD faces |
| `generate_fem_volume_mesh` | Generate a native tet4/tet10 mesh and optional CalculiX include with size, quality and resource settings |
| `read_fem_mesh_chunk` | Retrieve mesh bytes by digest and format |

## Solvers and analysis

| Tool | Purpose |
| --- | --- |
| `get_fem_solver_capabilities` | Discover available execution adapters and typed study/port interfaces |
| `get_fem_coupling_capabilities` | Discover coupling scheduling, transfers and compatible field-input ports |
| `start_fem_analysis` | Start a bounded asynchronous analysis with explicit solver ID |
| `get_fem_analysis_status` | Poll the run and obtain terminal diagnostics and result receipt |
| `cancel_fem_analysis` | Request cancellation of a run |

The target FreeCAD process locates CalculiX via its FEM preferences. Standard location searches `PATH` for `ccx`; a custom location uses the configured `ccxBinaryPath`. The adapter reports executable detection and readiness separately. Execution currently uses POSIX process resource limits and requires `python3`. Call discovery first, select `solver_id="calculix"` explicitly, and use the advertised study IDs (`static_mechanical`, `steady_thermal`). An unavailable or incompatible solver causes a failed run with diagnostics; there is no implicit fallback.

Mesh discovery may also detect Elmer, whose execution adapter is pending. Sequential graph and time-stepping execution are standalone runtime features; the MCP coupling tool provides discovery only.

## Result retrieval and reporting

| Tool | Purpose |
| --- | --- |
| `get_fem_result_manifest` | Read backend, mesh identities, field descriptors and units |
| `get_fem_result_summary` | Original-sample extrema, mean and RMS, optionally by region and component |
| `read_fem_field_samples` | Bounded original-sample window |
| `read_fem_field_auxiliary` | Bounded auxiliary member window for supported sparse, masked and sampled layouts |
| `read_fem_result_chunk` | Retrieve the portable result archive in digest-addressed chunks |
| `get_fem_analysis_report` | Analysis inputs, mesh metadata, diagnostics, numerical summaries and optional frame receipts |

## Visualization

| Tool | Purpose |
| --- | --- |
| `show_fem_result_overlay` | Native scalar contours, optional vectors and displaced geometry |
| `create_fem_result_slice` | Planar scalar contour through a volume mesh |
| `get_fem_overlay_info` | Inspect field, units, display method and provenance |
| `clear_fem_result_overlay` | Remove overlay and restore managed visibility |
| `capture_fem_result_overlay` | Inline PNG with legend, camera and retained frame receipt |
| `read_fem_frame_chunk` | Retrieve retained frame bytes |

## Parameter studies

| Tool | Purpose |
| --- | --- |
| `get_fem_study_capabilities` | Discover candidate methods, supported targets and metrics |
| `start_fem_study` | Run a bounded script from an immutable model snapshot |
| `get_fem_study_status` | Poll status and read selected-candidate receipt |
| `get_fem_study_specification` | Read immutable specification and source identity |
| `get_fem_study_candidate` | Inspect one recorded candidate, including failed attempts |
| `cancel_fem_study` | Request cooperative cancellation |
| `resume_fem_study` | Resume from the committed journal |
| `reproduce_fem_study_candidate` | Independently replay one candidate |

## Study frames

| Tool | Purpose |
| --- | --- |
| `start_fem_study_frames` | Render committed CAD/FEM candidates without rerunning solves |
| `get_fem_study_frames_status` | Poll frame sequence status and common display reference |
| `get_fem_study_frame` | Retrieve frame receipt and inline PNG if available |
| `read_fem_study_frame_chunk` | Retrieve retained frame bytes |
| `cancel_fem_study_frames` | Request cancellation of a frame sequence |

Mesh and analysis artifacts are isolated by MCP API key and library. Generation, study execution and frame export require the appropriate library/snapshot permissions. Native overlay capture requires an initialized FreeCAD GUI. Headless mesh generation, solver execution and numerical retrieval remain available without it. Use SHA-256 receipt verification for every downloaded artifact. Report solver failure, timeout, unsupported inputs and unconverged mesh refinement explicitly.
