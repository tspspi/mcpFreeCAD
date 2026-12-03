# Review dimension specifications and presentation

Apply this procedure after creating measured dimensions and before the final
scripted and MCP image review. Establish the drawing's governing standard family
and edition first. Use customer requirements where supplied. Keep an unsupported
specification or an unanswered engineering question visible in the delivery.

## 1. Assign each dimension its purpose

1. Use a controlling dimension for a requirement needed to manufacture or
   inspect the finished feature. Obtain its tolerance or applicable general
   specification from the approved design requirements.
2. Use an auxiliary dimension for information repeated for the reader's
   convenience. Keep the geometric measurement and enclose its value in
   parentheses; a property indicator may remain outside, as in an auxiliary
   radius. Recheck that it follows from the governing
   specifications. Its purpose does not create an additional manufacturing
   tolerance requirement.
3. Use a theoretically exact dimension only when the design's geometrical
   specification needs that exact nominal relationship. Use the native
   rectangular frame. Establish its associated geometrical tolerance, datum
   scheme and interpretation; a frame alone does not supply these requirements.
4. Reconcile individual limit deviations with the chosen purpose. Remove limits
   from theoretically exact dimensions. For auxiliary dimensions follow the
   recommendation to omit individual and general tolerances; seek an explicit
   engineering review for a departure. The creation tools require zero
   deviations for both roles. Keep numeric deviations ordered from lower to
   upper and verify their signs and decimal alignment in the export.

For ISO drawings, these distinctions follow ISO 129-1:2018 clauses 4.1.1,
4.1.4, 4.1.5, 4.1.7, 7.3.3, 7.12 and 7.13. Consult the applicable controlled edition and amendments
for the actual job. ASME drawings require the corresponding ASME interpretation.

## 2. Establish one governing specification per feature relationship

1. Inspect the references of repeated-looking dimensions. Two equal numbers can
   describe different features. Match the geometry and the measurement being
   specified before deciding that a repetition exists.
2. Keep one governing dimension for the same nominal relationship. Review a
   repeated radius/diameter on the same circular feature and repeated distances
   using reversed endpoint selections.
3. If an intentional repetition assists the reader, identify it as auxiliary
   after confirming the governing specification. Do not remove a requirement
   merely to clear a warning.
4. Compare all views and sections for repeated control and conflicting limits.
   Inspect closed chains explicitly: avoid adding both every segment and the
   total as independent controlling requirements without a justified scheme.

The checker identifies bounded exact projected-reference repetitions. It does
not resolve common 3D features across different views or certify closure of
dimension chains. Perform that review against the feature checklist and source
model. ISO 129-1:2018 clause 4.1.1 provides the presentation basis.

## 3. Preserve the feature meaning in the label

1. Verify that a diameter has its diameter indicator and a radius its radius
   indicator. On an ISO sheet, place the indicator directly before the measured
   value. Preserve it when changing precision or adding auxiliary parentheses.
2. For a repeated feature indication, use the actual inspected count, the
   multiplication sign and the dimensional indication. For example, a count
   and a measured diameter can describe equal-sized holes; location and
   depth/termination still need their own coverage.
3. Inspect the rendered symbols, units and numeric conversions. Confirm that a
   font substitution has not changed their meaning and that the actual value
   remains tied to geometry.
4. Read `value_unit` or `raw_value_unit` as the measurement's canonical unit:
   linear values use mm and angular values use degrees. Compare
   `requested_presentation_unit` and the page's declared units with
   `native_unit_context` and `native_formatted_value`. Native rendering can
   convert a raw-mm value into inches or another unit. A missing requested unit
   on an imported object leaves its presentation intent undeclared; establish
   the intended units from the drawing requirements before judging it.
5. Create typed measured dimensions with verified native presentation. Resolve
   a known unit conflict before adding dimensions; the adapter cannot override
   the target's per-object units. For a legacy target whose presentation is
   unknown, use `allow_unverified_presentation=true` only for a workflow that
   permits unverified legacy presentation. Retain the unverified status and inspect
   each exported value. This option never bypasses a known conflict and supplies
   no verified unit presentation for GPS attachments or drawing approval.
6. Recheck native unit context after saving/reopening and after changing target
   settings. On a value-dependent formatter, inspect each actual measurement;
   a schema's default unit alone cannot establish the printed unit for every
   magnitude. Preserve the measured numeric placeholder and needed precision.
   Compare the actual MCP image/export with the requested units and decimal
   marker. Follow the [decimal presentation procedure](drawing-rules.md)
   when the native renderer conflicts with the required marker.
   If `native_formatted_value.available` is false, read its reason and resolve
   unsupported or excessive numeric formatting before relying on that readback.
   Preserve the measured placeholder and inspect the actual exported label.
7. Run `check_techdraw_conformance` and inspect
   `standard_review.native_unit_review` and `native_unit_review_complete`.
   A conflict against a declared dimension or sheet unit is an error to resolve.
   Undeclared imported presentation needs a decision about the intended units;
   a different native unit alone does not establish a false mm declaration.
   Missing legacy context or an unverified formatter leaves review coverage
   incomplete. Keep that limit visible even when other scripted checks pass.

ISO presentation guidance here is based on ISO 129-1:2018 clauses 4.1.2 and 5.2.
Keep the drawings' explicit standard requirements separate from unsupported
extensions or template defaults.

## 4. Verify true-size information and presentation together

1. Use pictorial views to help explain the shape. Inspect whether a requested
   dimension measures projected geometry or true source geometry. A projected
   distance on an isometric view is foreshortened.
2. Give each manufacturing feature a suitable true-shape orthographic view or
   section for its controlling dimensions. An auxiliary pictorial indication
   also needs a clear and correct interpretation.
3. Run `check_techdraw_conformance` and read its standard-review coverage and
   skipped dimensions. Resolve role conflicts, invalid units or limits and
   repeated-reference findings against the actual design intent.
4. Render through MCP and inspect the whole sheet and small details. Check
   property indicators, parentheses, frames, decimal presentation, deviation
   signs, extension lines, leaders and title-block clearance. Recheck after
   corrections and after saving/reopening.

The new checks inspect specification metadata and supported reference identities.
They complement numerical geometry and rendered layout checks. A clean result
does not establish complete DIN/ISO or ASME conformance or manufacturing approval.
