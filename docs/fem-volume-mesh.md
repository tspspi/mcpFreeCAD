# FEM volume meshes

Generate a solver-ready tetrahedral mesh directly from a FreeCAD solid with `generate_fem_volume_mesh`. The bridge snapshots the selected object and runs the mesher in an isolated FreeCADCmd process. Leave FreeCADCmd from the same OCCT build on the bridge host's PATH. The tool writes artifacts to the caller's object library and requires library write permission. Mesh generation currently uses a POSIX worker.

## Choose a solid and mesh size

The sweep mesher handles straight normal extrusions with planar end caps and unsplit side faces. Select a solid or a stack of up to 32 solid regions with the same cross-section. Bounded Delaunay recovery handles some small single solids with varying-section concavity, planar enclosed cavities, or curved blind pockets. It preserves CAD face groups and accepts default sizing and strict edge bounds. For non-swept planar solids with a global, face or layer target, the mesher tries the partitioned path.

A single-face full revolution of a closed planar profile about an external axis can use a periodic sweep. The mesher samples the profile once and bounds the angular chord error and spacing at the largest sampled radius. The first and last sectors share their corner and quadratic edge nodes. The mesh preserves the CAD face as one boundary group. `layer_size` sets the angular chord spacing, and `local_sizes` can tighten the exterior face target.

Coaxial filled cylindrical solids with planar end disks and annular steps use a structured axial sweep when their complete CAD profile is recognized. Nested concentric section triangulations share every inner disk at a radius transition; the extra annulus remains an exterior boundary group. The angular sampling is bounded by the CAD deflection and requested size. Axial layers follow the original shoulders and preserve exact mirrored connectivity for symmetric profiles. Both tetrahedral orders, rotated axes and strict edge bounds are supported. Local targets conservatively tighten the shared section and axial spacing globally in this path, rather than creating hanging nodes. The receipt identifies `stepped_axial_sweep`, its sector/ring/layer counts and the measured CAD volume error.

The Delaunay mesher uses packed face keys and owners during point insertion. Before recovering CAD constraints, it checks that its cells fill a closed, convex hull of all sampled points. For shallow geometry, it can enlarge its temporary enclosing tetrahedron and retry within the same predicate budget. If the reference triangulation cannot recover the input or reaches its work or scratch limits, the worker can try CAD partitioning under the original request limits. The mesh source records why the Delaunay attempt stopped.

The Delaunay mesher can recover a sampled CAD edge by replacing the two tetrahedra on either side of the interior triangle it crosses. It can also reconnect rings of three to six tetrahedra around an interior edge to recover sampled CAD edges and triangles. These swaps preserve the existing CAD tessellation, protected constraints, and the oriented boundary of the affected cells.

Coplanar recovery indexes ambient triangles with packed integer keys and stores the opposite corners of the adjacent tetrahedra in packed values. It searches only the face ranges for nodes in the current patch when exchanging diagonals. The replacement must preserve the patch outline, orientation, area, and CAD face group.

The constraint scan tracks sampled triangles by packed index and checks edges only on the triangles that are still missing. A recovered triangle already establishes that all three of its edges are present.

If a missing CAD edge crosses an unprotected interior triangle, the mesher can split both owners at the intersection and subdivide the edge consistently across its CAD patches. It can also split the full tetrahedron ring around an unprotected edge that crosses a missing CAD triangle. The source record reports these operations as `crossing_face_splits` and `crossing_edge_splits`, respectively. The worker allows up to six local splits and up to two full rebuilds for edge bisection or facet-centroid insertion. Both consume any lower configured refinement limit. The mesher verifies the complete CAD boundary again before classifying cells through packed face adjacency.

The radial mesher handles star-shaped curved solids and enclosures with one cavity when a common interior point can see both shells. It preserves the sampled CAD face patches and shares their seam nodes across radial layers. For a multi-patch cavity, the mesher splits radial sectors to align the CAD patch boundaries on both shells. Star-shaped solids can have re-entrant features when a single interior point can see the entire shell.

