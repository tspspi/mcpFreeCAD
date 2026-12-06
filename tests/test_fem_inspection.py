from array import array

import pytest

from mcpfreecad.fem.inspection import scalar_values, summarize
from mcpfreecad.fem.quantities import ContractError
from mcpfreecad.volume_mesh.export import boundary_sides, write_native
from mcpfreecad.volume_mesh.handoff import read_native
from mcpfreecad.volume_mesh.sweep import sweep


def test_region_summary_preserves_original_samples(tmp_path):
    mesh = sweep((0, 0, 0, 3, 0, 0, 0, 3, 0), (0, 1, 2),
                 {(0, 1): 'side1', (1, 2): 'side2', (0, 2): 'side3'},
                 (0, 0, 2), caps=('base', 'top'), material_region='steel', order=2, layers=2)
    path = tmp_path/'mesh.zip'
    write_native(path, mesh, boundary_sides(mesh), {'analysis_regions': {'support': ['base'], 'load': ['top']}})
    mesh = read_native(path)
    field = {'id': 'temperature', 'quantity': 'thermal.temperature', 'unit': 'K',
             'components': ['value'], 'shape': [mesh.node_count, 1], 'dtype': 'f64le',
             'association': 'node', 'domain': {'kind': 'mesh', 'sha256': mesh.sha256},
             'axes': [{'id': 'node', 'kind': 'entity', 'count': mesh.node_count}]}
    values = array('d', (300+z for z in mesh.points[2::3]))
    summary = summarize(field, values, mesh=mesh, region={'kind': 'boundary_region', 'name': 'load'})
    assert summary['minimum'] == summary['maximum'] == 302
    assert summary['mean'] == pytest.approx(302)
    assert mesh.points[3*summary['minimum_at']['node']+2] == 2
    volume = summarize(field, values, mesh=mesh, region={'kind': 'material_region', 'name': 'steel'})
    assert volume['sample_count'] == mesh.node_count
    assert volume['minimum'] == 300 and volume['maximum'] == 302
    with pytest.raises(ContractError, match='exact field mesh'):
        summarize({**field, 'domain': {'kind': 'mesh', 'sha256': 'a'*64}}, values,
                  mesh=mesh, region={'kind': 'boundary_region', 'name': 'load'})


def test_vector_and_complex_scalar_reductions():
    field = {'components': ['x', 'y', 'z'], 'dtype': 'f64le'}
    values, component = scalar_values(field, array('d', [3, 4, 0, 1, 2, 2]))
    assert component == 'magnitude' and values.tolist() == [5, 3]
    field = {'components': ['value'], 'dtype': 'c128le'}
    with pytest.raises(ContractError, match='explicit projection'):
        scalar_values(field, array('d', [3, 4]))
    assert scalar_values(field, array('d', [3, 4]), complex_projection='magnitude')[0].tolist() == [5]
