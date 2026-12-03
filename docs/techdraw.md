# TechDraw drawing workflow

Create source-linked sheets from existing models, retaining measured geometry
and providing images directly to an MCP client. Use the
[TechDraw skill](../skill/freecad-mcp-techdraw/SKILL.md) for the full procedure.

## Measurements and their purpose

`create_techdraw_dimension` supports Distance, DistanceX, DistanceY, Radius,
Diameter, Angle and Angle3Pt. Inspect the view's geometry first and pass its
selection names and current reference tokens. Dimension positions use sheet
millimetres relative to their parent view; view and annotation positions use
absolute sheet millimetres.

Set `dimension_role` to `controlling`, `auxiliary` or `theoretically_exact`.
Auxiliary values remain measured and are parenthesized. Theoretically exact
values use FreeCAD's native rectangular frame. The latter roles require zero
individual deviations in this tool surface. Their interpretation and associated
specifications still come from the approved drawing requirements.

Use `update_techdraw_dimension` for position, precision, role, font, style or
signed limit changes. Use `update_techdraw_annotation` to correct a note or
caption without recreating the page. Omitted fields retain their current values.

Compare `raw_value_unit` and `requested_presentation_unit` with
`native_unit_context` and `native_formatted_value`. FreeCAD can display units
different from its internal millimetres and degrees. The checker reports
conflicts with declared units and marks unknown formatter coverage for review.
Creation rejects known conflicts. Legacy targets with unknown formatting can
use `allow_unverified_presentation=true` when the drawing procedure permits
it. Verify the printed units and decimal marker in the actual export.

## Printed visible line widths

Pass `line_width_mm` to `create_techdraw_view` or `update_techdraw_view` to set
the projected part, section or detail view's visible outline weight. Read the
applied value in `get_techdraw_page`. The value is a printed sheet width in
millimetres, independent of model/view scale. Per-edge overrides, hidden lines,
cosmetic geometry, dimensions and leaders retain their separate styles; review
their line groups together in the export.

## Section hatching

List the target's installed patterns in `list_techdraw_presets.section_hatch_patterns`.
Use `create_techdraw_section_view` or `update_techdraw_view` to set the section's
cut-surface display, pattern, scale, rotation and color. PAT hatching also
supports an explicit paper line width. Read `section_hatching` after reopening
and inspect the exported sheet for clipping, clear voids and legible strokes.

## Repeated holes and depth

`create_techdraw_hole_callout` accepts 1..64 distinct inspected full circles
with equal diameters. It creates a measured diameter dimension and a quantity
prefix using the multiplication symbol. The quantity covers the selected
circles; a source-feature inventory still needs to establish the intended set.

`termination="through"` requires `specification_source` identifying the design
requirement. `termination="blind"` additionally requires
`depth_dimension_name`, a positive controlling measured linear dimension of the
same source part. Its side/section view must expose the full bore axis, and its
measurement witnesses must follow that axis. Readback repeats this check and
reports `depth_axis_verified`. Inspect the section to establish the actual entry
face, bore bottom and termination; an axial dimension can still bound a
different feature of the same part.
A projected circle cannot verify through termination or supply a thread class.

Read `get_techdraw_hole_callout` and run the page checker after changes. Changed
member geometry, measured depth or formatter text invalidates the callout.
Regenerate it from fresh references. Generic edits can adjust its placement,
font, style and limits; changes to its format or role require regeneration.

## Measured hole coordinate tables

`create_techdraw_hole_table` creates a native spreadsheet-backed table with
visible identifiers, leaders and an indicated origin/positive axes. Select an
inspected physical vertex or circle center as origin, identify each intended
circle, and explicitly choose the view's rightward X and upward Y directions.
Mixed diameters are supported. Coordinates use unscaled model-view millimetres.
Specify the coordinate-system provenance and each identifier's printed label
offset; review the resulting sheet layout.

`get_techdraw_hole_table` rechecks selected geometry, origin, view frame, native
cells, labels, leaders, links and appearance. It also checks current table/origin
fonts and rejects display precision that loses a positive diameter or collapses
distinct selected positions. The page report includes `hole_tables`. Recreate
stale tables from fresh inspection and repeat saved/reopened image review.
The table covers explicitly selected circles; datum schemes, tolerances,
termination and complete feature coverage require their own review.

## Explicit thread requirements

