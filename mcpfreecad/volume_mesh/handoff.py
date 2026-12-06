"""Standard-library reader for the packed FEM volume mesh handoff."""

from array import array
from dataclasses import dataclass
from hashlib import file_digest
import json
from math import isfinite
from pathlib import Path
from sys import byteorder
from zipfile import BadZipFile, ZipFile

from .sweep import MeshError, TET_EDGES, _jacobian, _point


SCHEMA = 'mcpfreecad.volume_mesh.v1'
_MAX_MANIFEST_BYTES = 1024 * 1024
_MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
_MAX_MEMBERS = 4096
_READ_BLOCK_BYTES = 64 * 1024
_WIDTHS = {'tet4': 4, 'tet10': 10}
_NODE_MASK = (1 << 32)-1
_CORNER_MARK = (1 << 64)-1


@dataclass
class NativeMesh:
    sha256: str
    manifest: dict
    points: array
    elements: array
    boundary: dict[str, array]

    @property
    def node_count(self):
        return self.manifest['nodes']['count']

    @property
    def element_width(self):
        return len(self.elements) // self.manifest['elements']['count']

    @property
    def material_runs(self):
        return tuple((record['name'], record['first_element'], record['count'])
                     for record in self.manifest['material_regions'])

    def region_sides(self, name):
        """Yield (element, local side) pairs for a saved analysis region."""
        for member in self.manifest.get('analysis_regions', {})[name]:
            sides = self.boundary[member]
            for i in range(0, len(sides), 2):
                yield sides[i], sides[i + 1]


def _object(value, label):
    if not isinstance(value, dict):
        raise MeshError(f'Expected an object for {label}.')
    return value


def _count(record, label):
    value = record.get('count')
    if type(value) is not int or value <= 0:
        raise MeshError(f'{label} must declare a positive integer record count.')
    return value


def _name(record, label):
    value = record.get('name')
    if not isinstance(value, str) or not value:
        raise MeshError(f'{label} must declare a name.')
    return value


def _records(manifest, key):
    value = manifest.get(key)
    if not isinstance(value, list) or not value:
        raise MeshError(f'{key} must declare a nonempty array.')
    return [_object(record, key) for record in value]


def _require_entry(inventory, used, record, size):
    name = record.get('file')
    if (not isinstance(name, str) or name in used or name not in inventory
            or inventory[name].file_size != size):
        raise MeshError(f'Unexpected filename or byte length for mesh member {name!r}.')
    used.add(name)
    return name


