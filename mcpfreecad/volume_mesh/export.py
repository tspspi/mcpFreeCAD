"""Portable FEM mesh artifact and CalculiX mesh include."""

from array import array
import json
from sys import byteorder
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .sweep import Limits, MeshError, TET_EDGES, TET_FACES, _face_key


def boundary_sides(mesh, limits=Limits()):
    """Translate named boundary triangles to zero-based element and side IDs."""
    declarations = [(name, facets, 0, mesh.element_count) for name, facets in mesh.boundary.items()]
    declarations.extend((name, *spec) for name, spec in mesh.interfaces.items())
    count = sum(len(facets) // 3 for _, facets, _, _ in declarations)
    node_count = mesh.node_count
    node_bits = (node_count-1).bit_length()
    limits.check(node_count, mesh.element_count, count*240)
    lookup = {}
    groups = {}
    ranges = []
    declaration_ids = array('I')
    next_owner = array('I')
    found = bytearray(count)
    for name, facets, first, stop in declarations:
        groups[name] = sides = array('I')
        group_id = len(ranges)
        ranges.append((first, stop, sides))
        if len(facets) % 3:
            raise MeshError("The mesh boundary has an incomplete face.")
        for offset in range(0, len(facets), 3):
            corners = facets[offset:offset+3]
            if min(corners) < 0 or max(corners) >= node_count:
                raise MeshError("A declared boundary face has an invalid corner node.")
            key = _face_key(corners, node_bits)
            # One-based links leave zero as the end of the chain. An interface
            # may declare the same triangle once for each disjoint element range.
            head = owner = lookup.get(key, 0)
            while owner:
                row = owner-1
                other_first, other_stop, _ = ranges[declaration_ids[row]]
                if first < other_stop and other_first < stop:
                    raise MeshError("The mesh boundary contains duplicate faces.")
                owner = next_owner[row]
            declaration_ids.append(group_id)
            next_owner.append(head)
            lookup[key] = len(declaration_ids)
    width = mesh.element_width
    for element in range(mesh.element_count):
        start = element * width
        corners = mesh.elements[start:start + 4]
        if min(corners) < 0 or max(corners) >= node_count:
            raise MeshError("A volume cell has an invalid corner node.")
        for side, (i, j, k) in enumerate(TET_FACES):
            key = _face_key((corners[i], corners[j], corners[k]), node_bits)
            owner = lookup.get(key, 0)
            while owner:
                row = owner-1
                first, stop, sides = ranges[declaration_ids[row]]
                if first <= element < stop:
                    if found[row]:
                        raise MeshError("A declared boundary face has two volume owners.")
                    found[row] = 1
                    sides.extend((element, side))
                owner = next_owner[row]
    if 0 in found:
        raise MeshError("Declared boundary faces are missing from the volume mesh.")
    return groups


def _binary_entry(archive, name, values, itemsize):
    if values.itemsize != itemsize:
        raise MeshError("The platform does not provide the required packed mesh types.")
    info = ZipInfo(name)
    info.compress_type = ZIP_DEFLATED
    with archive.open(info, 'w') as stream:
        if byteorder == 'little':
            view = memoryview(values).cast('B')
            for start in range(0, len(view), 256 * 1024):
                stream.write(view[start:start + 256 * 1024])
        else:
            for start in range(0, len(values), 8192):
                block = values[start:start + 8192]
                block.byteswap()
                stream.write(memoryview(block).cast('B'))


def named_groups(groups, source):
    aliases = source.get("analysis_regions", {})
    for name, members in aliases.items():
        missing = [member for member in members if member not in groups]
        if missing:
            raise MeshError(f"FEM region {name!r} is missing mesh boundary groups: {', '.join(missing)}.")
    return aliases


def describe(mesh, groups, source):
    aliases = named_groups(groups, source)
    boundary = [{"name": name, "file": f"boundary/{index}.u32le", "count": len(sides) // 2,
                 "location": "interface" if name in mesh.interfaces else "exterior"}
                for index, (name, sides) in enumerate(groups.items())]
    return {
        "schema": "mcpfreecad.volume_mesh.v1", "length_unit": "mm",
        "coordinate_frame": "document_world",
        "source": {key: value for key, value in source.items() if key != "analysis_regions"},
        "nodes": {"file": "points.f64le", "count": mesh.node_count},
        "elements": {"file": "tetrahedra.u32le", "type": f"tet{mesh.element_width}",
                     "count": mesh.element_count},
        "material_regions": [{"name": name, "first_element": first, "count": count}
                             for name, first, count in mesh.material_runs],
        "boundary_groups": boundary,
        "analysis_regions": aliases,
        "quality": {"minimum_jacobian_mm3": mesh.minimum_jacobian,
                    "minimum_mean_ratio": mesh.minimum_mean_ratio, "volume_mm3": mesh.volume,
                    "minimum_edge_mm": mesh.minimum_edge, "maximum_edge_mm": mesh.maximum_edge},
    }


def write_native(path, mesh, groups, source):
    metadata = describe(mesh, groups, source)
    with ZipFile(path, 'w', compression=ZIP_DEFLATED) as archive:
        archive.writestr(ZipInfo("manifest.json"), json.dumps(metadata, allow_nan=False, sort_keys=True))
        _binary_entry(archive, "points.f64le", mesh.points, 8)
        _binary_entry(archive, "tetrahedra.u32le", mesh.elements, 4)
        for group, sides in zip(metadata["boundary_groups"], groups.values()):
            _binary_entry(archive, group["file"], sides, 4)
    return metadata


def _nodeset(stream, name, nodes):
    stream.write(f"*NSET,NSET={name}\n")
    for start in range(0, len(nodes), 16):
        stream.write(",".join(str(node + 1) for node in nodes[start:start + 16]) + "\n")


def _calculix_coordinate(value):
    text = format(value, '.17g')
    return text if len(text) <= 20 else format(value, '.12e')


def write_calculix(path, mesh, groups, source=None):
    """Write a mesh include, with deterministic identifier-to-CAD mappings."""
    width = mesh.element_width
    group_names = {}
    alias_names = {}
    region_names = {}
    aliases = named_groups(groups, {} if source is None else source)
    with open(path, 'w', encoding='ascii', newline='\n') as stream:
        stream.write("** mcpFreeCAD FEM mesh; coordinates in mm\n*NODE\n")
        for node in range(mesh.node_count):
            coords = mesh.points[3 * node:3 * node + 3]
            stream.write(f"{node + 1}," + ",".join(_calculix_coordinate(value) for value in coords) + "\n")
        for region, first, count in mesh.material_runs:
            if region not in region_names:
                region_names[region] = f'SOLID_{len(region_names) + 1}'
            stream.write(f"*ELEMENT,TYPE=C3D{width},ELSET={region_names[region]}\n")
            for element in range(first, first + count):
                nodes = mesh.elements[element * width:(element + 1) * width]
                stream.write(f"{element + 1}," + ",".join(str(node + 1) for node in nodes) + "\n")
        for index, (group, pairs) in enumerate(groups.items(), 1):
            group_names[group] = _surface(stream, mesh, [pairs], f"SURFACE_{index}", f"BOUNDARY_{index}")
        for index, (name, members) in enumerate(aliases.items(), 1):
            alias_names[name] = _surface(stream, mesh, (groups[member] for member in members),
                                         f"REGION_{index}", f"REGION_NODES_{index}")
    return {"material_regions": region_names, "boundary_groups": group_names, "analysis_regions": alias_names}


def _surface(stream, mesh, records, surface, node_set):
    stream.write(f"*SURFACE,NAME={surface},TYPE=ELEMENT\n")
    nodes = set()
    width = mesh.element_width
    for pairs in records:
        for offset in range(0, len(pairs), 2):
            element, side = pairs[offset:offset + 2]
            stream.write(f"{element + 1},S{side + 1}\n")
            face = TET_FACES[side]
            cell = mesh.elements[element * width:(element + 1) * width]
            nodes.update(cell[corner] for corner in face)
            if width == 10:
                nodes.update(cell[4 + edge] for edge, (a, b) in enumerate(TET_EDGES)
                             if a in face and b in face)
    _nodeset(stream, node_set, sorted(nodes))
    return {"surface": surface, "node_set": node_set}
