# Solver selection and domain procedures

1. Retrieve `get_fem_solver_capabilities()` and find a solver with `execution_available` and the required `studies` entry. Use its `inputs`, `outputs`, `element_types`, `settings` and `execution_modes` entries to construct the analysis. Only use listed ports and units; check required ports for each material region.
2. Identify the actual computational volume. For fields in air or vacuum, make a separate solid of the field domain (for example a Boolean difference between an enclosing simulation volume and solid components). Select its boundary regions by CAD face identity and verify their resolution. The unmeshed void outside a solid contributes no field samples.
3. Use SI-compatible quantity IDs and explicit units in each binding. Reuse the mesh digest for load-only changes. Regenerate the mesh after a geometry change.
4. Run with the chosen solver ID, check terminal status and inspect the result manifest. Check an analytical or independent numerical reference before using unfamiliar physics.

## Electrostatic reference

Use the coupon and named regions from [MCP_EXECUTION.md](MCP_EXECUTION.md). Replace `MESH_SHA256` with the native digest. Execute this analysis with `solver_id="elmer"`:

```json
{
  "schema": "mcpfreecad.fem.analysis.v1",
  "id": "vacuum_potential",
  "study_family": "electrostatic",
  "meshes": [{"id": "body", "sha256": "MESH_SHA256"}],
  "inputs": [
    {"id": "epsilon", "port": "relative_permittivity", "target": {"mesh": "body", "kind": "material_region", "name": "solid"}, "data": {"kind": "constant", "quantity": "electromagnetics.relative_permittivity", "unit": "1", "value": 1}},
    {"id": "ground", "port": "potential", "target": {"mesh": "body", "kind": "boundary_region", "name": "support"}, "data": {"kind": "constant", "quantity": "electromagnetics.potential", "unit": "V", "value": 0}},
    {"id": "bias", "port": "potential", "target": {"mesh": "body", "kind": "boundary_region", "name": "load"}, "data": {"kind": "constant", "quantity": "electromagnetics.potential", "unit": "V", "value": 300}}
  ]
}
```

Inspect `potential`, `electric_field` and `electric_displacement`. For the 2 mm reference coupon, the ideal field is −150,000 V/m along z. Natural boundaries are insulating in this reference. Use a planar slice for the interior and a fixed color range across a voltage sweep. Use the script procedure in MCP_EXECUTION.md with variable target `{"kind":"analysis_constant","binding":"bias"}`, unit `V`, explicit values and Elmer as solver. Retain the numerical candidate receipts and frame receipts. Verify the same mesh is reused, the camera and displayed units are fixed, and repeated inputs agree numerically.

## Other study models

- **Transient conduction:** use `transient_thermal`, bind conductivity, density, specific heat and an initial temperature on `domain`; add boundary temperature, flux or volumetric power as required. Supply settings `{"steps":10,"time_step_s":0.1}`. Compare temperature evolution against an energy balance.
- **Transient mechanics:** use `transient_mechanical`, linear elastic material, density and suitable constant loads; initial rest is assumed. Use the same time settings. Verify displacement and stress, refine both timestep and mesh.
- **Thermoelasticity:** use `steady_thermoelastic`, thermal and mechanical material properties, thermal expansion and stress-free reference temperature. Verify thermal field and expansion/stress separately.
- **Modes:** use `modal_mechanical` with homogeneous displacement supports, or `modal_acoustic` with density, sound speed and zero pressure-release boundaries; other acoustic walls are naturally rigid. Use `mode_count` and check frequencies separately from the normalized shapes. Electromagnetic cavity modes use `modal_electromagnetic`, Tet4, lossless material properties and PEC boundaries with the advertised frequency target. Read the capabilities for exact required inputs. Mode animation is illustrative and does not represent a predicted physical amplitude.
- **DC conduction:** bind conductivity and electrode potentials with `steady_electric_current`. Inspect potential, field, current density and Joule heating; check current continuity and power balance.
- **Current-free magnetostatics:** use `magnetostatic_scalar` with relative permeability and magnetic scalar potential boundaries only in an appropriate simply connected current-free domain. Inspect magnetic field strength and flux density. Do not substitute this model for a coil or impressed-current problem.
- **Impressed-current magnetostatics:** `magnetostatic_current` uses Tet4 edge elements, a homogeneous material with relative permeability and prescribed uniform current density, and zero tangential magnetic vector potential on named exterior boundaries. Current must be tangential to the remaining natural boundaries. Inspect projected nodal B and H and compare against independent mesh refinement. General coil/circuit or open-boundary modeling is not supported by this adapter family.
- **Mass transport:** use `steady_diffusion` or `transient_diffusion`, material diffusivity and the applicable concentration/source/flux bindings. A prescribed velocity is a constant input, not a coupled flow solution. Supply time settings and initial concentration for the transient case. Check conservation and refine mesh/timestep.
- **Incompressible flow:** select `steady_stokes` for creeping flow or `steady_incompressible_flow` for laminar flow. Bind density, dynamic viscosity, boundary velocity and pressure reference. Check mass conservation, pressure gauge, and velocity profile; refine the mesh around gradients.

For transient and modal inspection, read the result's time or mode axis and select the desired index in `axis_selection` for display and numerical summaries. Check the displayed units and legend before exporting frames. Use the MCP frame tools for images, including when files on the FreeCAD host are inaccessible to the agent.
