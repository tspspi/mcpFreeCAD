# FEM contracts v1

The Python modules under `mcpfreecad.fem` use the standard library and can be imported independently of FreeCAD and the solver. The [solver architecture](fem-solver-interface.md) describes the complete planned workflow. This document specifies the implemented analysis and dense result representations.

## Analysis

An analysis definition has schema `mcpfreecad.fem.analysis.v1`. Mesh references contain the SHA-256 of an existing native volume mesh archive. Named inputs bind a typed data representation to an adapter port and a mesh domain or named region.

```json
{
  "schema": "mcpfreecad.fem.analysis.v1",
  "id": "beam",
  "study_family": "static_mechanical",
  "meshes": [{"id": "body", "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
  "inputs": [
    {
      "id": "young_modulus",
      "port": "young_modulus",
      "target": {"mesh": "body", "kind": "material_region", "name": "steel"},
      "data": {"kind": "constant", "quantity": "mechanics.young_modulus", "unit": "GPa", "value": 210}
    }
  ],
  "settings": {}
}
```

The quantity registry uses seven SI base dimension exponents in length, mass, time, electric current, thermodynamic temperature, amount of substance and luminous intensity order. Quantity definitions include an identifier, revision, canonical SI unit, value type, ordered component names, description and semantics. Register additional quantity and unit definitions when needed. Constants use numeric values for real scalars, lists for vectors or tensors, and real/imaginary pairs for complex components. Absolute temperatures and temperature differences have separate conversion semantics.

`validate_analysis` validates the portable description and converts constant quantities to canonical SI units. A field input uses `kind: field`, `quantity`, `quantity_revision`, `unit`, `result_sha256` and `field`. The adapter validates port requirements and resolved mesh regions before execution.

## Dense result artifacts

The ZIP manifest declares schema `mcpfreecad.fem.result.v1`, result ID, analysis SHA-256, backend ID/version/adapter revision, status and field descriptors. Each field records its quantity and revision, unit, coordinate frame, association, sampling domain, ordered components, shape, axes and binary data type. Mesh domains declare the exact mesh SHA-256. Other domains can represent particle collections or other discretizations. Every non-component dimension has an axis descriptor with ID, kind and sample count.

Binary members use little-endian IEEE 754 `f32le`, `f64le`, `c64le` or `c128le`. Complex components store interleaved real and imaginary values. Array layout is row-major with the component axis last. A field descriptor specifies its member name and SHA-256. The manifest includes the quantity and unit definitions needed to decode its fields, including custom definitions. Numeric values must be finite. Explicit validity and sparse or variable-length representations use the optional packed layouts described below.

`write_result` writes packed Python arrays to an atomic ZIP artifact and returns its digest. `read_result` validates manifest and member sizes before allocation and reads only explicitly selected fields. Its return value contains the artifact digest, manifest and selected packed arrays. It verifies the selected members' data digests. Pass an expected archive SHA-256 when reading an artifact from another process. The byte budget applies to the declared decoded artifact data, including metadata.

## Headless solver adapters

`SolverRegistry` accepts adapters with a capability descriptor and execution implementation. The registry verifies that an analysis refers to a supported study family, input quantity, target, representation, resolved mesh identity and existing CAD region before dispatching it. Both adapters support one native volume mesh, including multi-material regions. See [solver domain guide](fem-solvers.md) for per-study element orders and typed settings. The following are the original common stationary models.

| Study family | Required input ports | Optional input ports | Result fields |
| --- | --- | --- | --- |
| `static_mechanical` | `young_modulus`, `poisson_ratio` per material region and `displacement` on a boundary region | `pressure`, `force` on boundary regions | Nodal displacement, integration-point stress, strain and derived von Mises stress |
| `steady_thermal` | `conductivity` per material region and `temperature` on a boundary region | `heat_flux` on boundary regions, `power_density` on material regions | Nodal temperature and integration-point heat flux |

Use `target.components` on a displacement binding to select the constrained Cartesian components. The default constrains all three. Positive pressure is compressive, and positive prescribed normal heat flux enters the domain. A total force is distributed as constant traction using area-weighted boundary shape functions for each tetrahedral order. Overlapping incompatible prescribed boundary values are rejected, and overlapping applied loads are accumulated.

