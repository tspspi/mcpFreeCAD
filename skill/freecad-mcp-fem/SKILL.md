---
name: freecad-mcp-fem
description: Create, mesh, solve, and inspect FEM analyses in FreeCAD through the mcpfreecad MCP server. Use for structural, thermal, electrostatic, electromagnetic, acoustic, flow and transport workflows when solver-backed analysis is needed, with iterative revalidation until analysis expectations are satisfied. Do not use for pure CAD or CAM tasks.
---

# FreeCAD MCP FEM

Use the connected `mcpfreecad` FEM tools to build reliable analysis studies, meshes, solver runs, and result-inspection loops.

Read [the MCP execution recipe](references/MCP_EXECUTION.md) for exact tool calls and complete mechanical, thermal and parameter-study payloads. Read [the FEM reference](references/FEM_PLAN.md) for meshing, convergence, visualization and coupling guidance.

## Execute a study

1. Call `get_fem_mesh_capabilities` and `get_fem_solver_capabilities`. Choose a solver with `execution_available: true` and the required study family, element type and input ports. A detected executable alone is insufficient.
2. Inspect the CAD solid and define stable named boundaries using `set_fem_mesh_regions`. Check every selector with `get_fem_mesh_regions` before solving.
3. Generate a native mesh with `generate_fem_volume_mesh`. Review its quality, CAD volume, material groups and resolved boundaries. Use its returned native SHA-256 in the analysis.
4. Build the analysis with explicit quantities, units, material values and boundary bindings. Select the solver ID explicitly in `start_fem_analysis`. Poll `get_fem_analysis_status` and stop on a terminal failure; inspect diagnostics before retrying.
5. Use `get_fem_result_manifest` and `get_fem_result_summary` to obtain original numerical samples and units. Compare relevant values on independently refined meshes. Use overlays and inline MCP images for visual review when a GUI is available.
6. For repeated simulations, use `start_fem_study` with editable CAD properties or load constants, explicit objectives and constraints, and bounded candidate counts. Inspect every failed or unconverged candidate and independently reproduce the selected result. Enable study frames only when the target GUI and snapshot permission are available.

Read [solver selection and domain recipes](references/SOLVER_DOMAINS.md) before choosing physics, boundary conditions or transient/modal settings. CalculiX and Elmer are optional execution backends. Choose only advertised study families and ports. Coupled graph execution and inter-solver time stepping require the standalone runtime; an adapter-native transient study can be executed directly through MCP.

## Validation invariant

Every FEM task must keep an explicit mapping from analysis requirement -> responsible study/material/mesh/solver/design assumption -> check that proves it.

When any check fails or a correction changes the analysis assumptions, rerun the affected validation and solve steps until the expectation is matched or an explicit tradeoff/blocker is recorded.

If repeated local fixes do not close the expectation, step back to the owning upstream level such as study definition, boundary conditions, material assumptions, mesh strategy, or the underlying design/process/interface assumption.

## Operating priorities

1. Capability discovery first.
2. Correct study type, material, loads, and constraints.
3. Valid mesh before solver execution.
4. Machine-readable result inspection before interpretation.
5. Correction of the design or analysis assumptions before optimization.

## Start every FEM task

1. Inspect FEM capabilities on the current host.
2. Decide whether the requested physics is actually supported.
3. Define the study type and target geometry.
4. Assign materials before meshing and solver setup.
5. Create the simplest valid constraint/load set first.

## Validation loop

Validate in this order:

1. analysis completeness
2. material assignment completeness
3. mesh validity
4. solver readiness
5. solver execution status
6. result plausibility and extrema
7. result overlays and slices when needed

Tie each validation or result-inspection step to an explicit analysis requirement or acceptance criterion such as stress, displacement, temperature, factor-of-safety, contact behavior, or modal target. Do not treat solver completion by itself as success.

Revalidation is mandatory after any failed check, model correction, or solver rerun. Continue rerunning the affected validation until the analysis expectation is matched or an explicit tradeoff/blocker is recorded.

If any FEM check fails or the results do not satisfy the stated analysis expectation:

1. identify whether the problem is study definition, material data, boundary conditions, mesh quality, solver setup, or the design itself
2. correct the smallest responsible level
3. rerun the affected validation and solver steps
4. continue iterating until the analysis requirement is satisfied or an explicit tradeoff/blocker is recorded

If the result changes a design, process, or interface assumption, rerun the dependent validation at that upstream level as well instead of treating FEM as isolated from the rest of the engineering loop.

If the same expectation keeps failing, step back and reconsider whether the wrong study type, boundary-condition model, material assumption, mesh strategy, or underlying geometry is being validated.

## Completion criteria

Do not report an FEM study as complete until:

- the study type is explicit
- materials are assigned
- the mesh exists and is validated
- the solver backend is available
- the solver run completed successfully
- result fields are inspectable
- the interpretation is tied back to geometry or requirements
- each important analysis expectation is mapped to a completed validation or an explicit accepted tradeoff
- validation and result-review findings were iterated on until the analysis expectations were met or explicitly accepted as remaining risks
