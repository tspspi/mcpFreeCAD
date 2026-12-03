# Add datums and geometrical specifications

Use the typed specification tools when the drawing requires approved datum or
geometrical-tolerance information. Establish the exact design intent and the
governing standard edition before adding a symbol. Keep unknown specifications
open and request the missing engineering decision.

## 1. Identify the actual feature

1. Inspect the finished part and select the source face explicitly. Record its
   object name and `FaceN` identifier. Decide whether the specification controls
   that integral surface or a derived cylinder axis.
2. Select an appropriate true-shape orthographic or section view. Inspect its
   projected edges and retain the current `name` and `reference_token`.
3. Confirm visually that this projected selection belongs to the intended
   source face. The tools bind both representations and check their geometry
   for changes; a projected edge alone can be shared by several source faces.
4. For a derived axis or a cylindrical datum feature of size, create and inspect
   the measured diameter dimension first. Pass that dimension's name. Confirm
   that it measures the intended cylinder and that the drawing identifies the
   axis through the correct size-dimension association.

## 2. Establish datum features

1. Use `create_techdraw_datum` for an explicitly selected complete planar or
   cylindrical source face. Supply the approved datum identifier and a short
   `specification_source` identifying the requirement.
2. For a planar surface datum, give `anchor_mm` on the inspected projected edge
   in unscaled view coordinates. Place the identifier box with absolute sheet
   `x_mm` and `y_mm`. The native symbol includes a box, connecting line and datum
   triangle with its tip at the selected projected feature.
3. For a cylindrical datum, supply its measured diameter dimension and an
   explicit sheet `attachment_point_mm` on a checked diameter-line continuation.
   First inspect `get_techdraw_dimension_attachment_geometry` and retain its
   document/page context and `reference_token`. Choose one outward ray and a
   point 1..100 printed mm beyond its diameter arrow. Create the datum with that
   attachment point, then call `create_techdraw_dimension_attachment` for the
   returned datum name and the same point, without extra leader waypoints.
   Inspect the native continuation meeting the existing datum triangle.
4. Reuse an existing datum object in tolerance frames. Supply ordered datum
   object names, with primary first, then secondary and tertiary where needed.
   Verify the actual constraint scheme and the inspection setup. The current
   tools support individual planar or cylindrical datums on the same part.

The API supports identifiers of one to three capital letters. This length limit
is an implementation boundary. ISO 5459:2011 clause 7.2.2 recommends avoiding
I, O, Q and X because they can be misread; the API enforces that recommendation.
The clause also permits a defined unambiguous coding system when appropriate.
Common datums, datum targets, material-boundary
modifiers and assembly datum systems require additional support. Review the
applicable ISO 5459 edition: this implementation's datum procedure is grounded in
ISO 5459:2011 clauses 7.2 and 7.4.2.1, and its limited scope does not establish
compliance with every edition or application.

## 3. Add a constrained tolerance frame

1. Use `create_techdraw_geometric_tolerance` with the approved characteristic,
   positive zone width in millimetres, source face, inspected projected edge and
   explicit `specification_source`.
2. Choose the supported feature scope and zone combination. Examples include
   planar surface flatness with `parallel_planes`, cylindrical-surface roundness
   with `concentric_circles`, and derived-axis perpendicularity to a planar
   datum with a `cylindrical` zone. The latter uses a diameter indication before
   the zone width.
3. Give form requirements their appropriate datum-free definition. For
   orientation/location/runout requirements, supply the required existing datum
   objects in the intended order. The API rejects combinations outside its
   supported subset.
4. Supply measured theoretically exact dimensions for position and angularity
   support. Check that they establish the actual required nominal relationships
   of this feature. Their mere presence does not prove complete location or
   orientation coverage.
5. Select sufficient precision to retain the specified tolerance width. The
   tool rejects silent rounding to zero or to a different requirement.
6. For a surface specification, attach a source-linked leader to the returned
   `leader_attachment_mm` at the frame side midpoint. Confirm that its endpoint
   identifies the intended integral surface. An edge-on view can make a planar
   surface association clearer; a face-on shared silhouette needs careful
   feature review. Read `surface_feature_attachment` afterward: the surface
   frame remains incomplete until a checked visible arrow establishes that
   association. A hidden frame, source view or leader cannot supply it.
7. For a derived axis, inspect the controlling diameter through
   `get_techdraw_dimension_attachment_geometry`. Choose an outward continuation
   point and call `create_techdraw_dimension_attachment` with its current token,
   frame target and explicit sheet `waypoints_mm`. Finish at a frame side
   midpoint from outside, horizontally for at least 3 mm. This final approach
   is a conservative layout requirement of the helper. Ordinary source-outline
   leaders are refused for derived-axis targets.

Frame/datum creation can report pending attachment errors while the symbol is
being built. Complete the association before delivery. Read
`get_techdraw_dimension_attachment` and the specification's
`size_dimension_attachment` evidence afterward. A missing, stale or duplicate
association remains an error; referenced cylindrical datums need their own
checked size association too. Moving, hiding, reparenting or restyling the size
dimension requires fresh inspection and attachment regeneration. The current
helper supports visible controlling diameters with a simple measured format,
normal extent and unrotated plain orthographic views.

The common frame subset is grounded in ISO 1101:2017 clauses 6, 7, 8 and the
relevant characteristic definitions in clause 17. It excludes compound or
composite frames, unequal zones, projected zones, material modifiers, datum
targets, all-around/all-over indications and other specialist interpretation.
ASME frames require separate interpretation support and are refused by these
DIN/ISO tools.

## 4. Validate and inspect the saved drawing

1. Run `get_techdraw_specification` and the mandatory whole-sheet conformance
   checker. Resolve stale face geometry, broken links, changed diameter/TED
   measurements, datum systems and altered SVG/scale/placement.
   For supported orientation cases, inspect the source-face normals/axes against
   the stated nominal orientation. This is a geometric consistency check of the
   nominal model; it does not measure manufactured angular deviations.
2. Render through MCP and inspect the actual symbols and their attachment to
   the intended surfaces or derived features. Check letter/zone readability,
   the datum triangle, frame compartments, reference lines and space around
   nearby dimensions.
3. After moving a source view or changing geometry, re-inspect and regenerate
   affected specifications and leaders. These source-linked specifications are
   checked snapshots rather than automatic datum-association solvers.
4. Save, reopen, recheck and export. The native document embeds the original
   symbol SVG; source-face and semantic references remain in native properties.
   Read `lettering.current_font_metrics_verified` and `cap_height_mm`. A moved
   document requires its original font and matching physical capital height.
   Resolve missing/substituted fonts or regenerate affected symbols with an
   approved available font, then inspect the export again.
5. Report remaining engineering and inspection requirements. These tools
   express and validate a limited specification representation. They do not
   measure manufactured deviations or approve a manufacturing process.