The adapter writes a CalculiX deck in coherent N-mm-s-K units and imports fields in canonical SI units. Integration-point samples include tetrahedral barycentric coordinates and reference quadrature weights. The result includes the analysis digest, the backend version found during discovery and a status with execution diagnostics. The runner accepts a `RunLimits` instance for elapsed-time, address-space and per-file bounds on POSIX and a cancellation predicate. It launches the backend in a separate process group and keeps the native input and output files in the run directory.

For example, create a `SolverRegistry(standard_registry())`, register `CalculixAdapter(executable)`, then call `registry.run('calculix', analysis, {'body': mesh}, new_run_directory, RunLimits())`. The mesh is loaded using `read_native`. The run directory must be new. The returned result path and digest identify the shared result archive.

## MCP execution

1. Call `get_fem_solver_capabilities` to discover registered execution backends and their typed ports. CalculiX follows the configured FreeCAD FEM executable preference.
2. Generate the native mesh and save its SHA-256. Construct the analysis using the exported material and named analysis regions.
3. Call `start_fem_analysis` with the solver ID and analysis definition. Set optional `timeout_seconds`, `memory_mib` and `file_mib` limits. The tool returns immediately with the run ID and running status. It requires library write permission.
4. Poll `get_fem_analysis_status` until the run reaches a terminal state. Use `cancel_fem_analysis` to request cancellation and confirm its final status. The bridge admits one active solver run at a time and leaves the CAD event loop available during external computation.
5. Inspect `get_fem_result_manifest`, then retrieve the artifact with `read_fem_result_chunk` using the run ID, result SHA-256 and each zero-based chunk index. Decode and concatenate the chunks, verify the digest and read the desired fields. Runs and mesh artifacts are scoped to the generating API key's library ownership.

The result artifact is available for standalone numerical evaluation; FreeCAD overlays and scripted studies build on this interface.

## Numerical inspection and native overlays

- `get_fem_result_summary` evaluates original samples, optionally selecting a
  named material or boundary region. It reports extrema, their sample indices,
  arithmetic mean and RMS. For integration-point fields a boundary selection
  includes the original volume samples of incident cells.
- `read_fem_field_samples` returns a bounded row-major sample window, including
  component names, unit and association. It verifies the field data digest
  while streaming the member, retaining only the requested window.
- `show_fem_result_overlay` creates a separate native FreeCAD FEM mesh object
  bound to the exact result mesh digest. Select a scalar component or Cartesian
  vector magnitude and a display unit. Integration-point contours use reference
  quadrature-weighted element means. Queries retain the original samples.
- Geometry uses the reference mesh coordinates in millimetres plus the
  document-world displacement converted to millimetres and multiplied by
  `deformation_scale`. Scale 0 preserves reference geometry; scale 1 shows
  the actual computed displacement. The source CAD object is preserved.
- `capture_fem_result_overlay` returns an image with a legend, range and
  deformation factor, and a digest-addressed retained frame receipt. For
  comparable captures, set the same dimensions, value range and deformation
  scale. Capture the initial orientation and fit, then supply its returned
  `camera` object to subsequent captures instead of an orientation. This
  restores the camera pose and disables automatic fitting.
- Retrieve retained image chunks with `read_fem_frame_chunk`. Inspect and
  remove overlays with `get_fem_overlay_info` and `clear_fem_result_overlay`.
  Clearing an overlay restores the source visibility when it managed that
  visibility.

### Vector glyphs and reports

For real Cartesian fields in the document-world frame, set `show_vectors`
on the overlay. Arrow origins are mesh nodes or element centroids; the
integration-point vectors are reduced componentwise by quadrature weights.
The bounded deterministic sampling selects nonzero vectors in entity order.
Set `arrow_length_mm` to the desired visual length of the
`vector_reference` magnitude in the original field unit. The default
reference is the largest displayed vector magnitude. Set the same explicit
reference for all frames of a sweep. Use `vector_only` to inspect arrows
that would otherwise be obscured by the mesh surface.

