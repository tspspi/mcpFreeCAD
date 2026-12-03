# CAD material cards and solid assignments

Use the material tools to record explicit physical-property intent in an
editable FreeCAD document. Native material cards store the supplied quantities;
native link/subelement assignments associate them with individual solids.

## Procedure

1. Establish the material designation, state and approved property source.
   Identify which properties the downstream task requires. Missing properties
   remain unspecified; a material name does not supply density or elastic data.
2. Call `list_cad_materials` to inspect existing cards and supported property
   units. Create a card with `create_cad_material`, an explicit name,
   `specification_source` and quantity strings.
3. Inspect the owning CAD object's topology. Assign a card with
   `assign_cad_material(material_name, source_name, solid_names)`. Names such as
   `Solid1` and `Solid2` select distinct solids in one compound. Omitting
   `solid_names` selects all solids of the source object.
4. Read `get_cad_material_assignments(source_name=...)`. Confirm each native
   material link, solid selection, current geometry and the unassigned-solid
   inventory. Check the global assignment readback for conflicting assignments.
5. To replace a material, explicitly set `replace_existing=true`. A partial
   replacement retains the other solid selections. Update supplied properties
   with `update_cad_material`; compare definition digests before reusing prior
   analysis results.
6. Save/reopen and verify the assignments again. A changed solid or broken
   native link retires its assignment evidence. Reinspect the current topology
   before reassigning it. A rigid owner placement retains physical material.

Supported scalar properties are Density, YoungsModulus, PoissonRatio,
ThermalConductivity, SpecificHeat, ThermalExpansionCoefficient, YieldStrength
and UltimateTensileStrength. The target FreeCAD unit engine checks their
physical dimensions. Positive material constants must be positive; scalar
isotropic PoissonRatio is constrained to the open interval (-1, 0.5). Thermal
expansion can be negative. Tensor-valued, nonlinear and temperature-dependent
constitutive models require their own downstream representation.

Source fingerprints remove triangulation, transient topology lifecycle/check
flags and the sign of exact numeric zero. Nonzero coordinates retain their
serialized precision. Native paired-solid snapshots undergo the same FCStd
writer as their source solids, allowing readback to compare both restored
representations without rounding coordinates. Original fingerprints remain
provenance. Legacy assignments retain strict legacy-digest checks; explicitly
reassign a retired legacy selection to create native snapshots. Unknown formats
fail with an explicit unsupported-format error. These checks validate selected
solid identity within the supported document representation. Measured material
properties and manufacturing certification require their own evidence.

These CAD assignments preserve material intent. Configure the relevant solver
analysis or optical workbench model explicitly before simulation. Optical
indices, dispersion and coatings have their own semantics. Renderer colour and
transparency remain independent of physical-property assignments.