def _packed(archive, name, typecode, item_size):
    size = archive.getinfo(name).file_size
    values = array(typecode)
    if values.itemsize != item_size:
        raise MeshError('The platform does not provide the required packed mesh types.')
    if size % item_size:
        raise MeshError(f'Misaligned bytes in mesh member {name!r}.')
    # The manifest and ZIP lengths have already been checked against the
    # decoded data budget. Allocate exactly once and stream into that buffer.
    values = array(typecode, [0]) * (size // item_size)
    with archive.open(name) as source, memoryview(values).cast('B') as data:
        position = 0
        while position < size:
            written = source.readinto(data[position:position + _READ_BLOCK_BYTES])
            if not written:
                raise MeshError(f'Unexpected decoded byte length for mesh member {name!r}.')
            position += written
        if source.read(1):
            raise MeshError(f'Unexpected decoded byte length for mesh member {name!r}.')
    if byteorder != 'little':
        values.byteswap()
    return values


def _validate_shared_midpoints(edge_by_node):
    """Verify one midside ID per unordered corner pair with packed lists."""
    heads = array('I', [0]) * len(edge_by_node)
    for node, edge in enumerate(edge_by_node):
        if edge in (0, _CORNER_MARK):
            continue
        first, last = edge >> 32, edge & _NODE_MASK
        # The bucket already records the first corner. Reuse those bits for
        # the previous midside node in this bucket.
        edge_by_node[node] = (heads[first] << 32) | last
        heads[first] = node+1
    for first, head in enumerate(heads, 1):
        while head:
            edge = edge_by_node[head-1]
            last = edge & _NODE_MASK
            # Last is always a corner. Its slot cannot be part of a midside list.
            if edge_by_node[last] == first:
                raise MeshError('A shared tet10 edge uses more than one midside node ID.')
            edge_by_node[last] = first
            head = edge >> 32


def _validate_topology(points, elements, width, boundary):
    node_count = len(points) // 3
    tet10 = width == 10
    if tet10 and node_count > _NODE_MASK:
        raise MeshError('Mesh node count exceeds the packed topology limit.')
    edge_by_node = array('Q', [0]) * node_count if tet10 else None
    for offset in range(0, len(elements), width):
        cell = elements[offset:offset + width]
        if max(cell) >= node_count or len(set(cell)) != width:
            raise MeshError('A tetrahedron has invalid node connectivity.')
        corner_ids = cell[:4]
        corners = [_point(points, index) for index in corner_ids]
        jacobian = _jacobian(*corners)
        if not isfinite(jacobian) or jacobian <= 0:
            raise MeshError('A tetrahedron has a nonpositive or nonfinite corner Jacobian.')
        if tet10:
            for corner in corner_ids:
                if edge_by_node[corner] not in (0, _CORNER_MARK):
                    raise MeshError('A tet10 node is used as both a corner and a midside node.')
                edge_by_node[corner] = _CORNER_MARK
            for index, (first, last) in zip(cell[4:], TET_EDGES):
                u, v = corner_ids[first], corner_ids[last]
                if v < u:
                    u, v = v, u
                key = (u << 32) | v
                previous = edge_by_node[index]
                if previous == _CORNER_MARK:
                    raise MeshError('A tet10 node is used as both a corner and a midside node.')
                if previous and previous != key:
                    raise MeshError('A tet10 midside node ID is used on different edges.')
                edge_by_node[index] = key
                edge = zip(corners[first], corners[last], _point(points, index))
                if any(abs(q - (a + (b - a) * .5)) > max(abs(b - a) * 1e-10,
                           max(abs(a), abs(b)) * 1e-14) for a, b, q in edge):
                    raise MeshError('A tet10 midside node does not conform to its straight edge.')
    if tet10:
        _validate_shared_midpoints(edge_by_node)
        del edge_by_node
    # One bit per tetrahedron side is enough to detect duplicate records.
    marked = bytearray((len(elements) // width + 1) // 2)
    for sides in boundary.values():
        for offset in range(0, len(sides), 2):
            element, side = sides[offset:offset + 2]
            if element >= len(elements) // width or side >= 4:
                raise MeshError('A boundary group references an invalid element side.')
            entry, bit = divmod(4 * element + side, 8)
            mask = 1 << bit
            if marked[entry] & mask:
                raise MeshError('An element side occurs in more than one CAD boundary record.')
            marked[entry] |= mask


def _read_archive(archive, max_bytes):
    entries = archive.infolist()
    if not 1 <= len(entries) <= _MAX_MEMBERS:
        raise MeshError('Mesh archive member count is outside its budget.')
    inventory = {info.filename: info for info in entries}
    if len(inventory) != len(entries):
        raise MeshError('Duplicate members in mesh archive.')
    if any(info.is_dir() for info in entries) or sum(info.file_size for info in entries) > max_bytes:
        raise MeshError('Mesh archive exceeds its decoded data budget or contains directories.')
    header = inventory.get('manifest.json')
    if header is None or not 1 <= header.file_size <= _MAX_MANIFEST_BYTES:
        raise MeshError('Mesh archive has a missing or oversized manifest.')
    manifest = _object(json.loads(archive.read(header)), 'manifest')
    if (manifest.get('schema') != SCHEMA or manifest.get('coordinate_frame') != 'document_world'
            or manifest.get('length_unit') != 'mm'):
        raise MeshError('Unsupported volume mesh schema, units or coordinate frame.')
    nodes = _object(manifest.get('nodes'), 'nodes')
    elements = _object(manifest.get('elements'), 'elements')
    width = _WIDTHS.get(elements.get('type'))
    if width is None:
        raise MeshError('The volume mesh must declare tet4 or tet10 connectivity.')
    element_count = _count(elements, 'elements')
    used = {'manifest.json'}
    node_file = _require_entry(inventory, used, nodes, _count(nodes, 'nodes') * 24)
    cell_file = _require_entry(inventory, used, elements, element_count * width * 4)
    boundary_files = {}
    for group in _records(manifest, 'boundary_groups'):
        name = _name(group, 'boundary group')
        if name in boundary_files or group.get('location') not in ('exterior', 'interface'):
            raise MeshError('Duplicate boundary group or unsupported group location.')
        boundary_files[name] = _require_entry(inventory, used, group, _count(group, 'boundary group') * 8)
    if used != inventory.keys():
        raise MeshError('The mesh manifest does not declare every ZIP member.')
    cursor = 0
    for region in _records(manifest, 'material_regions'):
        _name(region, 'material region')
        first = region.get('first_element')
        if type(first) is not int or first != cursor:
            raise MeshError('Material runs must cover elements without overlap or gaps.')
        cursor += _count(region, 'material region')
    if cursor != element_count:
        raise MeshError('Material runs must cover all elements.')
    aliases = _object(manifest.get('analysis_regions', {}), 'analysis_regions')
    for name, members in aliases.items():
        if (not name or not isinstance(members, list) or not members
                or any(not isinstance(member, str) or member not in boundary_files for member in members)
                or len(set(members)) != len(members)):
            raise MeshError(f'Unknown or repeated CAD boundary in analysis region {name!r}.')
    points = _packed(archive, node_file, 'd', 8)
    if not all(map(isfinite, points)):
        raise MeshError('Mesh contains a nonfinite node coordinate.')
    elements = _packed(archive, cell_file, 'I', 4)
    boundary = {name: _packed(archive, entry, 'I', 4) for name, entry in boundary_files.items()}
    _validate_topology(points, elements, width, boundary)
    return manifest, points, elements, boundary


def read_native(path, *, expected_sha256=None, max_bytes=64 * 1024 * 1024):
    """Read and validate a mesh artifact without FreeCAD or a solver installed."""
    if type(max_bytes) is not int or max_bytes <= 0:
        raise MeshError('max_bytes must be a positive integer.')
    file = Path(path)
    try:
        if not 0 < file.stat().st_size <= _MAX_ARCHIVE_BYTES:
            raise MeshError('Mesh archive exceeds its encoded file budget.')
        with file.open('rb') as stream:
            digest = file_digest(stream, 'sha256').hexdigest()
            if expected_sha256 is not None and digest != expected_sha256:
                raise MeshError('Mesh artifact SHA-256 does not match the expected value.')
            stream.seek(0)
            with ZipFile(stream) as archive:
                manifest, points, elements, boundary = _read_archive(archive, max_bytes)
    except MeshError:
        raise
    except (OSError, RuntimeError, BadZipFile, TypeError, ValueError) as error:
        raise MeshError(f'Invalid mesh artifact: {error}') from error
    return NativeMesh(digest, manifest, points, elements, boundary)


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mesh')
    parser.add_argument('--sha256')
    args = parser.parse_args()
    mesh = read_native(args.mesh, expected_sha256=args.sha256)
    print(json.dumps({'sha256': mesh.sha256, 'manifest': mesh.manifest}, indent=2))


if __name__ == '__main__':
    main()
