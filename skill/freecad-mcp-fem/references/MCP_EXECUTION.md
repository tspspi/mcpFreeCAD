# FEM MCP execution recipes

Use the live tool schemas and capability responses as authoritative. These examples use a small rectangular numerical reference coupon; use documented material properties, physically justified loading, and geometrically appropriate boundary selectors for actual analyses.

## 1. Prepare a model and mesh

Call `get_fem_solver_capabilities()` and select a solver with `execution_available: true`, the requested `studies[].id`, suitable element types and all required ports. Call `get_fem_mesh_capabilities()` for mesh options. CalculiX uses the FreeCAD FEM executable preference on the target host; when it is absent, report that execution is unavailable and do not invent results. A mesh export remains possible.

For a fresh reference coupon, call these tools with the arguments shown (dimensions in mm):

- `new_document(name="FEMReference")`
- `create_parametric_primitive(kind="box", name="Coupon", params={"length":3,"width":2,"height":2}, document_name="FEMReference")`
- `set_fem_mesh_regions(object_name="Coupon", document_name="FEMReference", definitions={"support":{"kind":"outer_plane","direction":[0,0,-1]},"load":{"kind":"outer_plane","direction":[0,0,1]}})`
- `get_fem_mesh_regions(object_name="Coupon", document_name="FEMReference")`
- `generate_fem_volume_mesh(object_name="Coupon", document_name="FEMReference", order=2, layer_size=0.7, material_region="solid", formats=["native"])`

Use the actual internal object and document names returned by MCP. Confirm that both named regions resolve, each to one intended face. Check that the element type is tet10, minimum Jacobian is positive, material region is `solid` and the mesh volume agrees with the CAD volume (12 mm³ here). Inspect quality, sizing and boundary completeness before using the mesh. The native artifact digest is `artifacts.native.sha256` in the mesh-generation response.

## 2. Mechanical analysis

Pass the following JSON as the `analysis` argument of `start_fem_analysis`, replacing `MESH_SHA256` with the returned native digest. Pass `solver_id="calculix"` separately. The example uses a homogeneous linear elastic reference material and a 5 MPa compressive pressure. The Poisson ratio is deliberately zero to permit an exact uniaxial reference comparison.

<!-- mechanical-example -->
```json
{
  "schema": "mcpfreecad.fem.analysis.v1",
  "id": "compression",
  "study_family": "static_mechanical",
  "meshes": [{"id": "body", "sha256": "MESH_SHA256"}],
  "inputs": [
    {"id": "E", "port": "young_modulus", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "mechanics.young_modulus", "unit": "MPa", "value": 2000}},
    {"id": "nu", "port": "poisson_ratio", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "mechanics.poisson_ratio", "unit": "1", "value": 0}},
    {"id": "support", "port": "displacement", "target": {"mesh": "body", "kind": "boundary_region", "name": "support"}, "data": {"kind": "constant", "quantity": "mechanics.displacement", "unit": "m", "value": [0, 0, 0]}},
    {"id": "load", "port": "pressure", "target": {"mesh": "body", "kind": "boundary_region", "name": "load"}, "data": {"kind": "constant", "quantity": "mechanics.pressure", "unit": "MPa", "value": 5}}
  ]
}
```

Use positive pressure for compression; a force vector represents total distributed force in document-world coordinates. A displacement binding can select Cartesian components with `target.components`; omitting it constrains all three. Restrain rigid-body motion without imposing unjustified constraints. Check the advertised quantity IDs and units rather than inferring them from port names.

Poll `get_fem_analysis_status(run_id=...)` until terminal, respecting the requested resource limits. On completion, call:

- `get_fem_result_manifest(run_id=...)`: confirm mesh digest, units and field IDs.
- `get_fem_result_summary(run_id=..., field_id="displacement", component="z", region={"kind":"boundary_region","name":"load"})`: the reference displacement is approximately −5 × 10⁻⁶ m (−0.005 mm). Verify against the reported unit.
- `get_fem_result_summary(run_id=..., field_id="von_mises")`: the ideal uniaxial reference stress is 5 MPa, reported in Pa.
- `show_fem_result_overlay(run_id=..., field_id="displacement", component="magnitude", display_unit="mm", deformation_scale=100, document_name="FEMReference")`
- `capture_fem_result_overlay(overlay_id=..., orientation="isometric")`: inspect the inline PNG with its legend; scale 100 explicitly magnifies deformation.
- `get_fem_analysis_report(run_id=...)`: record solver, input, mesh and result provenance.
- `clear_fem_result_overlay(overlay_id=..., document_name="FEMReference")` when done.

Use `read_fem_field_samples` for original numeric sample windows and `read_fem_field_auxiliary` for supported packed layouts. For full archive retrieval, request all chunks in increasing order using `read_fem_result_chunk`, decode base64, concatenate and verify SHA-256 against the run receipt. Use `read_fem_mesh_chunk` likewise for a mesh.

## 3. Steady thermal analysis

