from array import array
import json
from zipfile import ZipFile

import pytest

from mcpfreecad.fem.contracts import RESULT_SCHEMA
from mcpfreecad.fem.quantities import ContractError, LENGTH, Quantity, standard_registry
from mcpfreecad.fem.results import read_result, write_result


@pytest.fixture
def artifact(tmp_path):
    registry = standard_registry()
    registry.register_quantity(Quantity('custom.mode', LENGTH, 'm', 'complex_vector', ('x', 'y', 'z'),
                                        'Complex displacement mode', 'intensive'))
    domain = {'kind': 'mesh', 'id': 'part', 'sha256': 'a' * 64}
    field = {'id': 'temperature', 'quantity': 'thermal.temperature', 'unit': 'K',
             'frame': 'document_world', 'association': 'node', 'domain': domain,
             'components': ['value'], 'shape': [2, 1], 'dtype': 'f64le',
             'axes': [{'id': 'node', 'kind': 'entity', 'count': 2}]}
    mode = {**field, 'id': 'mode', 'quantity': 'custom.mode', 'unit': 'm',
            'dtype': 'c64le', 'shape': [2, 3], 'components': ['x', 'y', 'z']}
    manifest = {'schema': RESULT_SCHEMA, 'id': 'r1', 'analysis_sha256': 'b' * 64,
                'backend': {'id': 'reference', 'version': '1', 'adapter_revision': '1'},
                'status': 'completed', 'fields': [field, mode]}
    values = {'temperature': array('d', [273.15, 300]), 'mode': array('f', range(12))}
    path = tmp_path / 'result.zip'
    digest = write_result(path, manifest, values, registry)
    return path, digest, manifest, values, registry


def test_result_standalone_metadata_and_selected_fields(artifact):
    path, digest, _, values, _ = artifact
    actual, manifest, loaded = read_result(path, expected_sha256=digest)
    assert actual == digest and not loaded
    assert len(manifest['definitions']['quantities']) == 2
    _, _, loaded = read_result(path, field_ids=['mode', 'temperature'])
    assert loaded == values
    _, _, window = read_result(path, field_ids=['mode'], field_windows={'mode': (1, 1)})
    assert window['mode'] == values['mode'][6:12]
    with pytest.raises(ContractError, match='window'):
        read_result(path, field_ids=['mode'], field_windows={'mode': (1, 2)})
    with pytest.raises(ContractError, match='SHA-256'):
        read_result(path, expected_sha256='0' * 64)
    with pytest.raises(ContractError, match='Unknown result field'):
        read_result(path, field_ids=['unknown'])
    with pytest.raises(ContractError, match='budget'):
        read_result(path, max_bytes=100)


def test_failed_write_preserves_previous_artifact(artifact):
    path, digest, manifest, values, registry = artifact
    with pytest.raises(ContractError, match='storage type or size'):
        write_result(path, manifest, {**values, 'temperature': array('d', [1])}, registry)
    assert read_result(path)[0] == digest
    assert not list(path.parent.glob('.result-*'))
    with pytest.raises(ContractError, match='nonfinite'):
        write_result(path, manifest, {**values, 'temperature': array('d', [1, float('nan')])}, registry)
    assert read_result(path)[0] == digest
    assert write_result(path, manifest, values, registry) == digest


@pytest.mark.parametrize('defect', ['data', 'size', 'extra', 'definition'])
def test_result_rejects_malformed_archive(artifact, tmp_path, defect):
    path, _, _, _, _ = artifact
    with ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    manifest = json.loads(members['manifest.json'])
    field = manifest['fields'][0]['file']
    if defect == 'data':
        members[field] = b'\0' * len(members[field])
    elif defect == 'size':
        members[field] = members[field][:-1]
    elif defect == 'extra':
        members['undeclared'] = b'extra'
    else:
        manifest['definitions']['units'][0]['scale'] = 2
        members['manifest.json'] = json.dumps(manifest)
    broken = tmp_path / 'broken.zip'
    with ZipFile(broken, 'w') as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    with pytest.raises(ContractError):
        read_result(broken, field_ids=['temperature'])


def test_explicit_axis_coordinates_survive_standalone_readback(artifact):
    from mcpfreecad.fem.quantities import Unit
    from mcpfreecad.fem.results import result_registry
    path, _, manifest, values, registry = artifact
    registry.register_unit(Unit('us', (0,0,1,0,0,0,0), 1e-6))
    manifest['fields'][0]['axes'] = [{'id':'time','kind':'time','count':2,'unit':'us',
                                      'sample_values':[0,250]}]
    manifest['fields'][0]['association'] = 'global'
    digest = write_result(path,manifest,values,registry)
    _, restored, loaded = read_result(path,expected_sha256=digest,field_ids=['temperature'])
    assert restored['fields'][0]['axes'][0]['sample_values'] == [0,250]
    assert result_registry(restored).convert(250,'us','s') == pytest.approx(.00025)
    assert loaded['temperature'] == values['temperature']


