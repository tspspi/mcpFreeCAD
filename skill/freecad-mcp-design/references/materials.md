# Assign physical materials to solids

1. Establish the supplied material designation and state, property source,
   units and intended downstream use. Request missing required data. Keep
   optional unknown properties unspecified.
2. Inspect the document and owning object's solids. Preserve existing material
   cards and unrelated assignments. Call `list_cad_materials` and read supported
   property units before creating a card.
3. Create a native card with `create_cad_material`, explicit quantity strings
   and `specification_source`. Retain the returned material identifier. Read
   numeric quantities and units back; confirm the material definition is current.
4. Use `assign_cad_material` for one source object and its intended `SolidN`
   selections. Assign different cards to different solids when the design
   requires it. Omitted solid selection covers every solid in that object.
5. Read both global and source-scoped `get_cad_material_assignments`. Resolve
   conflicting assignments, changed geometry, broken links and unassigned
   required solids. Check actual topology after a Boolean or feature-tree edit;
   a previous solid index may identify different geometry.
6. Use explicit replacement only for the intended solid selections. Preserve
   other assignments. Use `update_cad_material` for provided property changes
   and compare definition digests before accepting earlier analysis evidence.
7. Save/reopen and recheck the native links, properties and selected geometry.
   Physical-material assignment survives rigid object placement. Source-shape
   changes require refreshed inspection and assignment evidence.
   New assignments retain native solid snapshots so source and snapshot share
   the FCStd serialization path. Review `binding_mode` and original fingerprint
   provenance. Reassign a retired legacy-digest selection explicitly; never
   relax geometric checks or round coordinates to hide a mismatch.
8. Configure downstream FEM or optical models with their dedicated procedures.
   Verify that they consumed the intended card and feature assignments. CAD
   property records alone do not configure an analysis or an optical material.

Use scalar isotropic elastic constants only for a suitable material model.
Anisotropy, nonlinear response, temperature dependence and optical dispersion
need their appropriate constitutive data. Colour or transparency cannot supply
physical properties. Never infer density, stiffness or an optical index from a
familiar material label.
