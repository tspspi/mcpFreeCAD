from array import array
from collections import Counter
import json
from io import BytesIO
from sys import byteorder
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from mcpfreecad.volume_mesh.export import boundary_sides, write_native
from mcpfreecad.volume_mesh.handoff import _packed, _validate_topology, read_native
from mcpfreecad.volume_mesh.sweep import Limits, MeshError, encode_volume, sweep


@pytest.fixture
def artifact(tmp_path):
    mesh = sweep((0, 0, 0, 3, 0, 0, 0, 3, 0), (0, 1, 2),
                 {(0, 1): 'Face3', (1, 2): 'Face4', (0, 2): 'Face5'},
                 (0, 0, 2), caps=('Face1', 'Face2'), material_region='block', order=2)
    src = tmp_path / 'good.zip'
    write_native(src, mesh, boundary_sides(mesh), {'analysis_regions': {'support': ['Face1', 'Face3']}})
    return src


def test_native_handoff_reads_packed_fields_and_resolves_named_region(artifact):
    mesh = read_native(artifact)
    assert len(mesh.sha256) == 64
    assert len(mesh.points) == mesh.manifest['nodes']['count'] * 3
    assert len(mesh.elements) == mesh.manifest['elements']['count'] * 10
    assert list(mesh.region_sides('support')) == [
        pair for name in ('Face1', 'Face3') for pair in zip(mesh.boundary[name][::2], mesh.boundary[name][1::2])
    ]
    with pytest.raises(MeshError, match='SHA-256'):
        read_native(artifact, expected_sha256='0' * 64)
    with pytest.raises(MeshError, match='decoded data budget'):
        read_native(artifact, max_bytes=100)


@pytest.mark.parametrize("payload", [bytes(8), bytes(24)])
def test_packed_reader_rejects_decoded_length_mismatch(payload):
    archive = SimpleNamespace(getinfo=lambda name: SimpleNamespace(file_size=16),
                              open=lambda name: BytesIO(payload))
    with pytest.raises(MeshError, match='Unexpected decoded byte length'):
        _packed(archive, 'points.f64le', 'd', 8)


def test_native_handoff_rejects_split_quadratic_edge(artifact, tmp_path):
    with ZipFile(artifact) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(contents['manifest.json'])
    node_record = manifest['nodes']
    cell_file = manifest['elements']['file']
    elements = array('I')
    elements.frombytes(contents[cell_file])
    if byteorder != 'little':
        elements.byteswap()
    midsides = [i for i in range(len(elements)) if i % 10 >= 4]
    counts = Counter(elements[i] for i in midsides)
    position = next(i for i in midsides if counts[elements[i]] > 1)
    start = elements[position]*24
    contents[node_record['file']] += contents[node_record['file']][start:start+24]
    elements[position] = node_record['count']
    node_record['count'] += 1
    if byteorder != 'little':
        elements.byteswap()
    contents[cell_file] = elements.tobytes()
    contents['manifest.json'] = json.dumps(manifest)
    broken = tmp_path / 'split-edge.zip'
    with ZipFile(broken, 'w') as archive:
        for name, value in contents.items():
            archive.writestr(name, value)
    with pytest.raises(MeshError, match='shared tet10 edge uses more than one midside node ID'):
        read_native(broken)


def test_quadratic_topology_rejects_reusing_a_midpoint_on_two_edges():
    points = array('d', (-1, 0, 0, 1, 0, 0, 0, 1, 1, 0, -1, 1,
                          0, -1, 0, 0, 1, 0, 1, 0, -1, -1, 0, -1))
    mesh = encode_volume(points, ((0, 1, 2, 3), (4, 5, 6, 7)), 2, {}, (('region', 0, 2),), {},
                         order=2, limits=Limits(), min_size=None, max_size=None)
    _validate_topology(mesh.points, mesh.elements, 10, {})
    mesh.elements[14] = mesh.elements[4]
    with pytest.raises(MeshError, match='midside node ID is used on different edges'):
        _validate_topology(mesh.points, mesh.elements, 10, {})


@pytest.mark.parametrize(('defect', 'message'), [
    ('length', 'byte length'),
    ('unknown_group', 'Unknown or repeated CAD boundary'),
    ('bad_node', 'invalid node connectivity'),
    ('inverted', 'nonpositive'),
    ('unmapped_material', 'without overlap or gaps'),
    ('extra_member', 'does not declare every ZIP member'),
])
def test_native_handoff_rejects_malformed_meshes(artifact, tmp_path, defect, message):
    with ZipFile(artifact) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(contents['manifest.json'])
    filename = manifest['elements']['file']
    if defect == 'length':
        contents[filename] = contents[filename][:-1]
    elif defect == 'unknown_group':
        manifest['analysis_regions']['support'] = ['Face123']
    elif defect in ('bad_node', 'inverted'):
        data = bytearray(contents[filename])
        if defect == 'bad_node':
            data[:4] = (2**32-1).to_bytes(4, 'little')
        else:
            data[:8] = data[4:8] + data[:4]
        contents[filename] = bytes(data)
    elif defect == 'unmapped_material':
        manifest['material_regions'][0]['first_element'] = 1
    else:
        contents['unknown.txt'] = b'unknown'
    contents['manifest.json'] = json.dumps(manifest)
    broken = tmp_path / 'bad.zip'
    with ZipFile(broken, 'w') as archive:
        for name, value in contents.items():
            archive.writestr(name, value)
    with pytest.raises(MeshError, match=message):
        read_native(broken)
