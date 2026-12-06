# FEM solver architecture

The engineering workflow uses a common analysis and result interface for interactive checks, multiphysics studies, parametric sweeps and scripted optimization. FreeCAD owns the CAD design, meshing, named geometric selections and visualization. Solver adapters translate the common contract into the numerical backend's input and output formats. Numerical backends can run independently of a FreeCAD process.

CalculiX is the first execution backend. Future adapters can support Elmer, OpenFOAM and the separately developed solver as their capabilities become available. The architecture also accommodates dynamic mechanics, electromagnetic eigenmodes, fluid dynamics, particle flow, radiation transport and X-ray and photon simulations. A solver announces the physics and representations it implements through the adapter contract.

## 1. Physical quantities

A quantity registry describes the meaning of a physical value separately from its storage and location. Each definition records the following.

| Attribute | Meaning |
| --- | --- |
| Identifier and definition revision | Stable namespaced identity and the version of its semantics, such as `mechanics.displacement`. |
| Dimension | SI base dimension exponents, or an explicitly defined dimensionless quantity. |
| Unit | Canonical SI unit and permitted display or backend conversions. Absolute temperature and temperature differences have distinct conversion semantics. |
| Value type | Scalar, vector, tensor, complex scalar, complex vector, or another registered type with defined components. |
| Semantics | Physical meaning, component order, basis and sign conventions, including whether a quantity is intensive, extensive, integrated or a density. |

The field instance declares the actual unit, frame, association, domain and sampling axes. The same quantity can be available on different discretizations. For example, temperature can be nodal in FEM or cell-centered in a finite volume method.

Use SI units at the analysis interface. The mesh artifact already declares document coordinates in millimetres. Convert lengths, loads, material properties, results and deformation consistently at each backend boundary. Record the conversion and retain the original units where useful for provenance. A backend with a coherent non-SI unit system, such as a CalculiX model using mm, N and MPa, must convert every affected quantity together.

Allow adapters to register additional namespaced quantities and their definitions without a core mcpFreeCAD code change. Resolve quantity identities and revisions before exchanging them. Validate dimensional compatibility, shape, domain and relevant physical semantics. Equal dimensions alone do not establish compatibility, for example between energy and torque. Unknown quantities can retain their explicit metadata and numeric representation for storage and inspection. Specialized interpretation and visualization require the corresponding registered capability.

## 2. Fields and discretizations

Results use typed datasets rather than solver-specific result classes. An instance identifies its quantity, data type, array shape, unit, coordinate frame, domain and association. It identifies the mesh or other discretization through an immutable artifact reference and defines how its array indices map to entities or samples. Component order, tensor conventions, complex representation and sampling axes are explicit.

| Data representation | Example |
| --- | --- |
| Dense or sparse mesh fields | Nodal displacement, cell-centered pressure, face-normal heat flux. |
| Integration-point fields | Stress and strain tensors with quadrature scheme and per-element sample ordering. |
| Oriented edge and face fields | Electric circulation along an edge and magnetic flux through a face, including orientation conventions. |
| Time, frequency and eigenmode collections | Transient displacement, complex electromagnetic fields, mode eigenfrequencies, normalization and phase convention. |
| Particle collections and tracks | Particle identities, positions, velocities, energy and variable-length trajectories with explicit sample coordinates. |
| Spectral and angular distributions | Radiative intensity, photon-energy spectra, direction and polarization samples with units and bin definitions. |
| Global quantities | Mass, total absorbed power, integrated flux, resonance frequency and objective values. |

Allow real and complex values, scalar/vector/tensor components, explicit time stamps, frequency points and mode indices. Time values belong to their sampling grid, and the result identifies steady, transient, frequency-domain or eigenmode semantics. Record phasor convention, mode normalization and complex projection when applicable. Eigenmode amplitudes are meaningful only relative to their stated normalization.

A result may refer to multiple meshes, derived discretizations, point sets or other registered sampling domains. Each has its own identity, topology and frame. Extract oriented edges, faces, centroids, dual cells and other derived structures on demand when a formulation requests them. Keep explicit primary-to-derived entity mappings and orientation. Avoid constructing every discretization for every analysis.