`get_fem_analysis_report` returns a versioned JSON report containing the
digest-verified analysis definition, native mesh source (including CAD
geometry digest, meshing parameters, named regions and quality), solver
manifest and diagnostics, original-sample summaries, and requested retained
frame receipts. By default it summarizes scalar fields, Cartesian vector
magnitudes, and each tensor component. Pass `summaries` with explicit
field/component/region selections to customize the report. The convergence
status for a single mesh is explicitly unassessed.

### Planar slices

Call `create_fem_result_slice` with the run and field IDs, and a plane
containing `origin_mm` and `normal` vector triples in document coordinates.
The normal is normalized. An optional `tolerance_mm` specifies plane
classification tolerance. An optional `max_triangles` bounds generated
surface triangles. The slice intersects the displayed geometry, including
any selected displacement factor. Tet4 cells are cut directly; tet10 cells
are divided into eight conforming linear subtetrahedra using all ten
display nodes. Nodal contours use piecewise linear interpolation of the
selected scalar samples; integration-point contours retain the original
element's weighted mean. A plane coincident with a shared triangle emits
that triangle once, using the first incident element in mesh order.
This is a visualization approximation of the finite element field, and
numerical queries still address the original solver samples. The slice
receipt records the plane, method and triangle count. Inspect, capture
and clear the slice using the standard overlay tools.

## Portable parameter-study runner

The `mcpfreecad.fem.study.v1` specification defines typed numeric variables,
their units and target descriptors, explicit bounds or discrete values, a
candidate generator, metric source descriptors, objectives, constraints,
accuracy requirements and resource budgets.

Supported initial generators are:

- `explicit`: a list of complete candidate parameter maps in requested order;
- `grid`: the Cartesian product of discrete variable values in declared order;
- `coordinate_search`: deterministic bounded continuous search, starting from
  `initial`, with `step_fraction` and `minimum_step_fraction`. It evaluates
  both directions along each dimension, chooses the best improvement and
  halves the step when no improvement is found.

Metric expressions are data trees, with `{"metric":"id"}` references,
`{"value":number,"unit":"mm"}` constants and
`{"op":"sub","args":[...]}` arithmetic. Supported operations are absolute
value, addition, subtraction, multiplication and division. Expressions use
canonical SI values and validate dimensional compatibility. Arithmetic on
absolute temperatures requires a separately declared physical transformation.
Objectives are ranked lexicographically in the declared directions. A
constraint specifies its expression, `operator` (`<=` or `>=`), `limit`,
`unit` and optional positive `violation_scale` in that unit. Feasible
candidates take precedence; the optimizer explores infeasible candidates
using normalized constraint violation.

The standalone `run_study(spec, directory, evaluate)` function invokes a
candidate evaluator without requiring FreeCAD or any particular solver.
The evaluator receives a parameter map and a context containing candidate
index/ID, remaining time and artifact budget, and cancellation predicate.
It supplies a status, typed metric results, convergence record, retained byte
count and provenance. An evaluator must enforce its subprocess memory, time
and file limits. Failed, invalid, unconverged and cancelled candidates are
retained in the journal. A study may require convergence explicitly.

The runner atomically retains the normalized study specification and each
candidate journal record, with a hash chain covering parameters, outcomes
and provenance. Resume requires the identical specification and verifies
the journal and deterministic candidate sequence. Completed evaluations are
reused, including the adaptive candidate-generation state. The final
receipt identifies the best feasible candidate and its parameters or the
absence of a feasible answer, and states the reason for termination.

### CAD candidate evaluation

The FreeCAD candidate evaluator opens a fresh immutable FCStd document
snapshot for each evaluation. It records the file digest, recomputes the
model, validates the selected shape, and re-resolves saved FEM regions before
meshing. The original document is independent of candidate changes.

A CAD study extends the portable specification with:

- `model.object`: the selected CAD object's internal name;
- `model.mesh_id`: the ID of the mesh reference in the analysis template;
- `model.mesh`: native volume-mesh generation options;
- `analysis`: a versioned analysis template with a mesh reference ID (the
  evaluator fills the exact mesh digest for each candidate);
- `solver`: registered solver ID and optional per-solve resource limits.

