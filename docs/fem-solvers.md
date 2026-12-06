# FEM solver domains

Discover the installed backends with `get_fem_solver_capabilities`. Select a backend explicitly and use its advertised study descriptor as the authoritative port, quantity, setting and element-order contract. Mesh discovery draws its study names and result fields from the same adapter descriptors; detection does not imply execution readiness. Both backends are optional and run with bounded POSIX subprocess execution.

| Study ID | CalculiX | Elmer | Model |
| --- | --- | --- | --- |
| `static_mechanical` | ✓ | ✓ | Small-strain linear elasticity |
| `transient_mechanical` | ✓ | ✓ | Linear dynamics, initially at rest, constant loads |
| `modal_mechanical` | | ✓ | Natural frequencies and normalized displacement modes |
| `steady_thermal` | ✓ | ✓ | Fourier conduction |
| `transient_thermal` | ✓ | ✓ | Heat capacity and conduction |
| `steady_thermoelastic` | ✓ | ✓ | Steady temperature followed by linear thermal expansion |
| `electrostatic` | | ✓ | Dielectric potential with optional space charge |
| `steady_electric_current` | | ✓ | DC conduction and Joule power density |
| `magnetostatic_scalar` | | ✓ | Current-free, curl-free magnetic field in a simply connected region |
| `magnetostatic_current` | | ✓ | Homogeneous material, constant impressed current, Tet4 edge discretization |
| `steady_diffusion` | | ✓ | Prescribed advection, diffusion and mass source |
| `transient_diffusion` | | ✓ | Time-dependent mass transport with prescribed velocity |
| `steady_stokes` | | ✓ | Incompressible creeping flow |
| `steady_incompressible_flow` | | ✓ | Laminar incompressible flow |
| `modal_acoustic` | | ✓ | Lossless pressure modes |
| `modal_electromagnetic` | | ✓ | Lossless PEC cavity eigenmodes, tet4 edge discretization |

The native handoff uses Tet4 or Tet10 except the electromagnetic and impressed-current magnetic edge-element models, which accept Tet4. The Elmer adapter writes SI coordinates; CalculiX writes coherent N-mm-s-K and converts imported values to SI. Both retain typed units and mesh identities. Elmer gradient-derived quantities use the nodal interpolants at explicit tetrahedral quadrature points, rather than smoothing into nodal values. Electromagnetic mode visualization uses a normalized nodal projection of the edge solution, rather than the raw edge degrees of freedom.

## Execution procedure

Follow the [FEM skill](../skill/freecad-mcp-fem/SKILL.md) and [domain recipes](../skill/freecad-mcp-fem/references/SOLVER_DOMAINS.md). Always check dimensional units, the physical boundary conditions, the numerical output and independently refined reference meshes. A result's sampled maximum can depend strongly on the mesh near a sharp edge or singular support.

Transient settings specify fixed `steps` and `time_step_s`, with samples at completed increments. Time and mode axes are recorded in the result manifest. For an overlay or summary of sampled fields specify `axis_selection` using the required axis ID and index. Modal amplitudes are normalized; any display magnitude is illustrative. The solver capability descriptor provides valid settings and bounds, including optional Elmer linear solver selection where available.

## Scope

These are typed adapted models within much larger external solver suites. Installed but unadapted modules are not advertised as executable. For example the current-free scalar magnetic model does not handle currents; the impressed-current model is restricted to homogeneous material and constant divergence-free current, with no general coil circuit or open boundaries. The modal electric model does not provide driven harmonic or transient electromagnetic fields. Neither adapter currently exposes nonlinear material laws, contact, turbulence, general reacting transport, charged-particle trajectories or arbitrary user-supplied solver decks. Inter-solver graph execution remains a separate standalone runtime feature. A steady thermoelastic solve provides a qualified one-way temperature-to-stress model; it is not general feedback coupling.
