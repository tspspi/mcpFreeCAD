import pytest

from mcpfreecad.fem.contracts import ANALYSIS_SCHEMA, canonical_constant, field_byte_length, validate_analysis
from mcpfreecad.fem.quantities import (
    ContractError, FORCE, LENGTH, Quantity, TEMPERATURE, Unit, standard_registry,
)


def test_quantity_units_convert_coherently_and_distinguish_absolute_temperature():
    registry = standard_registry()
    assert registry.convert(1000, 'mm', 'm') == 1
    assert registry.convert(200, 'GPa', 'MPa') == 200000
    assert registry.convert(20, 'degC', 'K') == pytest.approx(293.15)
    assert registry.convert(20, 'delta_degC', 'delta_K') == 20
    with pytest.raises(ContractError, match='semantics'):
        registry.convert(20, 'degC', 'delta_K')
    with pytest.raises(ContractError, match='incompatible'):
        registry.convert(1, 'N', 'Pa')
    with pytest.raises(ContractError):
        registry.convert(float('nan'), 'm', 'mm')


def test_independent_registry_supports_adapters_registering_new_quantities():
    registry = standard_registry()
    unit = Unit('kN', FORCE, 1000)
    registry.register_unit(unit)
    quantity = Quantity('custom.reaction', FORCE, 'N', 'complex_vector', ('x', 'y', 'z'),
                        'Complex support reaction', 'extensive', revision=2)
    registry.register_quantity(quantity)
    value = canonical_constant({'quantity': 'custom.reaction', 'quantity_revision': 2, 'unit': 'kN',
                                'value': [[1, -2], [0, 0], [3, .5]]}, registry)
    assert value['value'] == [[1000, -2000], [0, 0], [3000, 500]]
    assert value['unit'] == 'N'
    with pytest.raises(ContractError, match='already registered'):
        registry.register_quantity(quantity)
    with pytest.raises(ContractError, match='Unknown quantity'):
        standard_registry().quantity('custom.reaction', 2)
    with pytest.raises(ContractError, match='canonical SI'):
        registry.register_quantity(Quantity('custom.bad', LENGTH, 'mm', 'scalar', ('value',), 'Length', 'intensive'))


def test_analysis_normalizes_constants_and_retains_field_dependencies():
    registry = standard_registry()
    mesh = {'id': 'part', 'sha256': 'a' * 64}
    force = {'id': 'load', 'port': 'force', 'target': {'mesh': 'part', 'kind': 'boundary_region', 'name': 'tip'},
             'data': {'kind': 'constant', 'quantity': 'mechanics.force', 'unit': 'N', 'value': [10, 0, 0]}}
    temperature = {'id': 'temperature', 'port': 'temperature', 'target': {'mesh': 'part', 'kind': 'domain'},
                   'data': {'kind': 'field', 'quantity': 'thermal.temperature', 'unit': 'K',
                            'result_sha256': 'b' * 64, 'field': 'temperature'}}
    analysis = {'schema': ANALYSIS_SCHEMA, 'id': 'case', 'study_family': 'mechanical',
                'meshes': [mesh], 'inputs': [force, temperature]}
    result = validate_analysis(analysis, registry)
    assert result['inputs'][0]['data']['value'] == [10., 0., 0.]
    assert result['inputs'][1] == temperature
    assert 'quantity_revision' not in force['data']
    with pytest.raises(ContractError, match='Duplicate input'):
        validate_analysis({**analysis, 'inputs': [force, force]}, registry)
    with pytest.raises(ContractError, match='unknown mesh'):
        validate_analysis({**analysis, 'meshes': []}, registry)


def test_field_shape_associations_and_complex_representation():
    registry = standard_registry()
    registry.register_quantity(Quantity('custom.mode', LENGTH, 'm', 'complex_vector', ('x', 'y', 'z'),
                                        'Complex displacement mode', 'intensive'))
    field = {'id': 'mode', 'quantity': 'custom.mode', 'unit': 'm', 'frame': 'document_world',
             'association': 'node', 'domain': {'kind': 'mesh', 'id': 'part', 'sha256': 'a' * 64},
             'components': ['x', 'y', 'z'], 'shape': [5, 8, 3], 'dtype': 'c128le',
             'axes': [{'id': 'modes', 'kind': 'mode', 'count': 5}, {'id': 'nodes', 'kind': 'entity', 'count': 8}]}
    assert field_byte_length(field, registry) == 5 * 8 * 3 * 16
    with pytest.raises(ContractError, match='type'):
        field_byte_length({**field, 'dtype': 'f64le'}, registry)
    with pytest.raises(ContractError, match='counts'):
        field_byte_length({**field, 'shape': [5, 7, 3]}, registry)
    with pytest.raises(ContractError, match='component'):
        field_byte_length({**field, 'components': ['z', 'y', 'x']}, registry)

    particles = {**field, 'domain': {'kind': 'particle_collection', 'id': 'cloud'},
                 'association': 'particle', 'shape': [8, 3],
                 'axes': [{'id': 'particles', 'kind': 'entity', 'count': 8}]}
    assert field_byte_length(particles, registry) == 8 * 3 * 16


def test_absolute_temperature_requires_explicit_quantity_semantics():
    registry = standard_registry()
    with pytest.raises(ContractError, match='incompatible'):
        canonical_constant({'quantity': 'thermal.temperature', 'unit': 'delta_K', 'value': 20}, registry)
    with pytest.raises(ContractError, match='exactly one component'):
        Quantity('custom.scalar', TEMPERATURE, 'K', 'scalar', ('x', 'y'), 'Temp', 'intensive')


def test_explicit_time_frequency_mode_and_phase_axes():
    registry = standard_registry()
    field = {'id':'temperature','quantity':'thermal.temperature','unit':'K',
             'frame':'document_world','association':'node','domain':{'kind':'mesh','id':'body','sha256':'a'*64},
             'components':['value'],'shape':[3,2,1],'dtype':'f64le',
             'axes':[{'id':'time','kind':'time','count':3,'unit':'ms','sample_values':[0,10,25]},
                     {'id':'node','kind':'entity','count':2}]}
    assert field_byte_length(field, registry) == 48
    for axis in (
        {'kind':'time','unit':'mm','sample_values':[0,1,2]},
        {'kind':'time','unit':'s','sample_values':[0,2,1]},
        {'kind':'mode','unit':'1','sample_values':[0,1.5,2]},
        {'kind':'frequency','unit':'Hz','sample_values':[-1,0,1]},
        {'kind':'phase','unit':'deg','sample_values':[0,90]},
    ):
        with pytest.raises(ContractError):
            field_byte_length({**field,'axes':[{**field['axes'][0],**axis},field['axes'][1]]},registry)
    for axis in (
        {'kind':'frequency','unit':'kHz','sample_values':[0,1,2]},
        {'kind':'mode','unit':'1','sample_values':[1,3,7]},
        {'kind':'phase','unit':'deg','sample_values':[0,90,180]},
    ):
        assert field_byte_length({**field,'axes':[{**field['axes'][0],**axis},field['axes'][1]]},registry)==48