A variable target can be
`{"kind":"cad_property","object":"Beam","property":"Width"}`
or `{"kind":"analysis_constant","binding":"load","component":2}`.
The current CAD property mapping supports editable length, dimensionless
float and integer properties. Expression-driven properties must be varied
through their editable upstream parameters. Constant analysis bindings
retain their declared units; specify a component index for vector inputs.

Metrics can select geometry volume or bounding-box lengths with
`{"kind":"geometry","measure":"volume"}` or original solver samples with
`{"kind":"field_summary","field_id":"displacement","component":"magnitude",
"reduction":"maximum","region":{"kind":"boundary_region","name":"load"}}`.
Reductions include minimum, maximum, mean and RMS. Geometry lengths use
millimetres and volumes use cubic millimetres. Unit conversion happens
before objective and constraint evaluation.

Exact mesh reuse requires matching BREP identity, resolved regions, OCCT
version, meshing settings and limits. The cache verifies the archived
mesh digest and emits a receipt identifying whether generation was reused.
Load-only changes therefore share one mesh while retaining distinct
analysis and result identities. A run preserves the numerical result
artifact in the same per-owner library as independently invoked analyses.

### Asynchronous MCP study control

1. Discover `get_fem_study_capabilities` and
   `get_fem_solver_capabilities`. Prepare the named CAD regions before
   starting the study.
2. Call `start_fem_study` with the specification and source document name.
   The bridge stores a private FCStd snapshot and starts an isolated
   FreeCADCmd worker. The snapshot's bytes are reserved from the study's
   retained artifact budget. The live source document remains unchanged.
3. Poll `get_fem_study_status` for progress and terminal results. Read
   committed numerical outcomes with `get_fem_study_candidate` and the
   immutable effective specification with `get_fem_study_specification`.
   A candidate's analysis run ID can be used with the normal result tools.
4. Request cancellation using `cancel_fem_study`; wait for terminal status
   before calling `resume_fem_study`. The cancelled attempt remains in the
   journal and the same parameters are retried on resume. The evaluation
   count excludes interrupted attempts, while elapsed time and retained
   artifact costs include them. Resume respects the original budgets and
   the exact snapshot identity.
5. Call `reproduce_fem_study_candidate` with the recorded candidate index
   to start a new independent evaluation from the same immutable snapshot
   and parameter values. Compare mesh identity and numerical metrics.
   All study and result artifacts remain scoped to the generating API key.

### Study frame sequences

Use `start_fem_study` with an optional `visualization` object to automatically
queue frame export after numerical evaluation. The study status returns a
`frame_sequence_id`; poll `get_fem_study_frames_status` separately. A
completed study can also be rendered repeatedly using
`start_fem_study_frames`, without rerunning the numerical solver. Both
operations require library write and snapshot permission and a native
FreeCAD GUI. Headless numerical studies remain available independently.

Example visualization settings:

```json
{
  "kind": "fem",
  "field_id": "displacement",
  "component": "magnitude",
  "display_unit": "mm",
  "deformation_scale": 100,
  "width": 1200,
  "height": 900,
  "orientation": "isometric"
}
```

Use `kind: cad` for CAD-only frames and omit field-specific settings.
The default sequence follows committed candidate order; optionally supply
an ordered `candidate_indices` list. A fixed explicit `value_range` may be
supplied for numerical fields. Otherwise a prepass computes a common range
from all usable candidate display fields. Explicit camera settings can be
reused from another sequence. By default the renderer fits the union of
the candidate geometry bounds (deformed bounds for FEM), then reuses
that camera reference for every frame.

The evaluator retains the exact evaluated BREP bytes under their geometry
digest. The renderer verifies the model snapshot and renders the retained
BREP for CAD frames or the exact immutable result mesh for FEM frames in a
separate temporary document. This avoids depending on reproducible OCCT
serialization of a recomputed Boolean model. It restores the original active
document after each capture. Frame receipts record
candidate index and parameters, candidate, model, geometry, mesh and
result identities, common camera reference, resulting camera pose,
field and deformation settings, and image digest. Failed and cancelled
candidate attempts are represented by missing frames with diagnostics.
No previous frame is substituted for a missing one.