Store large data in packed binary arrays accompanied by a versioned JSON manifest, following the mesh handoff approach. Manifest descriptors specify byte order, encoding, dimensions, shape, indexing, offsets or chunk layout and content digest. Sparse data identifies the included entity IDs. Variable-length collections use explicit offsets and sample arrays. Define missing values and validity separately from numeric zero. Use bounded reads, allocation checks and chunked transfer across MCP. Return lightweight metadata and summaries before retrieving numerical arrays or images.

## 3. Analysis, result and adapter contracts

Version the analysis definition, solver capability record, result manifest and study definition separately from the existing `mcpfreecad.volume_mesh.v1` format. Agree exact schema identifiers, field names and binary encodings during the first implementation phase. Retain compatible readers for published contract revisions.

An analysis definition names its study family and references immutable input meshes, material assignments, physical properties, boundary and initial conditions, sources and solve settings. Inputs can be constants, prescribed coordinate/time functions, referenced datasets or expressions defined by supported input descriptors. CAD selections use saved analysis region names and are resolved again when a model changes. A mesh-specific run also records the resolved groups and content digests.

A solver capability descriptor announces the following information.

- Stable adapter identity and contract revision, backend identity and discovered version, availability and execution capability.
- Supported study families, mesh/discretization types, interpolation order, units and result representations.
- Typed required and optional input ports, accepted domains and associations, material properties, boundary and initial conditions, and solve settings.
- Typed output ports, available derived quantities, sampling associations, and supported independent axes.
- Supported execution modes, convergence criteria, coupling capabilities and resource or parallel execution controls.

Discover capabilities from registrations. Keep installation detection, supported mesh export formats, execution readiness and actual result availability distinct. A backend may be installed while only its mesh exporter is implemented. Validate a specific study against discovered capabilities before launching it. The central runner uses advertised ports and a generic adapter interface rather than a fixed list of solver IDs or quantities.

The adapter prepares solver inputs, runs the backend with bounded resources, and translates outputs into the shared result representation. The runner provides status, progress, cancellation, timeout, diagnostics and artifact access. Record backend and adapter versions, analysis identity, input mesh digests, dependency artifacts, solve settings, convergence measures, exit status and output completeness. Preserve solver-native files as optional artifacts for diagnosis and reproducibility. A failed, cancelled or unconverged run must remain distinguishable from a completed usable result.

The common result contract is available outside FreeCAD. Use a standalone reader and validator, and ensure the same numerical fields drive scripts, reports and FreeCAD overlays. Associate every field with its exact discretization. Derived values, averaging and interpolation carry their method and provenance so numerical objectives can explicitly select original or derived samples.

## 4. Coupling physical quantities

Represent a coupled study as a dependency graph of analysis instances. Each directed edge binds an output port on one instance to an input port on another. For example, electromagnetic power density can feed thermal heating, the resulting temperature can feed temperature-dependent material properties or thermal expansion, and displacement can feed a new geometry revision.

```mermaid
flowchart LR
    EM[Electromagnetic study] -->|Power density| TH[Thermal study]
    TH -->|Temperature| ME[Mechanical study]
    TH -->|Temperature-dependent properties| EM
    ME -->|Geometry displacement| EM
```

The binding specifies quantity identity, units, component and coordinate transformation, source and destination discretizations, region correspondence, field-transfer method, sampling time or frequency, and conservation requirements. Match quantities by semantic identity or an explicitly registered transformation. For example, converting current density and electric field to volumetric heating is a physical transformation with declared inputs and units.

| Execution mode | Scheduling and convergence |
| --- | --- |
| Sequential | Execute an acyclic dependency graph in dependency order and pass the resulting artifacts downstream. |
| Iterative | Execute declared feedback groups from explicit initial state, with convergence metrics, tolerances, relaxation, iteration bounds and failure handling. |
| Time-stepped | Exchange fields at declared synchronization times, retaining the state needed for advancement and restart. Record interpolation or subcycling choices. |
| Monolithic | Delegate a declared coupled system to a backend that advertises the corresponding combined physics. |

Transfers between different discretizations must name the method and its validity requirements. Support identity mapping when mesh digests and associations match, interpolation or projection for suitable sampled fields, and conservative transfer for quantities where integrated mass, charge, energy or flux must be preserved. Record unmapped regions and transfer error or conservation residuals. Geometry changes require a new mesh identity and explicit transfer of any retained solution state.