When edge sizing refines a multi-face star-shaped solid or a partitioned solid, new corner nodes follow the trimmed CAD faces. Nodes shared by different CAD face groups follow their common CAD edge, including where a partition cut meets a curved wall. If refinement removes a fragment's radial center, the partitioner can split that fragment and retry within the cut and mesh budgets. Element faces stay planar, and quadratic midside nodes stay on their straight edges.

The partitioned radial path handles some solids without a single radial center, including a torus and a box with two disjoint spherical cavities. It uses planar CAD cuts to find fragments with individual radial centers and shares the cut triangulation and quadratic edge nodes between adjacent fragments. You can set `size`, `layer_size`, and `local_sizes` for this path. Face refinement propagates across shared edges, and each fragment can have its own number of interior layers. Without strict edge bounds, the mesher searches for improved fan centers in fragments that use one radial layer. Candidate centers must preserve the requested layer spacing and remain inside the CAD fragment. With default sizing, a bounded pass also reconnects cells around interior edges where doing so improves the worst cells locally and preserves all fragment boundary triangles. When the request budgets allow, this pass can use up to 5% more cells than the original fans. Inspect the reported element quality, particularly near cuts and small features. The number of cuts and fragments is bounded, so other solids may still require broader facet recovery.

Partition cuts follow the part placement. A torus uses planes through its geometric axis, with the number of cuts determined by its radii. A toroidal bend with two radial planar caps uses finite sheets across its actual angular span. Eligible bends of half a turn or more go directly to the partitioner because the inner wall excludes a common radial center. For an imported cavity housing with its rotation baked into the geometry, the mesher uses orthogonal exterior walls when they define a frame and can otherwise use the exterior principal axes. Boundary group tags follow the original faces through the CAD split, and the reported cut planes use document coordinates.

When the CAD volume integral changes after splitting a trimmed spline, the worker verifies coverage using the split history. Each exterior mesh patch must map to exactly one original CAD face, the fragment centers must lie in the original solid, and the oriented interface triangles must cancel. The sampled exterior and tetrahedral volumes still have to pass their usual checks.

On a nonradial solid with one shell, the partitioner can extend planar boundary faces across the solid. It prefers planes shared by several faces, such as the ends of repeating slots. For repeated rounded slot ends, it can start with planes just inside the crowns of the original concave cylindrical faces. It combines split faces on the same cylinder before finding the crown direction and uses planar cuts for later refinement. A B-spline patch qualifies as planar when its control points are coplanar within the CAD tolerance. If a rounded-end plan fails, the worker can retry with the ordinary boundary-plane plan and then part-axis cuts.

For staggered cavities, the mesher can first divide groups of up to eight cavities along gaps in their projected bounds. It tries the part frame first, then up to six frames aligned to lines between cavity centers if the projections overlap in all three axes. The cuts through each cavity end at the group separators. Their reported corner coordinates describe the finite sheets, and FreeCAD meshes the intersections together so the adjoining fragments share their interface triangles. The mesh still has to fit the requested element, node and memory budgets.

When those frames give no separating gap, the partitioner can cut across several cavity projections. It starts at the dominant cavity, using its planar caps when they cover most of its surface area or planes through its center otherwise. If the cavity's principal axes substantially tighten its projected bounds, the cuts use that frame and scope checks use tight CAD bounds on the trimmed fragments. Any cavity that remains enclosed is cut within its current region. The same CAD volume and shared-interface checks apply, and the worker reports a geometry error if it exhausts the partition budget.

If a part has both a re-entrant exterior and an enclosed cavity, the cavity-centered plan can produce too many fragments. The worker can retry with cuts through the re-entrant exterior first. It extends an exterior planar boundary or uses the crown levels of repeated rounded features, then opens the cavities using sheets confined to the affected regions. This preserves the enclosed obstacle wall as a CAD boundary group in a Boolean-cut simulation domain.

Call `generate_fem_volume_mesh` with these inputs.

