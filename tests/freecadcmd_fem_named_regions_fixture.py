"""Verify region persistence and capture CAD cases for the general mesher."""

import json
from math import dist, sqrt
import os
from pathlib import Path
import shutil
import sys
import traceback

import FreeCAD as App
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcpfreecad.volume_mesh.cad_surface import capture_closed_surface
from mcpfreecad.volume_mesh.freecad_regions import execute as manage_regions
from mcpfreecad.volume_mesh.handoff import read_native
from mcpfreecad.volume_mesh.runtime import execute as generate
from mcpfreecad.volume_mesh.sweep import MeshError, TET_EDGES, TET_FACES


PROFILE = [(0, 0), (26, 0), (26, 8), (9, 8), (9, 23), (0, 23)]


def extrude(vertices, thickness, z=0):
    wire = Part.makePolygon([App.Vector(x, y, z) for x, y in (*vertices, vertices[0])])
    return Part.Face(wire).extrude(App.Vector(0, 0, thickness))


def tetrahedron(vertices):
    points = [App.Vector(*vertex) for vertex in vertices]
    faces = [Part.Face(Part.makePolygon([points[i] for i in (*face, face[0])]))
             for face in TET_FACES]
    return Part.makeSolid(Part.makeShell(faces))


def check_complete_boundary(mesh):
    """Check all face incidences and CAD-side declarations, including tet4."""
    count = mesh.manifest['elements']['count']
    width = len(mesh.elements) // count
    bits = (mesh.manifest['nodes']['count'] - 1).bit_length()
    declared = bytearray(4 * count)
    for group in mesh.manifest['boundary_groups']:
        sides = mesh.boundary[group['name']]
        location = 1 if group['location'] == 'exterior' else 2
        for element, side in zip(sides[::2], sides[1::2]):
            index = 4 * element + side
            assert not declared[index]
            declared[index] = location

    owners = {}
    interior = interfaces = exterior = 0
    for element in range(count):
        corners = mesh.elements[width * element:width * element + 4]
        for side, (i, j, k) in enumerate(TET_FACES):
            a, b, c = corners[i], corners[j], corners[k]
            odd = ((a > b) + (a > c) + (b > c)) % 2
            orientation = -1 if odd else 1
            low, middle, high = sorted((a, b, c))
            face = (low << (2 * bits)) | (middle << bits) | high
            index = 4 * element + side
            previous = owners.get(face)
            if previous is None:
                owners[face] = orientation * (index + 1)
                continue
            assert previous and previous * orientation < 0
            other = abs(previous) - 1
            assert declared[other] == declared[index] and declared[index] != 1
            interfaces += declared[index] == 2
            interior += 1
            owners[face] = 0
    for previous in owners.values():
        if previous:
            assert declared[abs(previous) - 1] == 1
            exterior += 1
    assert 4 * count == 2 * interior + exterior
    assert declared.count(1) == exterior
    assert declared.count(2) == 2 * interfaces
    return exterior, interior, interfaces


def check_cut_nodes(mesh, cuts):
    planes = [(cut['point_mm'], cut['normal']) for cut in cuts]
    rectangles = []
    for cut in cuts:
        corners = cut.get('corners_mm')
        if not corners:
            rectangles.append(None)
            continue
        origin = corners[0]
        edges = sorted((tuple(b-a for a, b in zip(origin, other)) for other in corners[1:]),
                       key=lambda edge: sum(value*value for value in edge))[:2]
        rectangles.append((origin, [(edge, sum(value*value for value in edge)) for edge in edges]))

    def distances(node):
        x, y, z = mesh.points[3*node:3*node+3]
        return [(x-a)*u+(y-b)*v+(z-c)*w for (a, b, c), (u, v, w) in planes]

    def contains(node, rectangle):
        if rectangle is None:
            return True
        origin, edges = rectangle
        position = [value-base for value, base in zip(mesh.points[3*node:3*node+3], origin)]
        return all(-1e-6 <= sum(a*b for a, b in zip(position, edge)) <= length_sq+1e-6
                   for edge, length_sq in edges)

    corners = {node for i in range(0, len(mesh.elements), 10) for node in mesh.elements[i:i+4]}
    masks = {node: sum(1 << i for i, d in enumerate(distances(node))
                       if abs(d) < 2e-7 and contains(node, rectangles[i]))
             for node in corners}
    exterior = {tuple(sorted(mesh.elements[10*element+i] for i in TET_FACES[side]))
                for facets in mesh.boundary.values()
                for element, side in zip(facets[::2], facets[1::2])}
    interfaces = {}
    for offset in range(0, len(mesh.elements), 10):
        tet = mesh.elements[offset:offset+10]
        for side in TET_FACES:
            nodes = tuple(sorted(tet[i] for i in side))
            mask = masks[nodes[0]] & masks[nodes[1]] & masks[nodes[2]]
            if not mask or nodes in exterior:
                continue
            assert mask.bit_count() == 1
            midsides = tuple(sorted(tet[4+i] for i, (a, b) in enumerate(TET_EDGES)
                                    if a in side and b in side))
            opposite, = (i for i in range(4) if i not in side)
            direction = distances(tet[opposite])[mask.bit_length()-1] > 0
            owners = interfaces.setdefault(nodes, {})
            assert direction not in owners
            owners[direction] = midsides
    assert interfaces
    assert all(len(owners) == 2 and owners[True] == owners[False] for owners in interfaces.values())
    return len(interfaces)


