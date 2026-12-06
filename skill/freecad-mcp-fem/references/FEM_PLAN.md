# FEM Reference Summary

Use this procedure to select and validate a FEM workflow. Start with the study type and the capabilities reported by the target FreeCAD instance.

For exact MCP tool arguments, read [MCP execution](MCP_EXECUTION.md).

## Core Model

- `analysis`
- `material`
- `mesh`
- `solver`
- `constraint`
- `load`
- `result`

## Select the mesher and solver

1. Discover the supported study types, meshers, solvers, export formats, and result operations. Check static mechanical and thermal support for the requested study.
2. Select a volume mesher that supports the target geometry and required element types. Verify that it preserves the material groups and the faces or edges used by the analysis.
3. Choose an available solver adapter that advertises the required study type, quantities and discretization. For an execution workflow, verify that the adapter supports execution as well as mesh export. Use CalculiX for the initial executable structural and thermal workflows when available. Verify group assignments after import.

For air, fluid, or vacuum, create a CAD solid for the simulation domain. Subtract the vessel, obstacles, or contents from a suitable enclosure, or extract the enclosed cavity. Inspect the resulting solid, name the walls, openings, and far-field boundaries, then mesh the simulation domain itself. Check mesher support for the resulting geometry before proceeding.

For globally fine swept or radial meshes, set `size` and `layer_size` to the same target and omit `local_sizes`. Set `max_size` when every tetrahedron corner-to-corner edge must meet a hard limit. Check the reported edge lengths and CAD volume approximation after generation.

On a full revolution of a closed planar profile outside the axis, the periodic sweep uses `layer_size` for the angular chord spacing. Inspect the returned meshing method and confirm the original CAD boundary group is present. Apply the same edge, quality, and volume checks as for a straight sweep.

## Validation Priorities

1. capability discovery
2. analysis validity
3. mesh validity
4. solver readiness
5. result extraction

Treat these as a rerunnable loop.

Each rerun must be tied to an explicit analysis expectation. Stop only when that expectation is matched or an explicit tradeoff/blocker is recorded.

When analysis setup, mesh quality, solver execution, or result plausibility fails to satisfy the stated analysis expectation:

1. identify the smallest responsible cause
2. correct it
3. rerun the affected validation and solve steps
4. continue revalidating until the requirement is met or an explicit blocker/tradeoff is recorded

## Review results or run a parameter study

- For a design check, inspect the numerical fields and use an overlay of the relevant result. Record the assumptions, units, mesh settings, and convergence evidence in the report.
- For a parameter study, define variable bounds, named CAD regions, objective metrics, and pass/fail constraints before starting the scripted runner. Resolve those regions after each recompute. Review rejected candidates and use the original field samples for metrics unless the study explicitly calls for interpolation or averaging.

### Inspect and visualize solver results

1. Poll the analysis status until completion. Read the result manifest and
   verify the mesh identity, field units, associations and coordinate frames.
2. Query original samples or summaries for the named regions that matter.
   Compare with analytical expectations and mesh refinement results. For
   integration-point fields on a boundary region, summaries include samples
   from the incident volume elements.
3. Create a result overlay for the relevant quantity and component.
   Specify the physical deformation scale (1 for actual displacement, 0 for
   reference geometry). If exaggerating displacement, record the factor.
   Integration-point contours display weighted element means; use original
   samples for numerical acceptance criteria.
4. Capture the overlay through MCP and visually inspect the image and legend.
   For comparable frames set identical image dimensions, color range,
   display unit and deformation scale. Reuse the first frame's camera pose
   for later captures. Keep the frame receipts with the numerical results.
5. Clear temporary overlays once review is finished.
6. For vector fields, inspect direction using vector glyphs. Use the
   same explicit reference magnitude and arrow length for comparable
   captures. Select a vector-only view when the surface obscures arrows.
7. Obtain the structured analysis report with the relevant numerical
   summaries and retained frame IDs. Include the report in the analysis
   handoff. Treat a single mesh's convergence as unassessed until a
   refinement study supplies evidence.
