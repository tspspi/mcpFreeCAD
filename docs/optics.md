# Optional OpticsWorkbench tools

The bridge supports the classic FreeCAD `OpticsWorkbench` Python API. Discovery
runs inside the target FreeCAD, including remote targets; installing the addon
only on the MCP server host does not advertise optics tools. `bridge_status`
reports `optional_workbenches.optics` with installation, API compatibility, GUI,
dependencies, supported commands and limits. Tool listing and lookup use a lightweight authenticated capability command on
the target and hide optics when unavailable; unrelated workbenches stay unloaded. Each operation rechecks availability.

| Task | MCP tool |
| --- | --- |
| Inspect scene objects | `list_optics_objects` |
| Create a ray or rectangular parallel beam | `create_optics_ray` |
| Wrap existing shapes as mirror, absorber or lens | `create_optics_element` |
| Recompute selected rays | `trace_optics_rays` |
| Read paged hit positions and energy percentages | `get_optics_hits` |
| Render target viewport as an inline MCP image | `render_optics_scene` |
| Discover installed material models and evaluated indices | `list_optics_materials` |
| Inspect compound solids and current selection tokens | `get_optics_solid_geometry` |
| Set or revise one wrapper's optical material | `set_optics_material` |

Use the [optics skill](../skill/freecad-mcp-optics/SKILL.md) for the procedure.
The native GUI is required. Geometry uses mm, wavelength nm and transparency
integral percent. Lenses require an explicit refractive index or a named material
reported by the target's catalog. Object creation
keeps the existing CAD shapes and creates native editable workbench wrappers.
The requested `name` is a label; subsequent calls use the actual returned object
identifier. New rays are off until explicitly traced. Ray labels must be unique
because classic workbench statistics are keyed by label.

## Independent materials on different solids

Create separate lens wrappers for independently specified materials. For solids
inside one compound, inspect `get_optics_solid_geometry`, identify the intended
parts using their world bounds/centres and provide the selected `object_name`,
`solid_name` and `reference_token` rows as `solid_references` when creating each
wrapper. `base_names` must match those source objects. Native synchronized
subshape binders isolate the selected solids while preserving the original
source geometry. Use this source-bound path for nested transformed parts; their
world placements are refreshed before tracing.

Material models are scoped to each optical wrapper. Set either a constant index
or an actual named Sellmeier model from `list_optics_materials`; record the
design/material requirement in `specification_source`. Readback includes the
installed coefficients, reference index at 580 nm, provenance and definition
freshness. Catalog evaluation reports the requested wavelength in nm; coefficient
units and unverified spectral validity remain explicit. Inspect source data and
operating conditions before relying on an optical design.

Geometry snapshots are stored in native shape properties alongside source links.
Paired source/snapshot comparison survives native save/reopen quantization and
tessellation without rounding away geometry changes. Changed source geometry
retires the assignment; inspect again and pass fresh `solid_references` to
`set_optics_material` with the explicit retained or revised material requirement.
Only unused helpers owned by the replaced binding are removed. A rigid source
move preserves the material assignment and requires new ray-tracing evidence.
Material setting changes also require an explicit retrace. The original source
geometry and other wrappers' materials are preserved.

[General CAD material cards](materials.md) and optical ray models are independent representations;
assign both when the task needs mechanical properties and optical behavior.
Older target bridges retain their supported optics commands; new material tools
are exposed per command only when the target advertises them. Unsupported new
options on the original creation tool are refused before forwarding the edit.

The adapter limits document objects, ray counts and requested ray/reflection
work, and pages result delivery. These limits do not bound geometric-intersection
runtime or the workbench's internal allocations. The installed tracer may catch
and print exceptions; the adapter observes its per-document ray workers during
recompute and refuses a completed-result claim when a trace failed.

Hit results carry a scene fingerprint; geometry, placements, labels and optical
or ray settings retire prior trace evidence. After reopening, retrace before
using hits. `render_optics_scene` returns bounded PNG bytes from the target as an inline
MCP image through the snapshot-permission boundary, without shared filesystem
access. Numerical hit positions and
rendered ray paths are complementary checks.

This adapter covers geometric optics with constant-index and installed Sellmeier
models. Diffraction, polarization,
other optical addons and physical validation require further work. Workbench
energy percentages do not constitute measured optical power.