| Input | Meaning |
| --- | --- |
| `object_name` | Internal FreeCAD object name in the active or selected `document_name`. |
| `order` | 1 for tet4 or 2 for tet10. Both orders use straight-sided tetrahedral geometry. |
| `deflection` | OCCT cap tessellation setting in mm. It controls how the worker samples curved CAD boundaries. |
| `size` | Optional target edge length on the cross-section in mm. |
| `layer_size` | Target spacing along a sweep, or initial radial layer thickness next to a curved boundary, in mm. |
| `local_sizes` | Optional edge targets on side faces or saved analysis regions, such as `{"bore_wall": 0.4}`. Raw CAD names such as `Face7` or `Solid1/Face7` are also accepted. In the radial mesher, the curved face size sets the tangential target and the near-wall layer target when there is no explicit `layer_size`. |
| `min_size`, `max_size` | Optional lower and upper bounds in mm for every tetrahedron corner-to-corner edge, including swept diagonals. Both tet4 and tet10 use the six full edges. |
| `material_region` | Name of the mesh region used for later solver material assignment on a single solid. |
| `material_regions` | Optional mapping from solid identifiers to material region names, such as `{"Solid1": "Aluminium", "Solid2": "Copper"}`. Unspecified regions in a stack use their solid identifiers. |
| `formats` | Native ZIP mesh and CalculiX INP include. By default the tool returns both. |
| `max_nodes`, `max_elements`, `max_memory_mib` | Limits for packed mesh data and meshing scratch space. |

Start with a coarse mesh and inspect the reported CAD and mesh volumes, minimum Jacobian, and minimum tetrahedron mean ratio. A mean ratio near one describes a regular tetrahedron. Smaller values indicate stretched or distorted elements. For a solver study, verify the quantity of interest at multiple resolutions. Refining straight element edges reduces element size. A smaller CAD deflection can be needed to improve the representation of curves.

The upper bound can refine the cross-section and increase the layer count. If CAD features or subdivision produce an edge below the lower bound, the tool reports the conflict. Successful meshes report the shortest and longest measured edges under `quality.minimum_edge_mm` and `quality.maximum_edge_mm`.

To request fine global resolution on a swept or radial mesh, set `size` and `layer_size` to the same target and omit `local_sizes`. CAD boundary sampling can still produce smaller edges. Use `max_size` when every tetrahedron edge must meet a hard upper bound.

For radial meshes, the source report gives the measured curved-boundary edge size, layer count, sampled CAD witness error, and relative volume error. The single-face projection path also measures its sampled chord error. Radial layers can grow away from the curved boundary while the global maximum edge length remains enforced.

## Name analysis regions

Use `set_fem_mesh_regions` to replace the saved selectors for an object. Use
`get_fem_mesh_regions` to inspect the current matches. Selectors use object-local
coordinates and resolve again during each mesh capture. For example:

```json
{
  "support": {"kind": "outer_plane", "direction": [-1, 0, 0]},
  "bore_wall": {"kind": "cylinder", "origin": [10, 8, 0], "direction": [0, 0, 1]}
}
```

`outer_plane` selects the outermost planar face facing the supplied direction.
`cylinder` matches a cylindrical face by its axis. Add `radius` to distinguish
coaxial surfaces. For an enclosed cavity, use `{"kind": "inner_shell", "seed": [0, 0, 0]}`
with a point inside the void. Set `expected_faces` if the selector intentionally matches
multiple faces. Review selectors that resolve to a different number of faces.
Use exported analysis names for loads, supports, or metrics across CAD revisions.


For stepped or segmented cylindrical geometry, optionally add `axial_interval: [lo, hi]` to a cylinder selector. Offsets are in millimetres along the declared direction from its origin; the complete face's axial parameter range must fit. Use `{"kind":"plane","origin":[0,0,6],"direction":[0,0,1]}` for an internal step face at a known plane and outward normal (unlike selection of the outermost plane). Use `{"kind":"union","members":[...],"expected_faces":N}` to combine up to 16 non-union selectors into a single region. Every member must match its own expected face count and the combined unique count must match. A changed or ambiguous geometry fails resolution before meshing.

## Retrieve the mesh

Read the desired entry in `artifacts` in the tool result. Use `read_fem_mesh_chunk` with its SHA-256, format, and successive zero-based chunk indices. Base64-decode each chunk and concatenate them in index order. Check the bytes against the returned file length and SHA-256. Artifacts are available to the generating API key in its object library.

