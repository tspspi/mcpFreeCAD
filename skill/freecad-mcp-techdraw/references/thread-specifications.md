# Specify threads from explicit design intent

## 1. Establish the requirement

Obtain the nominal metric designation, pitch, tolerance class, handedness,
internal/external role, thread extent and entry/start face from the design
requirements. Record the requirement's provenance. A smooth bore or cylinder
does not supply these specifications. Keep a measured drill diameter separate
from the nominal thread diameter.

Distinguish a finished thread requirement from smooth placeholder or tap-drill
geometry in the CAD model. Specify a separate governing pre-drill/minor diameter
only when approved requirements constrain it. A finished designation, pitch,
class and extent can leave drill selection to process planning. Preserve that
distinction in coordinate tables, feature inventories and completeness review.

The current semantic tool handles ordinary single-start ISO metric thread
annotations. Supply `designation` as `M` followed by nominal diameter, then
provide pitch, case-correct tolerance class and handedness separately. Explicit
pitch is retained in the label. Left-handed requirements receive their lead
indication. Check the actual designation and class against the governing thread
standard and the customer's dated specification; syntax checks do not verify
the standard's size series or tolerance tables.

## 2. Bind the actual selected features

1. Select a true-shape orthographic view or appropriate section. Inspect its
   complete circular edges through `get_techdraw_view_geometry` and retain the
   returned names and reference tokens.
2. For an internal thread represented by a drilled bore, select `tap_drill`.
   The measured drill diameter must be smaller than the explicitly specified
   nominal thread diameter. This is a geometric consistency check; confirm the
   actual drilling/tapping process separately.
3. Use `nominal_envelope` only when the selected circle represents the nominal
   thread envelope. Its measured diameter must match the specified nominal.
   External threads currently require this representation.
4. For repeated threads select each intended feature. The tool counts distinct
   equal-sized circles and rejects arcs, cosmetic circles and duplicated centres.
   The count covers the selected population; check the rest of the source model
   for additional required features.

## 3. Establish thread extent

1. For a through internal thread, obtain explicit through-thread intent and
   inspect the source solid and section. The projected circles alone establish
   no termination direction.
2. For a blind internal thread, provide the required full thread depth and a
   controlling measured available-depth dimension on the same part. The latter
   must follow the full thread axis in a side/section view. Keep full thread
   depth, drill depth and drill-point/runout allowance distinct.
3. For an external thread, provide its specified axial thread length and a
   measured available-length dimension. The tool rejects a requirement longer
   than that bound. Identify the start face and inspect shoulders, relief and
   runout requirements separately.
4. Create `create_techdraw_thread_callout` with the explicit requirement,
   inspected references and entry/start face. The result is a native text
   annotation with semantic metadata and native links to the source view and
   optional available-depth dimension. Its position uses absolute sheet mm.
   A measured diameter remains a measured diameter throughout this operation.

## 4. Review the annotation and conventional representation

Attach an appropriate source-linked leader through the available leader tools,
or establish an equally unambiguous drawing association. Inspect the label,
arrow endpoint, extension lines and nearby features through MCP image feedback.
For a visible ordinary thread end, use `create_techdraw_thread_endview` after
creating and checking the semantic callout. Supply the approved crest diameter,
root diameter and their requirement provenance explicitly. An internal thread
uses its approved minor/crest full circle and nominal major/root arc; an
external thread uses its nominal major/crest full circle and approved minor/root
arc. A tap-drill model requires explicit engineering approval before its bore
circle can stand for the thread crest. Check the actual thread diameters against
the governing specification; the tool performs no thread-table lookup.

The supported native representation retains the projected thick full crest
circle and adds a continuous thin 270-degree root arc, open in the upper-right
quadrant. The thin width defaults to half the current visible view line width. Choose
a thick/thin pair approximately 2:1, and increase view scale
until the radial gap on paper reaches both twice the thick-line width and
0.7 mm. The tool rejects insufficient spacing, concentric contours needing
chamfer/root suppression, hidden geometry, per-edge format overrides and
section/axonometric or rotated views. Use a suitable separate orthographic detail when
these limits prevent a clear end representation. Side views, thread limits,
runout, hidden threads and assembled thread priority require separate treatment
and review against the controlled drawing standard.

Run `get_techdraw_thread_endview` to verify native arcs, diameters, line widths,
scale and their semantic source binding. Repeat after saving/reopening. Inspect
the exported upper-right gap and crest/root line distinction through MCP image
feedback; source-linked metadata alone cannot establish sheet readability.

Run `get_techdraw_thread_callout`, the mandatory page checker and rendered-image
review. Resolve stale references, changed counts, modified text, wrong projection
frames or changed depth bindings before delivery. Recreate a retired semantic
callout from fresh inspection and approved requirements. Repeat the checks after
saving/reopening and inspect the exported sheet.

[ISO 6410-1](https://www.iso.org/standard/12750.html) covers conventional thread
representation and designation; [ISO 965-1](https://www.iso.org/standard/87889.html)
covers the metric tolerance system. Consult the applicable controlled texts for
the actual job. The current tool checks selected geometry, syntax, links,
explicit requirement retention and supported depth/length bounds. It does not
certify thread manufacture, tolerance limits or complete standards conformance.