Use `get_fem_study_frame` for metadata and inline PNG, or
`read_fem_study_frame_chunk` for bounded digest-addressed retrieval.
Frame sequences have explicit frame-count, elapsed-time and image-byte
limits, and reserve image bytes within the study's retained artifact
budget. Cancel with `cancel_fem_study_frames`. A resumed numerical study
can queue its saved visualization by setting `render_frames: true` on
`resume_fem_study` when snapshot permission is available.

### Independent sample coordinates

An axis can declare `sample_values` and `unit` alongside its ID, kind and
count. This preserves explicit physical coordinates rather than assuming
uniform samples from array indices. Time, frequency and mode coordinates
are checked for strictly increasing order; modes are nonnegative integer
indices and frequencies are nonnegative. Phase samples can follow an
arbitrary ordered sequence in radians or degrees. Axis unit definitions
are included in the portable result archive. Implicit legacy axes remain
readable but carry no physical coordinate inference.

Dynamic coupling can use these coordinates for synchronization and
finite-difference time stepping. The time-stepped scheduler will retain
the state at each accepted step, run the declared solver graph at the
specified synchronization times, apply the registered time advancement
operator and record its step size and convergence/failure status. Actual
dynamic physics requires a backend or advancement operator advertising
that capability.

### Packed sparse and ragged fields

The optional `layout` record extends the dense result format. Omitting
it retains the original dense representation.

- `{"kind":"sparse","domain_count":N}` stores one row per included
  entity. The packed `entity_ids` member contains strictly increasing,
  zero-based uint64 entity indices below the declared domain count.
  The shape describes stored rows, including zero rows for an empty
  sparse field. An omitted entity is unspecified.
- `{"kind":"ragged","track_count":N,"track_ids":true}` stores a
  flattened variable-length sample array. Its uint64 `offsets` member
  contains N+1 nondecreasing offsets spanning the complete array; empty
  tracks are permitted. Optional sorted uint64 `track_ids` preserve
  track identities.
- Any layout can declare `validity:true`. The uint8 `validity` member
  has one 0/1 flag per stored sample, independent of numeric values.
- An axis with `packed_samples:true` and a declared `unit` stores its
  coordinates in a separate `axis:<axis-id>` member as little-endian
  float64 (uint64 for mode indices). Ragged time coordinates describe
  individual samples and may reset between tracks.

Pass the packed arrays as `auxiliary={field_id:{member_key:array}}`
to `write_result`. Member descriptors and digests are written into
the manifest, and all sizes count against the decoded archive budget.
The standalone `read_result_auxiliary` reader validates the member
digest and structural rules while streaming bounded blocks; it can
retain only a requested window. Use `read_fem_field_auxiliary` for
bounded MCP retrieval. The raw field reader returns stored values in
declared sample order. Sparse or masked fields require their explicit
mapping before numerical reductions or visualization, and the
current dense inspection path rejects them rather than treating
omitted or invalid samples as zeros.

## Solver-driven refinement

An optional `model.adaptation` record on a CAD study requests a solve,
estimate, mark and remesh loop for every candidate. A single adaptive
analysis can use no variables and an explicit sequence containing one
empty parameter map.

```json
{
  "field_id": "heat_flux",
  "relative_tolerance": 0.14,
  "max_iterations": 4,
  "refinement_factor": 0.5,
  "mark_fraction": 0.5
}
```

The indicator compares original integration-point components with a
volume-weighted nodal recovery within each material region. The
recovered values are evaluated at the declared barycentric quadrature
coordinates. The relative componentwise L2 discrepancy uses the
reference corner-tetrahedron volumes and the integration weights.
It is a refinement heuristic, independent of the solver, and is not a
guaranteed solution-error bound or an energy-norm estimator. Material
interfaces are recovered independently.

The refinement step ranks exterior CAD groups by incident-cell
discrepancy and marks groups accounting for the requested fraction
of the boundary indicator. It decreases their local sizes, along with
global in-plane and layer targets so interior cells can also improve.
The existing mesher's hard element, node, minimum-size and memory
constraints remain in effect. Straight sweeps advertise which side
groups accept local sizing.

