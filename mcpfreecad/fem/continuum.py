"""Shared tetrahedral continuum study contracts and mesh-boundary helpers."""

from math import isfinite
from dataclasses import replace

from .adapters import InputPort, OutputPort, StudyCapabilities, StudySetting
from .quantities import ContractError
from ..volume_mesh.sweep import TET_EDGES, TET_FACES


_MATERIAL = ('material_region',)
_BOUNDARY = ('boundary_region',)
_ELEMENT_TYPES = ('tet4', 'tet10')
_MECHANICAL = StudyCapabilities('static_mechanical', _ELEMENT_TYPES, (
    InputPort('young_modulus', 'mechanics.young_modulus', _MATERIAL, True),
    InputPort('poisson_ratio', 'mechanics.poisson_ratio', _MATERIAL, True),
    InputPort('displacement', 'mechanics.displacement', _BOUNDARY, True),
    InputPort('pressure', 'mechanics.pressure', _BOUNDARY),
    InputPort('force', 'mechanics.force', _BOUNDARY),
), (OutputPort('displacement', 'mechanics.displacement', 'node'),
    OutputPort('stress', 'mechanics.stress', 'integration_point'),
    OutputPort('strain', 'mechanics.strain', 'integration_point'),
    OutputPort('von_mises', 'mechanics.von_mises_stress', 'integration_point')))
_THERMAL = StudyCapabilities('steady_thermal', _ELEMENT_TYPES, (
    InputPort('conductivity', 'thermal.conductivity', _MATERIAL, True),
    InputPort('temperature', 'thermal.temperature', _BOUNDARY, True),
    InputPort('heat_flux', 'thermal.normal_heat_flux', _BOUNDARY),
    InputPort('power_density', 'thermal.power_density', _MATERIAL),
), (OutputPort('temperature', 'thermal.temperature', 'node'),
    OutputPort('heat_flux', 'thermal.heat_flux', 'integration_point')))


def _number(value):
    return format(value, '.12g')


def _sides(mesh, name):
    if name in mesh.manifest.get('analysis_regions', {}):
        yield from mesh.region_sides(name)
    else:
        pairs = mesh.boundary[name]
        yield from zip(pairs[::2], pairs[1::2])


def _material_properties(analysis, mesh, names):
    regions = {name for name, _, _ in mesh.material_runs}
    values = {region: {} for region in regions}
    for binding in analysis['inputs']:
        target = binding['target']
        if target['kind'] != 'material_region' or binding['port'] not in names:
            continue
        properties = values[target['name']]
        port = binding['port']
        if port in properties:
            raise ContractError(f'Duplicate material property {port!r} on {target["name"]!r}.')
        properties[port] = binding['data']['value']
    for region, properties in values.items():
        if set(properties) != set(names):
            raise ContractError(f'Missing material properties on {region!r}.')
    return values


def _face_nodes(mesh, element, side):
    width = mesh.element_width
    cell = mesh.elements[element * width:(element + 1) * width]
    face = TET_FACES[side]
    corners = tuple(cell[index] for index in face)
    midsides = tuple(cell[4 + i] for i, (u, v) in enumerate(TET_EDGES)
                     if u in face and v in face) if width == 10 else ()
    return corners, midsides


def _region_nodes(mesh, name):
    return {node for element, side in _sides(mesh, name)
            for group in _face_nodes(mesh, element, side) for node in group}


def _integration_axis(mesh):
    if mesh.element_width == 4:
        coordinates = [[.25, .25, .25, .25]]
    else:
        a, b = .585410196624968, .138196601125011
        coordinates = [[a if corner == point else b for corner in range(4)] for point in range(4)]
    return {'id': 'integration_point', 'kind': 'quadrature', 'count': len(coordinates),
            'reference_coordinates': 'tetrahedral_barycentric', 'coordinates': coordinates,
            'weights': [1 / (6 * len(coordinates))] * len(coordinates)}



_TRANSIENT_THERMAL = StudyCapabilities('transient_thermal',_ELEMENT_TYPES,(
    InputPort('conductivity','thermal.conductivity',_MATERIAL,True),
    InputPort('density','material.density',_MATERIAL,True),
    InputPort('specific_heat','thermal.specific_heat',_MATERIAL,True),
    InputPort('initial_temperature','thermal.temperature',('domain',),True),
    InputPort('temperature','thermal.temperature',_BOUNDARY),
    InputPort('heat_flux','thermal.normal_heat_flux',_BOUNDARY),
    InputPort('power_density','thermal.power_density',_MATERIAL),
),_THERMAL.outputs,('transient',),(
    StudySetting('steps','integer','1',minimum=1,maximum=1000,description='Number of fixed increments'),
    StudySetting('time_step_s','real','s',minimum=0,minimum_exclusive=True,description='Duration of one increment'),
))


def _time_settings(analysis):
    settings=analysis.get('settings',{})
    if analysis['study_family'] not in ('transient_thermal','transient_diffusion','transient_mechanical'):
        if settings: raise ContractError('This stationary study has no optional settings.')
        return None
    if set(settings)!={'time_step_s','steps'}:
        raise ContractError('Transient settings require time_step_s and steps.')
    dt,steps=settings['time_step_s'],settings['steps']
    if type(dt) not in (int,float) or not isfinite(dt) or dt<=0 or type(steps) is not int or not 1<=steps<=1000 or not isfinite(dt*steps):
        raise ContractError('Invalid transient thermal time interval or step count.')
    if analysis['study_family']=='transient_mechanical':
        return dt,steps,None
    initial_port='initial_temperature' if analysis['study_family']=='transient_thermal' else 'initial_concentration'
    initial=[b['data']['value'] for b in analysis['inputs'] if b['port']==initial_port]
    if len(initial)!=1 or initial[0]<0:
        raise ContractError('Transient study requires one nonnegative domain initial value.')
    return dt,steps,initial[0]



_THERMOELASTIC=StudyCapabilities('steady_thermoelastic',_ELEMENT_TYPES,
    _MECHANICAL.inputs+_THERMAL.inputs+(
        InputPort('thermal_expansion','thermal.expansion_coefficient',_MATERIAL,True),
        InputPort('reference_temperature','thermal.temperature',('domain',),True),
    ),_MECHANICAL.outputs+_THERMAL.outputs)


def _reference_temperature(analysis):
    values=[b['data']['value'] for b in analysis['inputs'] if b['port']=='reference_temperature']
    if len(values)!=1 or values[0]<0:
        raise ContractError('Thermoelasticity requires a single nonnegative domain stress-free temperature.')
    return values[0]

_DYNAMIC=StudyCapabilities('transient_mechanical',_ELEMENT_TYPES,
    tuple(replace(p,required=False) if p.id=='displacement' else p for p in _MECHANICAL.inputs)+(
        InputPort('density','material.density',_MATERIAL,True),
        InputPort('body_acceleration','mechanics.body_acceleration',_MATERIAL),
    ),_MECHANICAL.outputs,('transient',),_TRANSIENT_THERMAL.settings)