def check_revolved_profiles(document, handoff):
    v = App.Vector
    origin = v(2, 3, -1)
    rotation = App.Rotation(v(1, -2, 3), 41)
    seam = {'point_mm': tuple(origin), 'normal': tuple(rotation.multVec(v(0, 1, 0)))}
    ellipse = Part.Ellipse(v(8, 0, 1.3), v(8.15, 0, 0), v(8, 0, 0))
    spline = Part.BSplineCurve()
    outline = ((8.4, -1), (8.2, -.25), (7.7, -.15), (8.2, .15), (8.4, 1),
               (7.6, 1), (7.45, 0), (7.6, -1))
    spline.interpolate(Points=[v(r, 0, z) for r, z in outline], PeriodicFlag=True)
    results = {}
    for curve, name in ((ellipse, 'RevolvedAnnulus'), (spline, 'RevolvedConcaveSpline')):
        shape = Part.Face(Part.Wire([curve.toShape()])).revolve(v(), v(0, 0, 1), 360)
        shape.Placement = App.Placement(origin, rotation)
        assert shape.isValid()
        solid = document.addObject('Part::Feature', name)
        solid.Shape = shape
        document.recompute()
        mesh = handoff(solid.Name, f'{name}.zip', deflection=.03, layer_size=1,
                       max_size=1.5, max_memory_mib=32)
        source = mesh.manifest['source']
        assert source['meshing_method'] == 'revolved_sweep'
        assert source['relative_volume_error'] < .012
        assert mesh.manifest['quality']['maximum_edge_mm'] <= 1.5
        assert set(mesh.boundary) == {'Face1'}
        shared = check_cut_nodes(mesh, [seam])
        results[name] = {**source, 'verified_shared_triangles': shared,
                         'volume_tetrahedra': mesh.manifest['elements']['count']}
    linear = handoff('RevolvedAnnulus', 'RevolvedAnnulusLinear.zip', order=1, deflection=.12,
                     size=2, layer_size=5, local_sizes={'Face1': 1.4}, max_memory_mib=16)
    assert linear.manifest['elements']['type'] == 'tet4'
    assert linear.manifest['source']['meshing_method'] == 'revolved_sweep'
    assert linear.manifest['source']['relative_volume_error'] < .02
    sides = linear.boundary['Face1']
    longest = 0.
    for element, side in zip(sides[::2], sides[1::2]):
        nodes = [linear.elements[4 * element + index] for index in TET_FACES[side]]
        points = [linear.points[3 * node:3 * node + 3] for node in nodes]
        longest = max(longest, *(dist(a, b) for a, b in zip(points, points[1:] + points[:1])))
    assert longest <= 1.4
    results['RevolvedAnnulusLinear'] = {**linear.manifest['source'],
                                       'maximum_boundary_edge_mm': longest,
                                       'volume_tetrahedra': linear.manifest['elements']['count']}
    return results