def test_sparse_and_ragged_auxiliary_members_roundtrip(artifact):
    from mcpfreecad.fem.results import read_result_auxiliary
    from mcpfreecad.fem.inspection import scalar_values
    path, _, manifest, values, registry=artifact
    sparse=manifest['fields'][0]
    sparse['layout']={'kind':'sparse','domain_count':100,'validity':True}
    ragged=manifest['fields'][1]
    ragged['domain']={'kind':'particle_collection','id':'cloud'}
    ragged['association']='particle'
    ragged['layout']={'kind':'ragged','track_count':3,'track_ids':True}
    ragged['axes']=[{'id':'time','kind':'time','count':2,'unit':'s','packed_samples':True}]
    aux={'temperature':{'entity_ids':array('Q',[4,90]),'validity':array('B',[1,0])},
         'mode':{'offsets':array('Q',[0,1,1,2]),'track_ids':array('Q',[7,8,12]),
                 'axis:time':array('d',[.1,.0])}}
    identity=write_result(path,manifest,values,registry,auxiliary=aux)
    _,restored,loaded=read_result(path,expected_sha256=identity,field_ids=['temperature','mode'])
    assert loaded==values
    for field,members in aux.items():
        for key,expected in members.items():
            assert read_result_auxiliary(path,field,key,expected_sha256=identity)==expected
    assert read_result_auxiliary(path,'temperature','entity_ids',first=1,count=1)==array('Q',[90])
    assert restored['fields'][0]['layout']['domain_count']==100
    with pytest.raises(ContractError,match='dense unmasked'):
        scalar_values(restored['fields'][0],loaded['temperature'])
    with pytest.raises(ContractError,match='Auxiliary data differs'):
        write_result(path,manifest,values,registry)
    for key,replacement in [('entity_ids',array('Q',[90,4])),('validity',array('B',[1,2]))]:
        with pytest.raises(ContractError):
            write_result(path,manifest,values,registry,auxiliary={**aux,'temperature':{**aux['temperature'],key:replacement}})
    with pytest.raises(ContractError,match='offsets'):
        write_result(path,manifest,values,registry,auxiliary={**aux,'mode':{**aux['mode'],'offsets':array('Q',[0,2,1,2])}})
    assert read_result(path)[0]==identity


def test_packed_time_axis_window_and_digest(artifact,tmp_path):
    from mcpfreecad.fem.results import read_result_auxiliary
    path,_,manifest,values,registry=artifact
    field=manifest['fields'][0]
    field['axes']=[{'id':'time','kind':'time','count':2,'unit':'s','packed_samples':True}]
    field['association']='global'
    aux={'temperature':{'axis:time':array('d',[0,.25])}}
    identity=write_result(path,manifest,values,registry,auxiliary=aux)
    assert read_result_auxiliary(path,'temperature','axis:time',first=1,count=1)==array('d',[.25])
    with pytest.raises(ContractError,match='strictly increase'):
        write_result(path,manifest,values,registry,auxiliary={'temperature':{'axis:time':array('d',[1,0])}})
    with ZipFile(path) as archive:
        members={name:archive.read(name) for name in archive.namelist()}
    metadata=json.loads(members['manifest.json'])
    key=metadata['fields'][0]['auxiliary']['axis:time']['file']
    members[key]=array('d',[0,.5]).tobytes()
    broken=tmp_path/'broken-aux.zip'
    with ZipFile(broken,'w') as archive:
        for name,data in members.items():
            archive.writestr(name,data)
    with pytest.raises(ContractError,match='digest'):
        read_result_auxiliary(broken,'temperature','axis:time')


def test_empty_sparse_field_represents_no_stored_samples(artifact):
    from mcpfreecad.fem.results import read_result_auxiliary
    path,_,manifest,values,registry=artifact
    field=manifest['fields'][0]
    field['shape']=[0,1]
    field['axes']=[{**field['axes'][0],'count':0}]
    field['layout']={'kind':'sparse','domain_count':12}
    values['temperature']=array('d')
    identity=write_result(path,manifest,values,registry,
                          auxiliary={'temperature':{'entity_ids':array('Q')}})
    assert read_result(path,field_ids=['temperature'],expected_sha256=identity)[2]['temperature']==array('d')
    assert read_result_auxiliary(path,'temperature','entity_ids')==array('Q')
