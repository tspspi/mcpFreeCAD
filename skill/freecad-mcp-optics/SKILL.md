---
name: freecad-mcp-optics
description: Set up geometric ray-tracing scenes in FreeCAD through the optional classic OpticsWorkbench MCP tools. Use for rays, beams, mirrors, per-solid constant-index or installed Sellmeier lens materials, absorbers and hit inspection. Verify target capabilities before planning optical operations.
---

# FreeCAD MCP optics

## Procedure

1. Read `bridge_status.optional_workbenches.optics`. The compatible target
   workbench must report `available=true`; check its advertised commands.
   Tools are hidden when the workbench, required dependencies or target GUI are
   unavailable. Installing an addon or dependencies requires the user's approval.
2. Establish the optical purpose, coordinate frame, wavelengths and material
   requirements. Use `list_optics_materials` for the target's actual named
   Sellmeier models, or supply an explicitly established constant index.
   Read the evaluated index, coefficient units and spectral-validity limits.
   Geometry and positions use millimetres, wavelengths nanometres,
   transmission and reported ray energy use percent. Treat this as the installed
   workbench's geometric-optics model. Establish required physical validation
   separately for an actual optical system.
3. Inspect the document and preserve unrelated objects. Create or choose the
   mechanical shapes representing each optical surface/volume. Use the existing
   CAD design tools for geometry changes. `create_optics_element` wraps existing
   shapes as a mirror, absorber or lens. Give independently specified solids
   separate wrappers. For a compound, inspect `get_optics_solid_geometry`, use
   world bounds/centres to identify each required solid, then pass its inspected
   `object_name`, `solid_name` and `reference_token` as `solid_references`.
   Keep `base_names` consistent with those source objects. This path preserves
   source geometry and refreshes nested world placements before tracing.
   Supply the intended index or catalog material and record its requirement
   provenance; verify returned index, coefficients, material and selection scope.
   Statistics should be enabled on surfaces where hits are required.
4. Create rays with `create_optics_ray`. Position and direction are model-space
   values; direction must be nonzero. A rectangular parallel beam uses columns,
   rows and spacing. Begin with a few rays and finite length/reflection limits.
   New rays are off until `trace_optics_rays` is called. The `name` input is a
   preferred label; retain the returned `object.name` as the actual identifier.
   Keep ray labels unique: the installed workbench keys statistics by label.
5. Call `list_optics_objects` to confirm wrapper bases, ray positions,
   wavelengths, budgets and power. Trace the required actual ray names with
   `trace_optics_rays`. The adapter preflights all document rays because a
   recompute can also execute other touched rays. Reduce beam/reflection counts
   if the requested-work limit refuses the scene. The limit estimates ray work;
   geometry complexity still affects runtime.
6. Read `get_optics_hits` for each relevant wrapper. Page with `next_offset`
   until `has_more=false`. Check `results_current`, hit count, coordinates and
   energy against the optical task. A missing hit can indicate an intended
   escape, incorrect orientation, finite ray length, missing wrapper, disabled
   statistics or a modeling error; inspect the scene before diagnosing it.
   For a material revision, use `set_optics_material` on that wrapper with the
   explicit model and `specification_source`, then retrace. This preserves the
   other solids' material settings. A changed selected solid requires fresh
   inspection tokens and an explicit material assignment update; supply its
   new `solid_references` to the setter. Check `solid_bindings_current`,
   `solid_placements_current` and material-definition freshness in readback.
7. Call `render_optics_scene` with an appropriate orientation and inspect its
   inline MCP image. The target supplies the PNG bytes; shared filesystem access
   is unnecessary. Inspect ray paths and optical shapes, correct identified
   mistakes, retrace and reread the numerical hits. A remote model must receive
   image content; a host-only path does not complete visual review.
8. Save the editable document when requested. Reopen and retrace before relying
   on retained hit data. Source geometry, placements, labels and ray/optical
   settings can retire the scene fingerprint. Report the modeled configuration,
   numerical checks and visual inspection actually performed.

## Interpretation limits

The current adapter targets the classic `OpticsWorkbench` Python API. Other
optics addons need their own capability adapter. The target's installed Sellmeier
catalog supplies wavelength-dependent indices; its spectral validity and operating
conditions still need source-data review. Diffraction gratings, polarization,
wave propagation and optimized optical
design are outside the current typed surface. Energy percentages are workbench
simulation values; detector calibration and real optical power require their
own measurements. A valid hit list does not establish optical performance or
manufacturing suitability.

Manual property changes can be made through existing FreeCAD operations when
authorized, followed by inspection and a fresh trace. Do not invent refractive
indices, coatings, wavelengths or measured performance to complete a report.