`create_techdraw_thread_callout` binds a native annotation to explicitly selected
circles and approved thread intent. Provide nominal metric designation, pitch,
class, handedness, extent, entry face and `specification_source`. A drilled bore
cannot supply a thread designation. Blind/specified-length requirements also
need a measured same-part available-depth dimension along the full thread axis.

For supported visible, unrotated end views, `create_techdraw_thread_endview`
adds native continuous thin 270-degree root arcs. Supply approved crest/root
diameters and their provenance. The source full circle must already represent
the crest; the tool checks the view's visible line width and printed radial gap.
Use the view's `line_width_mm` control to establish the required line group.
`get_techdraw_thread_endview` verifies the actual persisted native line number,
arc geometry and source binding after save/reopen. The whole-page report returns
`thread_endviews` separately from semantic thread requirements. Section/side
representations, hidden threads, chamfers, runout and thread-series/tolerance
tables remain explicit review requirements beyond this end-view subset.

## Datum features and geometrical specifications

`create_techdraw_datum` binds a datum identifier to a real source `FaceN`, a
current inspected projected edge and explicit engineering provenance. For a
planar datum, `anchor_mm` lies on that projected edge. A cylindrical datum
requires its measured diameter dimension and an explicit sheet attachment point
on the proper size-dimension reference/extension line. The native embedded SVG
contains the identifier box, connecting line and datum triangle. Use
`get_techdraw_dimension_attachment_geometry` and
`create_techdraw_dimension_attachment` to establish and verify the continuation
of the measured diameter for a cylindrical datum or derived-axis frame.

`create_techdraw_geometric_tolerance` supports a constrained DIN/ISO subset of
form, orientation, location, profile and radial runout indications. The tool
validates characteristic, surface/axis scope, zone shape and ordered existing
datum references. Derived axes require an associated measured diameter;
position/angularity also require measured theoretically exact support. Positive
tolerance-zone widths remain explicit requirements rather than measurements.

Source faces, projected selections, datum objects and supporting dimensions
retain native document links and checked snapshots. `get_techdraw_specification`
detects changed geometry, broken links and altered SVG/scale/placement. Supplied
nominal orientation relations are checked where supported. Feature identification,
datum association, complete location coverage and actual inspection requirements
still need engineering and visual review. Unsupported modifiers, compound/common
datums, datum targets, ASME interpretation and specialist frames are refused.

## Source-linked leaders

Use `create_techdraw_leader` with an inspected edge/vertex reference, an on-feature
unscaled `anchor_mm`, and subsequent absolute-sheet `waypoints_mm`. Associate an
annotation or symbol through `target_name`; retain the returned actual native
leader name. A surface tolerance frame requires a visible checked leader
on the selected source feature meeting a frame side midpoint. Thread leaders must identify a selected member.
Annotation text connections still require image inspection.

`get_techdraw_leader` and whole-sheet checks detect changed source geometry, view
transforms, routes and target placement. Regenerate stale snapshots. Native datum
symbols already include their triangle/connection and do not accept a generic
arrow leader as a substitute.

## Review and delivery

Open saved drawings with `open_document` and use the TechDraw inspection and
export tools. These paths temporarily suppress the interactive snap grid while
native drawing items are restored or prepared, preserving saved off-grid
positions and restoring the previous preference afterward. A drawing whose
labels have already moved still needs explicit layout review and correction;
its stale snapshots remain reported.

Run `check_techdraw_conformance` and examine `measurement_checks`,
`standard_review`, geometry coverage, hole/thread-callout findings,
`geometrical_specifications`, `leaders` and rendered-text
coverage. Standardized review flags duplicated controlling references,
role/frame/limit inconsistencies, unit mismatches, ISO property/repetition
presentation and foreshortened projected dimensions.

The SVG review compares transformed text quadrilaterals with bounded straight,
conic and Bézier centre lines. It reports unresolved cases and work limits.
Text outlines, stroke widths, cross-view equivalence, complete feature coverage
and complete standards conformity remain separate reviews.

Call `render_techdraw_page` for the whole sheet and for close inspection with
`region_mm=[x,y,width,height]`. The region uses sheet millimetres from the
bottom-left and must fit inside the sheet. PNG bytes return as MCP image content;
the client needs no access to the FreeCAD host filesystem.

Disable editing frames, save/reopen and recheck the measurements and appearance.
Export SVG/PDF with `export_techdraw_drawing` and verify their byte lengths and
digests. Apply the relevant DIN/ISO or explicitly requested ANSI/ASME procedure
and record unresolved engineering requirements before handing over a drawing.
