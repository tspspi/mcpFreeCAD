"""Versioned, solver-independent analysis and field descriptions."""

import re
from math import prod, isfinite

from .quantities import ContractError


ANALYSIS_SCHEMA = 'mcpfreecad.fem.analysis.v1'
RESULT_SCHEMA = 'mcpfreecad.fem.result.v1'
CAPABILITIES_SCHEMA = 'mcpfreecad.fem.capabilities.v1'
STUDY_SCHEMA = 'mcpfreecad.fem.study.v1'


def object_record(value, label):
    if not isinstance(value, dict):
        raise ContractError(f'{label} must be an object.')
    return value


def identifier(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ContractError(f'{label} must be a nonempty string.')
    return value


def digest(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
        raise ContractError(f'{label} must be a lowercase SHA-256 digest.')
    return value


def record_list(value, label):
    if not isinstance(value, list):
        raise ContractError(f'{label} must be an array.')
    return [object_record(record, label) for record in value]


def quantity_reference(record, registry):
    revision = record.get('quantity_revision', 1)
    if type(revision) is not int or revision < 1:
        raise ContractError('Quantity revision must be a positive integer.')
    return registry.quantity(record.get('quantity'), revision)


def canonical_constant(record, registry):
    """Validate a typed constant and convert its components to canonical SI."""
    quantity = quantity_reference(record, registry)
    unit = registry.compatible_unit(quantity, record.get('unit'))
    value = record.get('value')
    scalar = quantity.value_type.endswith('scalar')
    components = [value] if scalar else value
    if not isinstance(components, list) or len(components) != len(quantity.components):
        raise ContractError(f'{quantity.identifier} requires {len(quantity.components)} components.')
    if quantity.value_type.startswith('complex_'):
        if unit.offset:
            raise ContractError('An affine temperature conversion cannot be used for complex values.')
        converted = []
        for component in components:
            if not isinstance(component, list) or len(component) != 2:
                raise ContractError('A complex component is a real and imaginary pair.')
            converted.append([registry.convert(part, unit.symbol, quantity.unit) for part in component])
    else:
        converted = [registry.convert(component, unit.symbol, quantity.unit) for component in components]
    return {**record, 'quantity_revision': quantity.revision, 'unit': quantity.unit,
            'value': converted[0] if scalar else converted}


def validate_analysis(record, registry):
    """Validate an analysis definition and canonicalize its constant inputs.

    Adapter-specific port requirements and mesh region existence are checked
    by the runner after resolving the named discretizations.
    """
    object_record(record, 'Analysis')
    if record.get('schema') != ANALYSIS_SCHEMA:
        raise ContractError('Unsupported analysis schema.')
    identifier(record.get('id'), 'Analysis ID')
    identifier(record.get('study_family'), 'Study family')
    meshes = record_list(record.get('meshes'), 'Analysis meshes')
    mesh_ids = set()
    for mesh in meshes:
        name = identifier(mesh.get('id'), 'Mesh ID')
        digest(mesh.get('sha256'), 'Mesh identity')
        if name in mesh_ids:
            raise ContractError(f'Duplicate mesh ID {name!r}.')
        mesh_ids.add(name)
    inputs = []
    input_ids = set()
    for binding in record_list(record.get('inputs'), 'Analysis inputs'):
        name = identifier(binding.get('id'), 'Input ID')
        identifier(binding.get('port'), 'Input port')
        if name in input_ids:
            raise ContractError(f'Duplicate input ID {name!r}.')
        input_ids.add(name)
        target = object_record(binding.get('target'), 'Input target')
        mesh = target.get('mesh')
        if not isinstance(mesh, str) or mesh not in mesh_ids:
            raise ContractError('Input target references an unknown mesh.')
        if target.get('kind') not in ('domain', 'material_region', 'boundary_region'):
            raise ContractError('Unknown input target kind.')
        if target['kind'] != 'domain':
            identifier(target.get('name'), 'Target region')
        value = object_record(binding.get('data'), 'Input data')
        kind = value.get('kind')
        if kind == 'constant':
            value = canonical_constant(value, registry)
        elif kind == 'field':
            quantity = quantity_reference(value, registry)
            registry.compatible_unit(quantity, value.get('unit'))
            digest(value.get('result_sha256'), 'Input result identity')
            identifier(value.get('field'), 'Input field ID')
        else:
            raise ContractError('Unsupported input data representation.')
        inputs.append({**binding, 'data': value})
    object_record(record.get('settings', {}), 'Solve settings')
    return {**record, 'inputs': inputs}


def validate_axis_samples(axis, registry):
    """Validate explicit independent-axis coordinates in their declared unit.

    Legacy implicit axes are still valid; consumers must not infer physical
    sample coordinates from their indices.
    """
    samples = axis.get('sample_values')
    kind = axis['kind']
    if axis.get('packed_samples'):
        canonical = {'time':'s', 'frequency':'Hz', 'phase':'rad', 'mode':'1'}.get(kind)
        unit = registry.unit(axis.get('unit'))
        if canonical is not None:
            registry.convert(0,unit.symbol,canonical)
        if kind=='mode' and unit.symbol!='1':
            raise ContractError('Mode indices require unit 1.')
    if samples is None:
        if 'unit' in axis:
            registry.unit(axis['unit'])
        return
    if (not isinstance(samples, list) or len(samples) != axis['count']
            or any(type(value) not in (int, float) or not isfinite(value) for value in samples)):
        raise ContractError('Explicit axis samples must be finite and match the axis count.')
    unit = registry.unit(axis.get('unit'))
    canonical = {'time':'s', 'frequency':'Hz', 'phase':'rad', 'mode':'1'}.get(kind)
    if canonical is not None:
        registry.convert(0, unit.symbol, canonical)
    if kind in ('time', 'frequency', 'mode') and any(b <= a for a,b in zip(samples,samples[1:])):
        raise ContractError('Time, frequency and mode coordinates must strictly increase.')
    if kind == 'frequency' and any(value < 0 for value in samples):
        raise ContractError('Frequency samples must be nonnegative.')
    if kind == 'mode' and (unit.symbol != '1' or any(type(value) is not int or value < 0 for value in samples)):
        raise ContractError('Mode samples must be nonnegative integer indices.')


def field_byte_length(record, registry):
    """Validate a dataset descriptor and return its decoded value byte length."""
    object_record(record, 'Field')
    identifier(record.get('id'), 'Field ID')
    quantity = quantity_reference(record, registry)
    registry.compatible_unit(quantity, record.get('unit'))
    identifier(record.get('frame'), 'Field frame')
    association = identifier(record.get('association'), 'Field association')
    domain = object_record(record.get('domain'), 'Field domain')
    identifier(domain.get('kind'), 'Domain kind')
    identifier(domain.get('id'), 'Domain ID')
    if domain['kind'] == 'mesh':
        digest(domain.get('sha256'), 'Field mesh identity')
    components = record.get('components')
    if components != list(quantity.components):
        raise ContractError('Field components differ from the physical quantity definition.')
    shape = record.get('shape')
    layout=record.get('layout',{})
    empty_allowed=isinstance(layout,dict) and layout.get('kind') in ('sparse','ragged')
    if (not isinstance(shape, list) or not shape or len(shape) > 8
            or any(type(length) is not int or (length<=0 and not
                    (empty_allowed and i==0 and length==0 and len(shape)==2))
                   for i,length in enumerate(shape))
            or shape[-1] != len(components)):
        raise ContractError('Field shape must end in the declared component count.')
    axes = record_list(record.get('axes'), 'Field axes')
    if len(axes) != len(shape) - 1:
        raise ContractError('Every non-component dimension must have a declared axis.')
    names = set()
    for axis, length in zip(axes, shape):
        name = identifier(axis.get('id'), 'Field axis ID')
        identifier(axis.get('kind'), 'Field axis kind')
        if name in names or type(axis.get('count')) is not int or axis['count'] != length:
            raise ContractError('Field axes must have unique IDs and counts matching the shape.')
        names.add(name)
        validate_axis_samples(axis, registry)
    if association != 'global' and not axes:
        raise ContractError('An associated field requires a sampling axis.')
    dtype = record.get('dtype')
    if quantity.value_type.startswith('complex_'):
        sizes = {'c64le': 8, 'c128le': 16}
    else:
        sizes = {'f32le': 4, 'f64le': 8}
    if not isinstance(dtype, str) or dtype not in sizes:
        raise ContractError('Field data type does not match the quantity value type.')
    from .field_layout import auxiliary_specs
    auxiliary_specs(record)
    return prod(shape) * sizes[dtype]