8. For an interior contour, create a planar result slice in document
   coordinates. Inspect the interpolation method and plane recorded in the
   receipt. Capture the slice and include its frame ID in the report.
   Use the original solver samples for numerical comparisons.

### Run scripted parameter studies

1. Discover study and solver execution capabilities. Prepare an editable
   parametric design, saved analysis-region names, and the study's
   mesh settings and analysis template.
2. Set numeric variables with units, bounds or discrete values and
   explicit CAD property or analysis binding targets. Choose an ordered
   sequence, grid or bounded coordinate search. Declare relevant field
   and geometry metrics, objective expressions and constraints.
3. Start the study through MCP. It evaluates a private document snapshot
   independently of the live design. Poll status and inspect individual
   candidate receipts, including failures and convergence status. Use the
   same run IDs to inspect numerical fields and result reports.
4. Cancel or resume a study through its study ID. Resume uses the
   committed journal and repeats an interrupted candidate; the original
   time and artifact limits still apply.
5. Reproduce the selected candidate independently and verify its mesh
   identity and metrics before accepting the optimized design. Review
   mesh-convergence evidence for the objective and constraints.

### Export comparable animation frames

1. Choose CAD-only or FEM visualization. Set the image dimensions,
   camera orientation, and for FEM the field, component, display unit
   and deformation factor. Use an explicit common value range or let
   the renderer calculate it from the completed candidates.
2. Request visualization with the study start call for automatic export,
   or start a separate frame sequence from a completed study. The latter
   allows rerendering with new display settings without further solves.
3. Poll the frame sequence status and inspect the shared camera, range,
   and frame count. Retrieve each frame through MCP. Verify the
   corresponding candidate parameters, geometry and numerical result
   identities, and review missing-frame diagnostics.
4. Assemble the ordered images into an animation using the recorded
   parameter values and units. Keep the frame receipts with the result
   artifacts to preserve reproducibility.

### Interpret sampled or sparse result fields

- Read the result manifest before inspecting a field. Check the axis
  units, explicit sample coordinates and layout.
- For sparse, ragged or masked fields, retrieve the packed auxiliary
  members for entity identifiers, track offsets, validity flags and
  sample coordinates. Preserve omitted and invalid samples as missing.
- Use the dense summary and overlay tools only when the field's
  association and layout support their numerical mapping.

### Perform solver-driven refinement

1. Choose a real integration-point field with declared quadrature,
   such as stress or heat flux. Set an explicit indicator tolerance,
   initial mesh settings, refinement factor, iteration limit and
   resource limits in the CAD study.
2. Start the adaptive study. For a single analysis use an empty
   variable list and one empty explicit candidate map.
3. Inspect every iteration's field indicator, marked CAD regions,
   mesh quality, element count and numerical results. Compare the
   quantity of interest against a refined solution or analytical
   reference. A recovery indicator is a heuristic, not a certified
   error bound.
4. Treat an iteration, size, resource or solver limit as unconverged.
   Retain the diagnostics and latest valid result. Do not accept an
   unconverged candidate as the selected optimization result.

### Plan coupled and time-stepped studies

Coupled graph execution and time stepping are standalone Python runtime features at this release. The MCP tool `get_fem_coupling_capabilities` provides discovery only. Do not attempt to start a coupled graph with `start_fem_analysis`.

1. Discover coupling and solver capabilities. Bind only advertised
   compatible physical quantities, representations and associations.
2. Declare source and destination units, coordinate frames and mesh
   identities. Use identity transfer only for the same discretization;
   require a registered operator and conservation diagnostics for other
   transfers.
3. For time-stepped execution, declare synchronization times, initial
   state, state input bindings and a registered advancement operator.
   Verify that the advancement method is physically applicable and
   numerically stable for the selected step size.
4. Retain each accepted state and its digest-addressed solver and field
   artifacts. Resume from the last verified state after interruption.
   Treat unsupported feedback, time advancement or monolithic physics
   as unavailable until the corresponding backend advertises it.