The candidate receipt records each solved mesh, run and result
identity, element count, mesh settings, indicator and marked regions.
The final run's report includes its convergence record. A tolerance
attainment is recorded as converged for this indicator; an iteration,
size, resource or solver failure is separately reported as
unconverged. Such candidates do not participate in feasible
optimization ranking. Always compare the quantity of interest across
meshes or against a reference before drawing engineering conclusions.

## Coupling graphs and time-step execution

The versioned `mcpfreecad.fem.coupling.v1` graph contains named solver
nodes, each with a registered solver ID and analysis definition. A
binding identifies a source node/output port and a destination
node/input binding, including the destination mesh and region. Each
transfer explicitly declares its method, target unit, source/destination
frames, association and conservation policy.

For instance, an identity transfer between two node-associated
temperature fields on the same mesh can use:

```json
{
  "id": "thermal_exchange",
  "source": {"node": "thermal", "port": "temperature"},
  "target": {
    "node": "consumer",
    "binding": {
      "id": "temperature_input",
      "port": "temperature",
      "target": {"mesh": "body", "kind": "domain"}
    }
  },
  "transfer": {
    "method": "identity",
    "unit": "K",
    "association": "node",
    "source_frame": "document_world",
    "target_frame": "document_world",
    "conservation": "identity"
  }
}
```

The graph validator checks the declared solver capabilities, quantity
identity/revision, destination port, mesh identity, regions and
representation. Identity transfer requires that the source and target
mesh digests match. It converts units and can rotate Cartesian vector
or symmetric tensor components between explicitly declared frames using
a right-handed orthonormal rotation matrix. A different discretization
or physical quantity requires a registered transfer or quantity
transformation operator. Conservative nonidentity transfers must supply
an unmapped-entity count and a residual within the declared tolerance.
The default executor has no general interpolation or conservative
projection implementation.

The `sequential` schedule executes an acyclic graph in dependency
order, publishes digest-addressed transfer artifacts, and resolves them
against typed destination ports before invoking the downstream adapter.
The adapter receives only resolved dependency paths. A field-capable
adapter must advertise `field` as an input representation, with
optional accepted associations and coordinate frames.

The `time_stepped` schedule supplies strictly increasing
`times`, their `unit`, a registered `advancement_operator`,
`initial_state` and optional `state_inputs` linking typed state
quantities to node input bindings. Each synchronization step executes
the complete sequential solver graph. The advancement operator
receives current state, completed solver receipts, time and step size
in seconds, a quantity registry and an owned step context. It can
return updated constants or an `AdvancedState` with new immutable
field artifacts. Field state uses the same typed result dependency
contract. The next synchronization step uses the accepted state.
The advancement method determines numerical stability, discretization
and physical integration semantics. The executor does not supply a
universal physical integrator.

`run_coupling` verifies and commits each completed step atomically
with a hash chain, output and transfer digests, time coordinates and
advanced state. Restart requires the identical graph and resource
limits, verifies committed artifacts and resumes from the last accepted
state. Failed attempts retain separate diagnostics. Use
`collect_steps=False` to avoid returning the entire journal in memory;
committed step receipts remain independently readable. Dependency
references retained in memory are limited to external inputs and the
current state between synchronization steps.

Iterative feedback and monolithic schedule descriptors have explicit
initial state, convergence/budget and backend requirements; their
execution remains unavailable until appropriate operators and solver
capabilities are registered. Discover current solver capabilities and
coupling availability through `get_fem_coupling_capabilities`.
The available CalculiX and Elmer models are described in the solver domain guide. Typed cross-physics field inputs are not currently advertised by these external adapters.

A parameterized Python shape must restore its implementation proxy when
the independent study worker opens the snapshot. If the proxy is absent,
the candidate is rejected rather than evaluating a saved, stale shape.
Native parameter-holder objects linked through expressions remain
supported. Invalid selected shapes or invalid upstream CAD dependencies
also invalidate the candidate.

For element-associated volume contours, the visible exterior is a
separate explicit triangle mesh linked to the native volume overlay.
Each exterior triangle receives the scalar display value of its
incident tetrahedron; tet10 faces are subdivided into four triangles
using their midside nodes. The underlying volume mesh and raw field
samples remain unchanged. This avoids relying on the native volume
view's implicit surface tessellation color mapping. The overlay
receipt identifies the exterior display representation and face count.