The FEM interface establishes these data contracts and the execution architecture. Implement coupling strategies as their backends and physical transfer operators become available. Expose their availability through capabilities. Verify a simple sequential field exchange using independent test adapters before qualifying coupled physics.

## 5. Scripted parameter studies and optimization

FreeCAD and the solver runner share a deterministic candidate-evaluation procedure. A study specifies multiple named CAD or analysis parameters, types, units, bounds or discrete values, a candidate generation method, objective expressions and feasibility constraints. Support ordered explicit sequences and multidimensional sweeps, and allow optimization strategies to propose new candidates based on completed evaluations. Numeric metrics can use geometry, global quantities, eigenvalues, field components, extrema, integrals, region statistics and derived quantities with declared units and reductions.

For each candidate the runner applies parameters, recomputes the CAD model, resolves named selections, validates and reuses or regenerates the mesh, evaluates the analysis or coupling graph, then evaluates objectives and constraints. Mesh reuse requires matching geometry, mesh settings and resolved region identity. Loads alone can change without remeshing. Invalid, failed and unconverged candidates receive explicit status and diagnostics and remain visible in the study journal. Optimization ranks feasible candidates using the declared accuracy requirements. A scripted run needs no model invocation during evaluation.

Examples include minimizing structural mass subject to displacement and stress limits, varying insulation dimensions against a target heat loss, or tuning multiple geometric dimensions against a specified electromagnetic eigenfrequency or mode criterion. Mode-dependent objectives must define mode identification across candidates, since eigenvalues can cross or change ordering. Keep the first qualified optimizer independent of those later physics-specific solvers.

Record the study specification, candidate parameters, CAD revision, mesh and analysis identities, solver settings, metrics, convergence, artifact references and failure diagnostics. Reproducibly resume a study from recorded candidates and its generation state, and apply consistent budgets and accuracy requirements across candidates. Retain the selected candidate and enough information to reproduce it. Support explicit limits on evaluations, time, memory and retained artifacts.

## 6. FreeCAD overlays and animation frames

Display results in FreeCAD using their associated mesh or explicit visualization mapping. Provide surface or slice contours, vector representations and deformed geometry where the field semantics support them. Keep the original model and result data available for comparison. For displacement, apply the physical nodal displacement vector in the correct coordinate frame and convert metres to document millimetres. A deformation factor of one represents the physical displacement. Exaggerated views identify the applied factor. Complex eigenmodes can be rendered at explicit phase values with their stated normalization and real-part convention.

Frame export is an optional output of the same study runner. Support a general ordered parameter sweep that renders CAD geometry alone, FEM result frames for independent load or design candidates, and sampled time or phase sequences from dynamic results. Render intermediate optimization candidates when requested. Store each frame with its parameter or sample values, model revision, result and mesh identities, execution status and visualization configuration. A CAD-only frame can omit analysis references.

Use a fixed camera, projection, image dimensions, visibility, field selection, unit, color scale and deformation scale across comparable frames. Allow an explicit global range or determine a common range from completed results before rendering. Record missing or unsuccessful frames rather than presenting an earlier field as the current result. Obtain frames and numerical summaries through MCP so agents can review and assemble an animation without direct access to the FreeCAD host filesystem. Frame sequencing is independent of video encoding.

## 7. Initial implementation and acceptance

Start with contracts and standalone validation, then extend the registered solver capabilities to describe typed input and output ports. Implement CalculiX first, initially supporting small static mechanical and steady thermal analyses with tet4 and tet10 and explicit materials and named boundary conditions. Use the existing native handoff and CalculiX mesh exporter. Verify output units, field associations, convergence and error handling against the existing analytical compression, conduction and layered conduction fixtures; extend those fixtures to exercise the full execution and result-import path.

Next verify field contours and deformation in FreeCAD with MCP-delivered images. Implement the generic study runner and qualify a bounded multidimensional design optimization, a CAD-only frame sweep, and a load sweep that reuses a mesh and exports comparable numerical fields and frames. Verify solver-driven adaptation with an error indicator and bounded refinement. Qualify independent adapters and coupling separately from the initial CalculiX physics. Keep the separately developed solver project on the same versioned contracts throughout.