def main():
    directory = Path(os.environ["MCPFREECAD_FEM_HANDOFF_OUTPUT"]).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    document = App.newDocument('FEMRegions')
    obj = document.addObject('Part::Feature', 'Concave')
    obj.Shape = extrude(PROFILE, 4)
    document.recompute()
    definitions = {
        'support': {'kind': 'outer_plane', 'direction': [-1, 0, 0]},
        'tip_load': {'kind': 'outer_plane', 'direction': [1, 0, 0]},
        'upper_surface': {'kind': 'outer_plane', 'direction': [0, 0, 1]},
    }
    saved = manage_regions('set_fem_mesh_regions', document, obj.Name, definitions, App.Vector)
    library, owner = directory / 'library', 'a' * 64

    def handoff(obj_name, output, **sizing):
        request = {'library_root': str(library), 'mesh_owner': owner, 'object_name': obj_name,
                   'order': 2, **sizing}
        receipt = generate('generate_fem_volume_mesh', request, lambda name: document, Part,
                           lambda callback: callback(), app=App)
        digest = receipt['artifacts']['native']['sha256']
        shutil.copyfile(library / '.fem-volume-mesh' / owner / f'{digest}.zip', directory / output)
        mesh = read_native(directory / output, expected_sha256=digest)
        check_complete_boundary(mesh)
        return mesh

    before = handoff(obj.Name, 'concave-before.zip', size=5, layer_size=2)
    assert before.manifest['analysis_regions'] == saved['resolved']
    doc_path = directory / 'concave.FCStd'
    document.saveAs(str(doc_path))
    App.closeDocument(document.Name)
    document = App.openDocument(str(doc_path))
    obj = document.getObject('Concave')
    # Rotate the sketch wire's starting point and vary thickness, forcing the
    # replacement OCC solid to enumerate the same physical side faces differently.
    obj.Shape = extrude(PROFILE[2:] + PROFILE[:2], 7)
    document.recompute()
    refreshed = manage_regions('get_fem_mesh_regions', document, obj.Name, None, App.Vector)
    assert refreshed['definitions'] == saved['definitions']
    assert refreshed['resolved']['support'] != saved['resolved']['support']
    assert refreshed['resolved']['tip_load'] != saved['resolved']['tip_load']
    after = handoff(obj.Name, 'concave-after.zip', size=5, layer_size=2)
    assert after.manifest['analysis_regions'] == refreshed['resolved']
    assert abs(after.manifest['quality']['volume_mm3'] / before.manifest['quality']['volume_mm3'] - 7/4) < 1e-8
    for name in definitions:
        assert list(after.region_sides(name))
    document.save()

    v = App.Vector
    duct = document.addObject('Part::Feature', 'AirDomain')
    duct.Shape = Part.makeBox(20, 16, 8).cut(Part.makeCylinder(3, 8, v(10, 8, 0)))
    document.recompute()
    wall = {'wall': {'kind': 'cylinder', 'direction': [0, 0, 1], 'origin': [10, 8, 0]}}
    manage_regions('set_fem_mesh_regions', document, duct.Name, wall, v)
    air = handoff(duct.Name, 'air-domain.zip', size=5, layer_size=2)
    assert abs(air.manifest['source']['relative_volume_error']) < 0.001
    assert list(air.region_sides('wall'))

    general = {
        'stepped_concave': extrude(PROFILE, 4).fuse(
            Part.makeBox(7, 7, 5, v(0, 0, 4))).removeSplitter(),
        'internal_box_cavity': Part.makeBox(20, 18, 14).cut(Part.makeBox(4, 5, 6, v(7, 6, 4))),
        'internal_spherical_cavity': Part.makeBox(20, 18, 14).cut(Part.makeSphere(4, v(10, 9, 7))),
    }
    surface_results = {}
    for name, shape in general.items():
        surface = capture_closed_surface(shape, 0.2)
        error = abs(surface.signed_volume - shape.Volume) / shape.Volume
        assert error < 0.01
        surface_results[name] = {'surface_triangles': sum(len(tris)//3 for tris in surface.faces.values()),
                                 'surface_vertices': len(surface.points)//3,
                                 'surface_volume_mm3': surface.signed_volume,
                                 'cad_volume_mm3': shape.Volume}
        case = document.addObject('Part::Feature', name)
        case.Shape = shape
        document.recompute()
        try:
            mesh = handoff(case.Name, f'{name}.zip')
        except MeshError as exc:
            raise RuntimeError(f'{name} failed to generate an accepted volume mesh') from exc
        else:
            expected = ('radial_curved_cavity' if name == 'internal_spherical_cavity'
                        else 'planar_delaunay_reference')
            assert mesh.manifest['source']['meshing_method'] == expected
            error = .005 if name == 'internal_spherical_cavity' else 1e-8
            assert abs(mesh.manifest['quality']['volume_mm3'] - shape.Volume) <= shape.Volume * error
            surface_results[name]['volume_tetrahedra'] = mesh.manifest['elements']['count']
    h = sqrt(3)/2
    tetra_cavity = document.addObject('Part::Feature', 'TetrahedralCavity')
    outer = tetrahedron([(36, 0, -3), (-18, 36*h, -3), (-18, -36*h, -3), (0, 0, .3)])
    cavity = tetrahedron([(1, 0, 0), (-.5, -h, 0), (-.5, h, 0), (0, 0, -.2)])
    tetra_cavity.Shape = outer.cut(cavity)
    document.recompute()
    names = {'void': {'kind': 'inner_shell', 'seed': [0, 0, -.05], 'expected_faces': 4}}
    resolved = manage_regions('set_fem_mesh_regions', document, tetra_cavity.Name, names, v)['resolved']
    recovered = handoff(tetra_cavity.Name, 'tetrahedral-cavity.zip', deflection=.22)
    details = recovered.manifest['source']
    assert details['boundary_recovery'] == 'sampled_constraints'
    assert details['relative_volume_error'] < 1e-10
    assert len(recovered.boundary) == 8
    assert recovered.manifest['analysis_regions'] == resolved
    assert len(list(recovered.region_sides('void'))) == 4
    surface_results['tetrahedral_cavity'] = {
        **details, 'volume_tetrahedra': recovered.manifest['elements']['count'],
    }

    thin_cavity = document.addObject('Part::Feature', 'ThinTetrahedralCavity')
    outer = tetrahedron([(4, -4, -4), (4, 4, 4), (-4, 4, -4), (-4, -4, 4)])
    corners = [(.16534, .32578, .01539), (.05926, 1.83812, -.00157),
               (.35643, 1.41967, .01179), (1.60028, .56515, .00496)]
    thin_cavity.Shape = outer.cut(tetrahedron(corners))
    document.recompute()
    seed = [sum(axis)/4 for axis in zip(*corners)]
    names = {'void': {'kind': 'inner_shell', 'seed': seed, 'expected_faces': 4}}
    resolved = manage_regions('set_fem_mesh_regions', document, thin_cavity.Name, names, v)['resolved']
    recovered = handoff(thin_cavity.Name, 'thin-cavity.zip', deflection=.22, max_memory_mib=16)
    details = recovered.manifest['source']
    assert details['boundary_recovery'] == 'sampled_facets'
    assert details['relative_volume_error'] < 1e-10
    assert len(recovered.boundary) == 8
    assert recovered.manifest['analysis_regions'] == resolved
    assert len(list(recovered.region_sides('void'))) == 6
    surface_results['thin_tetrahedral_cavity'] = {
        **details, 'volume_tetrahedra': recovered.manifest['elements']['count'],
    }

    constraint_cases = (
        ('coupled_cavity_constraints', 'CoupledCavityConstraints', 'coupled-cavity.zip', 'crossing_edge_splits',
         [(1.48257, .87419, -.00941), (.76843, 1.86982, .00397),
          (.68605, 1.03582, .00965), (.60138, .33485, .02132)]),
        ('crossed_cavity_segment', 'CrossedCavitySegment', 'crossed-segment.zip', 'crossing_face_splits',
         [(1.27158, .4386, .01429), (-.05554, .38065, .00403),
          (.7328, .92579, .00253), (-.33082, 1.80372, -.02492)]),
    )
    for result, name, filename, method, corners in constraint_cases:
        cavity_case = document.addObject('Part::Feature', name)
        cavity_case.Shape = outer.cut(tetrahedron(corners))
        document.recompute()
        seed = [sum(axis)/4 for axis in zip(*corners)]
        names = {'void': {'kind': 'inner_shell', 'seed': seed, 'expected_faces': 4}}
        resolved = manage_regions('set_fem_mesh_regions', document, cavity_case.Name, names, v)['resolved']
        recovered = handoff(cavity_case.Name, filename, deflection=.22, max_memory_mib=16)
        details = recovered.manifest['source']
        assert details['meshing_method'] == 'planar_delaunay_reference'
        assert details[method] == 1
        assert details['relative_volume_error'] < 1e-10
        assert len(recovered.boundary) == 8
        assert recovered.manifest['analysis_regions'] == resolved
        assert len(list(recovered.region_sides('void'))) == 6
        surface_results[result] = {**details, 'volume_tetrahedra': recovered.manifest['elements']['count']}

    thin_cluster = document.addObject('Part::Feature', 'ThreeThinCavities')
    enclosure = tetrahedron([(18, -18, -18), (18, 18, 18), (-18, 18, -18), (-18, -18, 18)])
    cavities = (
        [(-7.89001, -.32585, -.00262), (-6.68079, 1.25893, .0041),
         (-9.00741, -.78789, .00767), (-7.75103, -.84413, .00274)],
        [(-1.23691, 1.25895, -.00513), (-.41385, -.14257, -.00596),
         (.16613, -.22361, .00279), (-.05809, -1.19999, -.00135)],
        [(6.70294, -.96537, .00657), (7.39474, -1.20391, -.00413),
         (7.00903, -.13061, -.00419), (7.24323, -.37214, -.00267)],
    )
    names = {}
    for i, corners in enumerate(cavities, 1):
        enclosure = enclosure.cut(tetrahedron(corners))
        names[f'cavity_{i}'] = {'kind': 'inner_shell', 'seed': [sum(axis)/4 for axis in zip(*corners)],
                               'expected_faces': 4}
    thin_cluster.Shape = enclosure
    document.recompute()
    resolved = manage_regions('set_fem_mesh_regions', document, thin_cluster.Name, names, v)['resolved']
    recovered = handoff(thin_cluster.Name, 'three-thin-cavities.zip', deflection=.22, max_memory_mib=16)
    details = recovered.manifest['source']
    assert details['meshing_method'] == 'planar_delaunay_reference'
    assert details['crossing_face_splits'] == 3
    assert details['relative_volume_error'] < 1e-10
    assert len(recovered.boundary) == 16 and recovered.manifest['analysis_regions'] == resolved
    cavity_side_counts = [sum(1 for _ in recovered.region_sides(name)) for name in names]
    assert min(cavity_side_counts) >= 4
    assert sum(cavity_side_counts) == 12+2*details['crossing_face_splits']
    surface_results['three_thin_cavities'] = {
        **details, 'volume_tetrahedra': recovered.manifest['elements']['count'],
    }

    reentrant = document.addObject('Part::Feature', 'ReentrantEdge')
    top, bottom, ridge = (0, 0, 2), (0, 0, -2), (-.5, -h, 0)
    reentrant.Shape = tetrahedron([top, bottom, (1, 0, 0), ridge]).fuse(
        tetrahedron([top, bottom, ridge, (-.5, h, 0)])).removeSplitter()
    document.recompute()
    recovered = handoff(reentrant.Name, 'reentrant-edge.zip', deflection=.22)
    details = recovered.manifest['source']
    assert details['boundary_recovery'] == 'sampled_constraints'
    assert details['relative_volume_error'] < 1e-10
    assert len(recovered.boundary) == 6 and recovered.manifest['elements']['count'] == 2
    constrained = handoff(reentrant.Name, 'reentrant-edge-sized.zip', deflection=.22, max_size=3)
    assert constrained.manifest['source']['boundary_recovery'] == 'sampled_segments'
    assert constrained.manifest['quality']['maximum_edge_mm'] <= 3
    surface_results['reentrant_edge'] = {
        **details, 'volume_tetrahedra': recovered.manifest['elements']['count'],
        'sized_maximum_edge_mm': constrained.manifest['quality']['maximum_edge_mm'],
    }

    notch = document.addObject('Part::Feature', 'OctahedralNotch')
    east, north, west, south = (1, 0, 0), (0, 1, 0), (-1, 0, 0), (0, -1, 0)
    tip, base = (0, 0, .5), (0, 0, -.5)
    notch.Shape = tetrahedron([base, east, north, west]).multiFuse([
        tetrahedron([tip, east, south, west]),
        tetrahedron([base, east, west, south]),
    ]).removeSplitter()
    document.recompute()
    recovered = handoff(notch.Name, 'octahedral-notch.zip', deflection=.22)
    details = recovered.manifest['source']
    assert details['boundary_recovery'] == 'sampled_constraints'
    assert details['relative_volume_error'] < 1e-10
    assert len(recovered.boundary) == 8 and recovered.manifest['elements']['count'] == 3
    surface_results['octahedral_notch'] = {
        **details, 'volume_tetrahedra': recovered.manifest['elements']['count'],
    }

    sized_box = handoff('internal_box_cavity', 'sized-box-cavity.zip', size=5, layer_size=3)
    sized_source = sized_box.manifest['source']
    assert sized_source['meshing_method'] == 'partitioned_radial'
    assert sized_source['relative_volume_error'] < 1e-8
    assert len(sized_box.boundary) == 12
    assert sized_source['partition_max_radial_layers'] > 1
    shared = check_cut_nodes(sized_box, sized_source['partition_cut_planes'])
    assert shared == sized_source['partition_shared_triangles']
    surface_results['sized_box_cavity'] = {**sized_source, 'verified_shared_triangles': shared}
    scaled = App.Matrix()
    scaled.scale(1.0, 1.35, 0.72)
    curved_solid = document.addObject('Part::Feature', 'curved_solid')
    curved_solid.Shape = Part.makeSphere(4).transformGeometry(scaled)
    document.recompute()
    curved_mesh = handoff(curved_solid.Name, 'curved-solid.zip',
                          size=2.8, layer_size=0.75, local_sizes={'Face1': 0.95}, max_size=4.5)
    assert curved_mesh.manifest['source']['meshing_method'] == 'radial_curved_solid'
    assert curved_mesh.manifest['source']['boundary_max_edge_mm'] <= 0.95
    assert curved_mesh.manifest['source']['relative_volume_error'] < 0.035
    surface_results['curved_solid'] = {
        'volume_tetrahedra': curved_mesh.manifest['elements']['count'],
        'relative_volume_error': curved_mesh.manifest['source']['relative_volume_error'],
    }
    dome = Part.makeSphere(3, v(0, 0, 0), v(0, 0, 1), 0, 90, 360)
    insert = Part.makeCylinder(3, 3, v(0, 0, -3)).fuse(dome).removeSplitter()
    enclosure = Part.makeBox(13, 15, 12, v(-6, -7, -6))
    patched = document.addObject("Part::Feature", "PatchedCavity")
    patched.Shape = enclosure.cut(insert)
    document.recompute()
    patches = manage_regions('set_fem_mesh_regions', document, patched.Name, {
        'void_wall': {'kind': 'inner_shell', 'seed': [0, 0, -1], 'expected_faces': 3},
    }, v)
    patched_mesh = handoff(patched.Name, 'patched-cavity.zip', deflection=.22, layer_size=3)
    curved_faces = patched_mesh.manifest['source']['cavity_faces']
    assert set(patches['resolved']['void_wall']) == set(curved_faces)
    assert len(curved_faces) == 3 and abs(patched_mesh.manifest['source']['relative_volume_error']) < .005

    def face_nodes(facets):
        gathered = set()
        for element, side in zip(facets[::2], facets[1::2]):
            cell = patched_mesh.elements[10*element:10*element+10]
            corners = TET_FACES[side]
            gathered.update(cell[j] for j in corners)
            gathered.update(cell[4+j] for j, (a,b) in enumerate(TET_EDGES) if a in corners and b in corners)
        return gathered

    face_types = {f'Face{i}': type(face.Surface).__name__ for i, face in enumerate(patched.Shape.Faces, 1)}
    dome, = [name for name in curved_faces if face_types[name] == 'Sphere']
    cylinder, = [name for name in curved_faces if face_types[name] == 'Cylinder']
    seam = face_nodes(patched_mesh.boundary[dome]) & face_nodes(patched_mesh.boundary[cylinder])
    assert len(seam) > 10
    assert all(abs(patched_mesh.points[3*node+2]) < 1e-8 for node in seam)
    surface_results['patched_cavity'] = {
        'volume_tetrahedra': patched_mesh.manifest['elements']['count'],
        'preserved_cavity_groups': curved_faces,
        'shared_quadratic_seam_nodes': len(seam),
    }
    dome_solid = document.addObject("Part::Feature", "RefinedDome")
    dome_solid.Shape = insert
    document.recompute()
    face_ids = {type(face.Surface).__name__: f'Face{i}'
                for i, face in enumerate(dome_solid.Shape.Faces, 1)}
    projected = handoff(dome_solid.Name, 'refined-dome.zip', layer_size=3,
                        local_sizes={face_ids['Cylinder']: .8, face_ids['Sphere']: .27})
    details = projected.manifest['source']
    assert details['cad_projected_boundary_nodes'] > 0
    curved_corner_nodes = []
    for kind, dimension in (('Cylinder', 2), ('Sphere', 3)):
        facets = projected.boundary[face_ids[kind]]
        nodes = {projected.elements[10*element+i]
                 for element, side in zip(facets[::2], facets[1::2]) for i in TET_FACES[side]}
        assert all(abs(sum(projected.points[3*node+i]**2 for i in range(dimension)) - 9) < 1e-7
                   for node in nodes)
        curved_corner_nodes.append(nodes)
    shared = curved_corner_nodes[0] & curved_corner_nodes[1]
    assert shared and all(abs(projected.points[3*node+2]) < 1e-8 for node in shared)
    surface_results['refined_dome'] = {**details, 'shared_curved_corner_nodes': len(shared)}
    torus = document.addObject("Part::Feature", "Torus")
    torus.Shape = Part.makeTorus(6, 1.7)
    oblique_torus = document.addObject("Part::Feature", "ObliqueThinTorus")
    oblique_torus.Shape = Part.makeTorus(8, .35, v(5,-3,9), v(1,2,3))
    double_cavity = document.addObject("Part::Feature", "DoubleCavity")
    cavity_housing = Part.makeBox(18, 8, 8, v(-9, -4, -4)).cut(
        Part.makeSphere(1.5, v(-4, 0, 0))).cut(Part.makeSphere(1.25, v(4, 0, 0)))
    rotation = App.Rotation(v(1, 1, 1), 37)
    double_cavity.Shape = cavity_housing
    double_cavity.Placement = App.Placement(v(2, 1, -3), rotation)
    spline_housing = document.addObject("Part::Feature", "SplineCavityHousing")
    spline_housing.Shape = cavity_housing.transformGeometry(rotation.toMatrix())
    document.recompute()
    regions = {}
    for housing, frame in ((double_cavity, App.Rotation()), (spline_housing, rotation)):
        definitions = {name: {'kind': 'inner_shell', 'seed': list(frame.multVec(v(x, 0, 0))),
                              'expected_faces': 1}
                       for name, x in (('left_void', -4), ('right_void', 4))}
        regions[housing.Name] = manage_regions('set_fem_mesh_regions', document, housing.Name, definitions, v)
    cases = (
        ('torus', torus, 'toroidal'), ('oblique_torus', oblique_torus, 'toroidal'),
        ('double_cavity', double_cavity, 'part_axes'), ('spline_cavities', spline_housing, 'principal_axes'),
    )
    for name, obj, plan in cases:
        sizing = ({'layer_size': 8, 'local_sizes': {'left_void': .13, 'right_void': .13}}
                  if obj is double_cavity else {})
        mesh = handoff(obj.Name, f'{name}.zip', deflection=.25, **sizing)
        details = mesh.manifest['source']
        assert details['meshing_method'] == 'partitioned_radial'
        assert details['partition_plan'] == plan
        if obj is spline_housing:
            assert details['partition_cad_coverage_check'] in {'volume', 'cad_face_ancestry'}
            axes = [rotation.multVec(axis) for axis in (v(1, 0, 0), v(0, 1, 0), v(0, 0, 1))]
            assert all(any(abs(v(*cut['normal']).dot(axis)) > 1-1e-12 for axis in axes)
                       for cut in details['partition_cut_planes'])
        assert details['relative_volume_error'] < .002
        assert details['sampled_cad_witness_error_mm'] <= .25
        assert len(mesh.boundary) == len(obj.Shape.Faces)
        surface_results[name] = {**details, 'volume_tetrahedra': mesh.manifest['elements']['count']}
        cuts = details['partition_cut_planes']
        shared = check_cut_nodes(mesh, cuts)
        assert shared == details['partition_shared_triangles']
        surface_results[name]['verified_shared_triangles'] = shared
        if plan == 'toroidal':
            assert details['partition_connectivity_swaps'] > 0
            if obj is oblique_torus:
                assert len(cuts) >= 5
                assert all(abs(cut['normal'][2]) > .01 for cut in cuts)
        else:
            assert mesh.manifest['analysis_regions'] == regions[obj.Name]['resolved']
            if not sizing:
                assert details['partition_optimized_centers'] > 0
            left = set(mesh.region_sides('left_void'))
            right = set(mesh.region_sides('right_void'))
            assert left and right and left.isdisjoint(right)
        if obj is double_cavity:
            assert details['cad_projected_boundary_nodes'] > 0
            for sides, x, radius in ((left, -4, 1.5), (right, 4, 1.25)):
                center = tuple(obj.Placement.multVec(v(x, 0, 0)))
                nodes = {mesh.elements[10*element+i]
                         for element, side in sides for i in TET_FACES[side]}
                assert all(abs(dist(mesh.points[3*node:3*node+3], center) - radius) < 1e-7
                           for node in nodes)
    surface_results.update(check_revolved_profiles(document, handoff))

    bend = document.addObject("Part::Feature", "ToroidalBend")
    bend.Shape = Part.makeTorus(8, .13, v(2, 1, -1), v(1, -2, 3), -180, 180, 300)
    document.recompute()
    caps = [face for face in bend.Shape.Faces if type(face.Surface).__name__ == 'Plane']
    definitions = {name: {'kind': 'outer_plane', 'direction': list(cap.normalAt(0, 0))}
                   for name, cap in zip(('inlet', 'outlet'), caps)}
    resolved = manage_regions('set_fem_mesh_regions', document, bend.Name, definitions, v)['resolved']
    mesh = handoff(bend.Name, 'toroidal-bend.zip', deflection=.08)
    details = mesh.manifest['source']
    assert details['partition_plan'] == 'toroidal_arc'
    assert 'delaunay_fallback_reason' not in details
    assert details['partition_pieces'] == 12
    assert details['relative_volume_error'] < .005
    assert len(mesh.boundary) == 3 and mesh.manifest['analysis_regions'] == resolved
    assert len({face for faces in resolved.values() for face in faces}) == 2
    assert all(list(mesh.region_sides(name)) for name in definitions)
    cuts = details['partition_cut_planes']
    assert len(cuts) == 11 and all(len(cut['corners_mm']) == 4 for cut in cuts)
    shared = check_cut_nodes(mesh, cuts)
    assert shared == details['partition_shared_triangles']
    surface_results['toroidal_bend'] = {
        **details, 'verified_shared_triangles': shared,
        'volume_tetrahedra': mesh.manifest['elements']['count'],
    }

    world = App.Rotation(v(1, 2, 3), 47).multVec

    def rotated_slot(x, y, *, rounded=False):
        vertices = [world(v(x+dx, y+dy, -1)) for dx, dy in
                    ((-1, 0), (1, 0), (1, 14), (-1, 14), (-1, 0))]
        tool = Part.Face(Part.makePolygon(vertices)).extrude(world(v(0, 0, 7)))
        if rounded:
            end = world(v(x, y+14 if y < 0 else y, -1))
            tool = tool.fuse(Part.makeCylinder(1, 7, end, world(v(0, 0, 1))))
        return tool

    profile = [world(v(x, -1, z)) for x, z in ((0, 0), (30, 0), (30, 5.5), (0, 4), (0, 0))]
    taper = Part.Face(Part.makePolygon(profile)).extrude(world(v(0, 18, 0)))
    body = taper.common(Part.makeCylinder(16, 7, world(v(15, 8, -1)), world(v(0, 0, 1))))
    for i, x in enumerate((5, 10, 15, 20, 25)):
        body = body.cut(rotated_slot(x, -2 if i % 2 == 0 else 4))
    serpentine = document.addObject("Part::Feature", "TaperedSerpentine")
    serpentine.Shape = body
    document.recompute()
    definitions = {'rounded_rim': {
        'kind': 'cylinder', 'direction': list(world(v(0, 0, 1))),
        'origin': list(world(v(15, 8, 0))), 'radius': 16,
        'expected_faces': sum(type(face.Surface).__name__ == 'Cylinder' for face in body.Faces),
    }}
    resolved = manage_regions('set_fem_mesh_regions', document, serpentine.Name, definitions, v)['resolved']
    mesh = handoff(serpentine.Name, 'tapered-serpentine.zip', deflection=.22, layer_size=10)
    details = mesh.manifest['source']
    assert details['partition_plan'] == 'boundary_planes'
    assert len(details['partition_cut_planes']) == 2
    assert details['relative_volume_error'] < .001
    assert len(mesh.boundary) == len(body.Faces) and mesh.manifest['analysis_regions'] == resolved
    shared = check_cut_nodes(mesh, details['partition_cut_planes'])
    assert shared == details['partition_shared_triangles']
    surface_results['tapered_serpentine'] = {
        **details, 'verified_shared_triangles': shared,
        'volume_tetrahedra': mesh.manifest['elements']['count'],
    }

    rounded = document.addObject("Part::Feature", "RoundedSlotSerpentine")
    body = taper
    for i, x in enumerate((5, 10, 15, 20, 25)):
        body = body.cut(rotated_slot(x, -2 if i % 2 == 0 else 4, rounded=True))
    rounded.Shape = body
    document.recompute()
    axis = world(v(0, 0, 1))
    cylinder_faces = [face.Surface for face in body.Faces if type(face.Surface).__name__ == 'Cylinder']
    definitions = {}
    for i, x in enumerate((5, 10, 15, 20, 25)):
        center = world(v(x, 12 if i % 2 == 0 else 4, 0))
        count = sum((cylinder.Center-center).cross(axis).Length < 1e-7 for cylinder in cylinder_faces)
        definitions[f'slot_{i+1}'] = {'kind': 'cylinder', 'direction': list(axis), 'origin': list(center),
                                      'radius': 1, 'expected_faces': count}
    resolved = manage_regions('set_fem_mesh_regions', document, rounded.Name, definitions, v)['resolved']
    mesh = handoff(rounded.Name, 'rounded-slots.zip', deflection=.22, layer_size=10)
    details = mesh.manifest['source']
    assert details['partition_plan'] == 'rounded_end_planes'
    assert details['relative_volume_error'] < .001
    assert len(mesh.boundary) == len(body.Faces) and mesh.manifest['analysis_regions'] == resolved
    assert len({face for faces in resolved.values() for face in faces}) == len(cylinder_faces)
    shared = check_cut_nodes(mesh, details['partition_cut_planes'])
    assert shared == details['partition_shared_triangles']
    surface_results['rounded_slot_serpentine'] = {
        **details, 'verified_shared_triangles': shared,
        'volume_tetrahedra': mesh.manifest['elements']['count'],
    }

    domain = document.addObject("Part::Feature", "SerpentineSimulationDomain")
    obstacle_center = world(v(15, 15, 2.4))
    scale = App.Matrix()
    scale.scale(1.7, 1, .8)
    obstacle = Part.makeSphere(.72).transformGeometry(scale)
    obstacle.translate(obstacle_center)
    domain.Shape = body.cut(obstacle)
    document.recompute()
    assert domain.Shape.isValid() and len(domain.Shape.Shells) == 2
    names = {**definitions, 'obstacle': {
        'kind': 'inner_shell', 'seed': list(obstacle_center), 'expected_faces': len(obstacle.Faces),
    }}
    resolved = manage_regions('set_fem_mesh_regions', document, domain.Name, names, v)['resolved']
    local_sizes = {'obstacle': .28, 'slot_3': .4}
    mesh = handoff(domain.Name, 'serpentine-domain.zip', deflection=.22, layer_size=10,
                   local_sizes=local_sizes, max_memory_mib=64)
    details = mesh.manifest['source']
    assert details['partition_plan'] == 'exterior_cavity_cuts'
    assert details['cavity_partition_fallback_reason']
    assert details['partition_optimized_centers'] > 0
    assert mesh.manifest['quality']['minimum_mean_ratio'] > 1e-4
    assert details['relative_volume_error'] < .001
    assert len(mesh.boundary) == len(domain.Shape.Faces)
    assert mesh.manifest['analysis_regions'] == resolved
    assert len({face for faces in resolved.values() for face in faces}) == len(cylinder_faces)+len(obstacle.Faces)
    assert all(list(mesh.region_sides(region)) for region in names)
    assert details['cad_projected_boundary_nodes'] > 0
    for region, target_size in local_sizes.items():
        for element, side in mesh.region_sides(region):
            corners = [mesh.elements[10*element+i] for i in TET_FACES[side]]
            points = [mesh.points[3*node:3*node+3] for node in corners]
            assert all(dist(point, points[i-1]) <= target_size*(1+1e-8)
                       for i, point in enumerate(points))
    cuts = details['partition_cut_planes']
    assert all(len(cut['corners_mm']) == 4 for cut in cuts)
    shared = check_cut_nodes(mesh, cuts)
    assert shared == details['partition_shared_triangles']
    surface_results['serpentine_simulation_domain'] = {
        **details, 'verified_shared_triangles': shared,
        'volume_tetrahedra': mesh.manifest['elements']['count'],
    }

    cavity_cases = (
        ('staggered-cavities', (30, 20, 20), [((-9, -4, 3), 1.4), ((0, 4, -3), 1.3),
                                              ((9, -2, 1), 1.2)], 'local_cavity_cuts'),
        ('diagonal-cavities', (12, 14, 16), [((c, c, c), 1.) for c in (-1.7, 0., 1.7)],
         'local_cavity_axes'),
        ('five-cavities', (44, 20, 20),
         [((-14, -4, 3), 1.4), ((-8, 4, -3), 1.3), ((0, 0, 2), 1.2),
          ((7, -2, -2), 1.1), ((14, 2, 4), 1.)], 'local_cavity_cuts'),
    )
    for name, dimensions, voids, plan in cavity_cases:
        housing = document.addObject("Part::Feature", "CavityHousing")
        housing.Label = name
        shape = Part.makeBox(*dimensions, v(*(-length/2 for length in dimensions)))
        for center, radius in voids:
            shape = shape.cut(Part.makeSphere(radius, v(*center)))
        housing.Shape = shape
        document.recompute()
        names = {f'void_{i}': {'kind': 'inner_shell', 'seed': list(center), 'expected_faces': 1}
                 for i, (center, _) in enumerate(voids, 1)}
        resolved = manage_regions('set_fem_mesh_regions', document, housing.Name, names, v)['resolved']
        if name == 'five-cavities':
            try:
                handoff(housing.Name, 'over-budget.zip', deflection=.22, max_elements=1000)
            except MeshError as exc:
                assert 'Element limit exceeded' in str(exc)
            else:
                raise AssertionError("A five-cavity mesh exceeded its element budget.")
        mesh = handoff(housing.Name, name+'.zip', deflection=.22)
        details = mesh.manifest['source']
        assert details['partition_plan'] == plan
        assert details['partition_pieces'] == 8*len(voids)
        assert details['relative_volume_error'] < .001
        assert mesh.manifest['analysis_regions'] == resolved
        assert len({face for faces in resolved.values() for face in faces}) == len(voids)
        assert all(list(mesh.region_sides(region)) for region in names)
        cuts = details['partition_cut_planes']
        assert len(cuts) == 4*len(voids)-1
        assert all(len(cut['corners_mm']) == 4 for cut in cuts)
        if plan == 'local_cavity_axes':
            # Spheres overlap in every part-axis projection. The first
            # separator must be perpendicular to the line of their centers.
            normal = v(*cuts[0]['normal'])
            diagonal = v(1, 1, 1)
            diagonal.normalize()
            assert abs(normal.dot(diagonal)) > 1-1e-12
        shared = check_cut_nodes(mesh, cuts)
        assert shared == details['partition_shared_triangles']
        surface_results[name.replace('-', '_')] = {
            **details, 'verified_shared_triangles': shared,
            'volume_tetrahedra': mesh.manifest['elements']['count'],
        }
    ring = Part.makeBox(12, 12, 2, v(-6, -6, -1)).cut(Part.makeBox(8, 8, 2, v(-4, -4, -1)))
    cylinder = Part.makeCylinder(.7, 1.5, v(.3, .3, -.55))
    pocket = Part.makeBox(1, 1, 1.5, v(4, -8, .5))
    toroidal_void = Part.makeTorus(5, 1)
    centered_cylinder = Part.makeCylinder(.7, 1.5, v(0, 0, -.55))
    cavity_rotation = App.Rotation(v(2, 1, 0), 42)
    cavity_axis = cavity_rotation.multVec(v(0, 0, 1))
    tilted_torus = Part.makeTorus(5, 1, v(0, 0, 0), cavity_axis)
    tilted_cylinder = Part.makeCylinder(.7, 1.5, -.55*cavity_axis, cavity_axis)
    overlapping_cases = (
        ('overlapping-cavities', 10, .22, 32, {
            'ring_wall': (ring, [5, 0, 0]), 'central_wall': (cylinder, [.3, .3, .2]),
            'offset_wall': (pocket, [4.5, -7.5, 1.25]),
        }),
        ('toroidal-cavity', 10, .32, 64, {
            'ring_wall': (toroidal_void, [5, 0, 0]), 'central_wall': (centered_cylinder, [0, 0, .2]),
        }),
        ('oblique-toroidal-cavity', 16, .32, 96, {
            'ring_wall': (tilted_torus, list(cavity_rotation.multVec(v(5, 0, 0)))),
            'central_wall': (tilted_cylinder, list(.2*cavity_axis)),
        }),
    )
    for name, height, deflection, memory, voids in overlapping_cases:
        housing = document.addObject('Part::Feature', 'OverlappingCavityHousing')
        housing.Label = name
        outer = Part.makeBox(22, 20, height, v(-11, -10, -height/2))
        for void, _ in voids.values():
            outer = outer.cut(void)
        housing.Shape = outer
        document.recompute()
        names = {region: {'kind': 'inner_shell', 'seed': seed, 'expected_faces': len(void.Faces)}
                 for region, (void, seed) in voids.items()}
        resolved = manage_regions('set_fem_mesh_regions', document, housing.Name, names, v)['resolved']
        mesh = handoff(housing.Name, name+'.zip', deflection=deflection, layer_size=10, max_memory_mib=memory)
        details = mesh.manifest['source']
        assert details['partition_plan'] == 'overlapping_cavity_cuts'
        assert details['relative_volume_error'] < .001
        assert len(mesh.boundary) == len(outer.Faces)
        assert mesh.manifest['analysis_regions'] == resolved
        assert len({face for faces in resolved.values() for face in faces}) == sum(
            len(void.Faces) for void, _ in voids.values())
        assert all(list(mesh.region_sides(region)) for region in names)
        cuts = details['partition_cut_planes']
        assert all(len(cut['corners_mm']) == 4 for cut in cuts)
        if name == 'oblique-toroidal-cavity':
            assert any(abs(v(*cut['normal']).dot(cavity_axis)) > 1-1e-12 for cut in cuts[:3])
        shared = check_cut_nodes(mesh, cuts)
        assert shared == details['partition_shared_triangles']
        surface_results[name.replace('-', '_')] = {
            **details, 'verified_shared_triangles': shared,
            'volume_tetrahedra': mesh.manifest['elements']['count'],
        }
    document.save()
    result = {'before': saved['resolved'], 'after': refreshed['resolved'],
              'before_elements': before.manifest['elements']['count'],
              'after_elements': after.manifest['elements']['count'],
              'air_domain_elements': air.manifest['elements']['count'],
              'general_surfaces': surface_results}
    (directory / 'results.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2), flush=True)
    App.closeDocument(document.Name)


try:
    main()
except BaseException:
    traceback.print_exc()
    sys.stderr.flush()
    os._exit(1)
sys.stdout.flush()
os._exit(0)