For CalculiX, save the resulting bytes as an `.inp` include. The `calculix` result maps material regions onto element sets and CAD faces and analysis regions onto element surfaces and node sets. Use those returned names when setting materials, loads, and boundary conditions in the analysis deck. Use consistent units throughout the deck. Exported coordinates are in millimetres.

Use `get_fem_mesh_capabilities` to check solver detection on the target FreeCAD host. In the mesh release, an external solver can consume exported files. The response separately indicates whether this MCP server can execute that solver.
Solver adapters register availability probes at startup. The `external_solvers` array is generated from those registrations. Use each record's `id` and capability fields to interpret it.

## Native mesh contract v1

The ZIP file contains a UTF-8 `manifest.json` with schema identifier `mcpfreecad.volume_mesh.v1`. Its source record contains the document and object names, the SHA-256 of the placed BRep snapshot, CAD volume, and meshing settings. Coordinate values are in document world coordinates.

- The `nodes` entry names a packed little-endian IEEE 754 binary64 file with `count` consecutive XYZ triples.
- The `elements` entry names a packed little-endian unsigned 32-bit file with `count` consecutive tetrahedron records. Type `tet4` uses four corner indices. Type `tet10` follows the four corners with midside indices on edges 1–2, 2–3, 3–1, 1–4, 2–4, and 3–4. Corner numbering in this description starts at one. File indices start at zero. Corner order gives a positive Jacobian. Every tet10 edge shared by several elements uses the same midside node ID in all of them. Each midside node ID belongs to one corner pair.
- The `material_regions` entries give material region names and contiguous element runs using a zero-based `first_element` and a `count`. Runs have no gaps or overlaps. A material region name can label more than one run.
- Each `boundary_groups` entry gives a CAD face name, an `exterior` or `interface` location, a count, and a packed unsigned 32-bit file with two integers per record. These are the zero-based owning element index and zero-based local side number. The four oriented corner triples are (1, 3, 2), (1, 2, 4), (2, 3, 4), and (3, 1, 4). The tet10 boundary midside nodes follow from the corner edges and element record. A stack uses solid-qualified face names. At each interface, both solids reference the same mesh face from their own side.
- `analysis_regions` maps each saved analysis name to existing CAD boundary group names. Resolve element sides through those groups. Artifacts created before named regions may omit this field.
- Each `count` describes records. Consumers can validate the byte length of a ZIP member before allocating or decoding it. The counts, file names, and type tags in the manifest define the format of the arrays.

Use `python3 -m mcpfreecad.volume_mesh.handoff mesh.zip --sha256 EXPECTED_DIGEST`
to check the packed artifact independently of FreeCAD. The library function
`read_native` returns the archive SHA-256, manifest, and packed arrays, and its
result's `region_sides(name)` yields the named region's oriented element sides.
The reader checks the declared byte lengths and decoded data budget before
allocating the arrays, then streams each ZIP member into its allocated buffer.
Associate numerical results with the SHA-256 of their exact input mesh.

## Reference fixtures

Generate native mesh fixtures and CalculiX decks from a source checkout with:

```sh
PYTHONPATH=. python3 tests/fem_calculix_reference.py output-directory
```

For both tetrahedral orders the fixtures include uniform compression, steady conduction, and a two-material conduction case with a shared interface. Add `--ccx /path/to/ccx` to run the decks and compare nodal results with the analytic solutions.

## Bridge integration

Register the FEM tools through `register_volume_mesh_tools` and route the commands in `volume_mesh.bridge.COMMANDS` through `execute_bridge`. The CAD-thread dispatcher must accept both ordinary command names and zero-argument callables. Execute a callable directly in the queued CAD-thread invoker and return its result through the same result queue. This allows the mesh runtime to capture a consistent CAD snapshot on the CAD thread and run the isolated mesher while the event loop continues to process requests.

Use the headless MCP fixture to verify both the command-name and callable dispatch paths, resource-limit rejection, and artifact access through the installed server.
