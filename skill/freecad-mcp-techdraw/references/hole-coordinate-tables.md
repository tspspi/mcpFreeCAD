# Measured hole coordinate tables

Use a coordinate table when workshop readers need many hole locations from a
common origin. Keep the table, visible hole identifiers and coordinate axes on
the same sheet as the inspected orthographic view.

1. Establish the intended coordinate scheme from the design requirement. Choose
   the physical corner or circular-feature center that defines the origin and
   explain it in `origin_description` and `specification_source`. Confirm that
   the intended X and Y directions agree with the view's rightward and upward
   directions. Choose another view when the required scheme differs.
2. Inspect the projected edges and vertices with
   `get_techdraw_view_geometry`. Select an actual inspected vertex or the center
   of a complete physical circle for `origin_reference`. Cosmetic geometry
   cannot establish measured coordinates.
3. Select each required complete circle explicitly. Use one entry per distinct
   hole center; mixed diameters are supported. Assign unique identifiers such
   as `H1`, `H2` and `H3`. The identifier `O` belongs to the origin.
4. Choose printed-mm `label_offset_mm` values for each identifier, measured
   from its projected center on the sheet. Leave clear space beyond the hole
   circumference and the identifier text. Plan the leaders so that they avoid
   other holes, dimensions and extension lines.
5. Call `create_techdraw_hole_table` with the inspected origin and hole tokens,
   `coordinate_axes="view_x_right_y_up"`, provenance, precision and the table's
   absolute sheet position. Select a sheet large enough for the complete table.
   One table per source view keeps the identifiers unambiguous. The native
   spreadsheet and drawing view persist with their source and label links.
6. Read `get_techdraw_hole_table`. Check every signed X/Y value and diameter
   against the intended source features. Values use unscaled model-view mm;
   changing drawing scale never multiplies a manufacturing coordinate. Decimal
   rounding affects displayed cells; the returned measured values retain their
   measurement precision. The DIN/ISO profile uses decimal commas.
   Increase precision if a positive diameter would display as zero or distinct
   selected positions would collapse to the same displayed coordinate pair.
   Projected measurement snapshots allow an explicit 0.000000001 mm numerical
   difference on restore, at least 1000 times below the finest supported display
   increment. Native layout, identifiers and cell text keep their separate
   strict snapshot checks. Review the tolerance field returned by the tool.
7. Run the mandatory page conformance check. Render the page through MCP and
   inspect the actual image: locate the origin circle and O/X/Y labels, follow
   each identifier's leader to its intended hole, compare identifiers with the
   table rows, and confirm legible cells and clear space around the table,
   dimensions and title block. Correct collisions and regenerate/recheck.
8. Disable ViewFrames, save, reopen, rerun table and page checks, then inspect
   the exported delivery image. Changes to source geometry, origin, view frame,
   cells, labels or leaders retire the validated table snapshot; recreate it
   from fresh inspected references.
   Use MCP `open_document` to preserve off-grid label positions during native
   restoration. Review labels already moved by another opening/editing path;
   retain stale findings until the layout is explicitly corrected.

For example, one `holes` entry has this shape:

```json
{
  "reference": {"name": "Edge4", "reference_token": "<inspected token>"},
  "identifier": "H1",
  "label_offset_mm": [-22, -18]
}
```

ISO 129-1, clauses 5.4.2 and 8.5.1, cover origin indication and Cartesian
coordinate presentation, including coordinate tables, reference identifiers,
leaders and negative directions. The origin circle follows the Annex A
proportion for its lettering height. Use the licensed standard when reviewing
the full drawing. An indicated coordinate origin supplies no GPS datum-system
certification. Specify the actual datum scheme, coordinate/size tolerances,
fits, hole depths and termination, threads, and any geometrical requirements
separately. Verify selection completeness against the model and manufacturing
requirements; a selected-circle table cannot certify that every required hole
has been included. ANSI/ASME requests still require review against the
applicable requested standards.