Reuse the same mesh for the following independent thermal reference problem. Use the same `start_fem_analysis` procedure. Thermal inputs declare absolute temperature or thermal flux quantities. The remaining faces have natural zero normal flux in this example.

<!-- thermal-example -->
```json
{
  "schema": "mcpfreecad.fem.analysis.v1",
  "id": "conduction",
  "study_family": "steady_thermal",
  "meshes": [{"id": "body", "sha256": "MESH_SHA256"}],
  "inputs": [
    {"id": "k", "port": "conductivity", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "thermal.conductivity", "unit": "W/(m*K)", "value": 10}},
    {"id": "cold", "port": "temperature", "target": {"mesh": "body", "kind": "boundary_region", "name": "support"}, "data": {"kind": "constant", "quantity": "thermal.temperature", "unit": "K", "value": 300}},
    {"id": "hot", "port": "temperature", "target": {"mesh": "body", "kind": "boundary_region", "name": "load"}, "data": {"kind": "constant", "quantity": "thermal.temperature", "unit": "K", "value": 310}}
  ]
}
```

The temperature should range from 300 to 310 K and the ideal heat-flux z component should be approximately −50,000 W/m². Inspect both original field summaries and an overlay or slice. Thermal results have no mechanical displacement; use `deformation_scale=0`.

For real studies, independently refine the mesh and compare the quantity of interest (not just the solver's completion status). Do not infer contact, plasticity, fatigue, convection or transient behavior from these stationary reference models. Choose another advertised study family when time-dependent physics is needed.

## 4. Scripted study

Use `get_fem_study_capabilities()`, then pass the complete following JSON as `study` to `start_fem_study(document_name="FEMReference", study=...)`. This load-only sweep reuses the exact mesh and runs two pressure values. The analysis template omits its mesh digest because the study evaluator generates it. For a CAD design sweep, use a variable target `{"kind":"cad_property","object":"Coupon","property":"Height"}` with unit `mm` and discrete values or bounds; vary editable upstream parameters for expression-driven geometry.

<!-- study-example -->
```json
{
  "schema": "mcpfreecad.fem.study.v1",
  "id": "load_sweep",
  "model": {"object": "Coupon", "mesh_id": "body", "mesh": {"order": 2, "layer_size": 0.7, "material_region": "solid"}},
  "solver": {"id": "calculix"},
  "analysis": {
    "schema": "mcpfreecad.fem.analysis.v1",
    "id": "compression",
    "study_family": "static_mechanical",
    "meshes": [{"id": "body"}],
    "inputs": [
      {"id": "E", "port": "young_modulus", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "mechanics.young_modulus", "unit": "MPa", "value": 2000}},
      {"id": "nu", "port": "poisson_ratio", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "mechanics.poisson_ratio", "unit": "1", "value": 0}},
      {"id": "support", "port": "displacement", "target": {"mesh": "body", "kind": "boundary_region", "name": "support"}, "data": {"kind": "constant", "quantity": "mechanics.displacement", "unit": "m", "value": [0, 0, 0]}},
      {"id": "load", "port": "pressure", "target": {"mesh": "body", "kind": "boundary_region", "name": "load"}, "data": {"kind": "constant", "quantity": "mechanics.pressure", "unit": "MPa", "value": 5}}
    ]
  },
  "variables": [{"id": "pressure", "type": "real", "unit": "MPa", "values": [2, 5], "target": {"kind": "analysis_constant", "binding": "load"}}],
  "generation": {"method": "grid"},
  "metrics": [{"id": "displacement", "unit": "mm", "source": {"kind": "field_summary", "field_id": "displacement", "component": "magnitude", "reduction": "maximum", "region": {"kind": "boundary_region", "name": "load"}}}],
  "objectives": [{"direction": "minimize", "expression": {"metric": "displacement"}}],
  "constraints": [],
  "limits": {"max_evaluations": 2, "timeout_seconds": 90, "artifact_bytes": 67108864}
}
```

Poll `get_fem_study_status`, inspect receipts using `get_fem_study_candidate`, and check that both candidates share a mesh but have distinct results. Use `reproduce_fem_study_candidate` to independently verify a candidate. Compare the computed displacement magnitudes with the reference 0.002 and 0.005 mm. Only use an accepted, converged candidate in a design decision; a deliberately non-adaptive example still requires an independent mesh-refinement check for a real design.

For frame export, pass `visualization={"kind":"fem","field_id":"displacement","component":"magnitude","display_unit":"mm","deformation_scale":100,"orientation":"isometric","width":1200,"height":900}` to `start_fem_study_frames(study_id=..., visualization=...)`. Poll `get_fem_study_frames_status`; retrieve each `get_fem_study_frame` by index and check its provenance. Keep a common camera, color range and scale for comparative frames. Retain missing frame diagnostics rather than substituting older images.

Read [FEM_PLAN.md](FEM_PLAN.md) for adaptive refinement, convergence, and coupled-study limitations.
