"""CalculiX adapter for linear static mechanics and steady heat conduction."""

from array import array
from hashlib import sha256
import json
from math import hypot, isfinite
import os
from pathlib import Path
import re
import shutil
import subprocess

from .adapters import InputPort, OutputPort, SolverCapabilities, StudyCapabilities
from .contracts import RESULT_SCHEMA
from .quantities import ContractError
from .results import write_result
from .solver_process import run_process
from ..volume_mesh.export import write_calculix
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


def _force_weights(mesh, name):
    """Integrate constant traction over the straight-sided element faces."""
    weights = {}
    for element, side in set(_sides(mesh, name)):
        corners, midsides = _face_nodes(mesh, element, side)
        a, b, c = (mesh.points[3 * node:3 * node + 3] for node in corners)
        u = [y - x for x, y in zip(a, b)]
        v = [y - x for x, y in zip(a, c)]
        area = hypot(u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]) / 2
        # For the quadratic triangle, the integrated corner shape functions
        # vanish and each of its three midside functions integrates to A/3.
        for node in midsides or corners:
            weights[node] = weights.get(node, 0.) + area / 3
    total = sum(weights.values())
    if not isfinite(total) or total <= 0:
        raise ContractError('Force target has no positive surface area.')
    return {node: weight / total for node, weight in weights.items()}


def _write_deck(path, analysis, mesh, registry):
    mechanical = analysis['study_family'] == 'static_mechanical'
    names = ('young_modulus', 'poisson_ratio') if mechanical else ('conductivity',)
    materials = _material_properties(analysis, mesh, names)
    mappings = write_calculix(path.parent / 'mesh.inp', mesh, mesh.boundary,
                              {'analysis_regions': mesh.manifest.get('analysis_regions', {})})
    groups = {**mappings['boundary_groups'], **mappings['analysis_regions']}
    constraints = {}
    pressures, forces, fluxes, powers = {}, {}, {}, {}
    with path.open('w', encoding='ascii') as stream:
        stream.write(f'*INCLUDE,INPUT=mesh.inp\n*NSET,NSET=AllNodes,GENERATE\n1,{mesh.node_count},1\n'
                     f'*ELSET,ELSET=AllElements,GENERATE\n1,{mesh.manifest["elements"]["count"]},1\n')
        for number, (region, element_set) in enumerate(mappings['material_regions'].items(), 1):
            properties = materials[region]
            stream.write(f'*SOLID SECTION,ELSET={element_set},MATERIAL=MAT_{number}\n*MATERIAL,NAME=MAT_{number}\n')
            if mechanical:
                modulus, poisson = properties['young_modulus'], properties['poisson_ratio']
                if modulus <= 0 or not -1 < poisson < .5:
                    raise ContractError('Linear isotropic elasticity requires positive modulus and -1 < Poisson ratio < 0.5.')
                modulus = registry.convert(modulus, 'Pa', 'MPa')
                stream.write(f'*ELASTIC\n{_number(modulus)},{_number(poisson)}\n')
            else:
                conductivity = properties['conductivity']
                if conductivity <= 0:
                    raise ContractError('Thermal conductivity must be positive.')
                # W/(m K) has the same numeric scale in N, mm, s, K.
                stream.write(f'*CONDUCTIVITY\n{_number(conductivity)}\n')
        if mechanical:
            stream.write('*STEP\n*STATIC,SOLVER=ITERATIVE SCALING\n')
        else:
            stream.write('*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,293.15\n'
                         '*STEP\n*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE SCALING\n')
        stream.write('*BOUNDARY\n')
        for binding in analysis['inputs']:
            port = binding['port']
            target = binding['target']
            name = target.get('name')
            value = binding['data']['value']
            if port in ('displacement', 'temperature'):
                if port == 'displacement':
                    selected = target.get('components', ['x', 'y', 'z'])
                    if (not isinstance(selected, list) or not selected or any(c not in ('x', 'y', 'z') for c in selected)
                            or len(set(selected)) != len(selected)):
                        raise ContractError('Displacement target components must be distinct x, y or z values.')
                    dofs = [(i, registry.convert(v, 'm', 'mm')) for i, (c, v) in enumerate(zip(('x', 'y', 'z'), value), 1)
                            if c in selected]
                else:
                    if value < 0:
                        raise ContractError('Absolute temperature must be nonnegative.')
                    dofs = [(11, value)]
                node_set = groups[name]['node_set']
                nodes = _region_nodes(mesh, name)
                for dof, magnitude in dofs:
                    for node in nodes:
                        key = node, dof
                        if key in constraints and constraints[key] != magnitude:
                            raise ContractError('Overlapping boundary conditions prescribe different values.')
                        constraints[key] = magnitude
                    stream.write(f'{node_set},{dof},{dof},{_number(magnitude)}\n')
            elif port in ('pressure', 'heat_flux'):
                loads = pressures if port == 'pressure' else fluxes
                magnitude = registry.convert(value, 'Pa', 'MPa') if port == 'pressure' else value * .001
                for side in set(_sides(mesh, name)):
                    loads[side] = loads.get(side, 0.) + magnitude
            elif port == 'force':
                for node, weight in _force_weights(mesh, name).items():
                    for dof, component in enumerate(value, 1):
                        key = node, dof
                        forces[key] = forces.get(key, 0.) + component * weight
            elif port == 'power_density':
                element_set = mappings['material_regions'][name]
                powers[element_set] = powers.get(element_set, 0.) + value * 1e-6
        if pressures:
            stream.write('*DLOAD\n')
            for (element, side), value in sorted(pressures.items()):
                stream.write(f'{element + 1},P{side + 1},{_number(value)}\n')
        if forces:
            stream.write('*CLOAD\n')
            for (node, dof), value in sorted(forces.items()):
                if value:
                    stream.write(f'{node + 1},{dof},{_number(value)}\n')
        if fluxes or powers:
            stream.write('*DFLUX\n')
            for (element, side), value in sorted(fluxes.items()):
                stream.write(f'{element + 1},S{side + 1},{_number(value)}\n')
            for element_set, value in sorted(powers.items()):
                stream.write(f'{element_set},BF,{_number(value)}\n')
        stream.write('*NODE PRINT,NSET=AllNodes\n')
        stream.write('U\n' if mechanical else 'NT\n')
        stream.write('*EL PRINT,ELSET=AllElements\n')
        stream.write('S,E\n' if mechanical else 'HFL\n')
        stream.write('*END STEP\n')


def _read_nodal(path, mesh, mechanical):
    width = 3 if mechanical else 1
    prefix = 'displacements' if mechanical else 'temperatures'
    values = array('d', [0]) * (mesh.node_count * width)
    seen = bytearray(mesh.node_count)
    active = False
    with path.open('r', encoding='ascii', errors='strict') as stream:
        for line in stream:
            stripped = line.strip()
            if stripped.lower().startswith(prefix) and 'for set ALLNODES' in stripped:
                seen = bytearray(mesh.node_count)
                active = True
                continue
            if not active or not stripped:
                continue
            fields = stripped.split()
            if not fields[0].isdigit():
                active = False
                continue
            index = int(fields[0]) - 1
            if len(fields) != width + 1 or not 0 <= index < mesh.node_count or seen[index]:
                raise ContractError('Unexpected CalculiX nodal result indexing or width.')
            for component, field in enumerate(fields[1:]):
                value = float(field.replace('D', 'E'))
                if not isfinite(value):
                    raise ContractError('CalculiX returned a nonfinite nodal value.')
                values[index * width + component] = value * (.001 if mechanical else 1)
            seen[index] = 1
    if 0 in seen:
        raise ContractError('CalculiX did not return every required nodal result.')
    return values


def _integration_axis(mesh):
    if mesh.element_width == 4:
        coordinates = [[.25, .25, .25, .25]]
    else:
        a, b = .585410196624968, .138196601125011
        coordinates = [[a if corner == point else b for corner in range(4)] for point in range(4)]
    return {'id': 'integration_point', 'kind': 'quadrature', 'count': len(coordinates),
            'reference_coordinates': 'tetrahedral_barycentric', 'coordinates': coordinates,
            'weights': [1 / (6 * len(coordinates))] * len(coordinates)}


def _read_element(path, mesh, prefix, width, scale):
    count = mesh.manifest['elements']['count']
    points = _integration_axis(mesh)['count']
    values = array('d', [0]) * (count * points * width)
    seen = bytearray(count * points)
    active = False
    with path.open('r', encoding='ascii') as stream:
        for line in stream:
            stripped = line.strip()
            if stripped.lower().startswith(prefix) and 'for set ALLELEMENTS' in stripped:
                seen = bytearray(count * points)
                active = True
                continue
            if not active or not stripped:
                continue
            fields = stripped.split()
            if not fields[0].isdigit():
                active = False
                continue
            if len(fields) != width + 2 or not fields[1].isdigit():
                raise ContractError('Unexpected CalculiX integration-point result width.')
            element, point = int(fields[0]) - 1, int(fields[1]) - 1
            if not 0 <= element < count or not 0 <= point < points:
                raise ContractError('Unexpected CalculiX integration-point indexing.')
            index = element * points + point
            if seen[index]:
                raise ContractError('Repeated CalculiX integration-point result.')
            for component, field in enumerate(fields[2:]):
                value = float(field.replace('D', 'E')) * scale
                if not isfinite(value):
                    raise ContractError('CalculiX returned a nonfinite integration-point value.')
                values[index * width + component] = value
            seen[index] = 1
    if 0 in seen:
        raise ContractError(f'CalculiX did not return every required {prefix} sample.')
    return values


def _result_fields(directory, mesh_id, mesh, registry, mechanical):
    path = directory / 'analysis.dat'
    domain = {'kind': 'mesh', 'id': mesh_id, 'sha256': mesh.sha256}
    nodal = 'displacement' if mechanical else 'temperature'
    name = 'mechanics.displacement' if mechanical else 'thermal.temperature'
    data = {nodal: _read_nodal(path, mesh, mechanical)}
    outputs = [(nodal, name, 'node')]
    if mechanical:
        data['stress'] = _read_element(path, mesh, 'stresses', 6, 1e6)
        data['strain'] = _read_element(path, mesh, 'strains', 6, 1.)
        equivalent = array('d')
        stress = data['stress']
        for offset in range(0, len(stress), 6):
            xx, yy, zz, xy, xz, yz = stress[offset:offset+6]
            equivalent.append(hypot((xx-yy)/2**.5, (yy-zz)/2**.5, (zz-xx)/2**.5,
                                    3**.5*xy, 3**.5*xz, 3**.5*yz))
        data['von_mises'] = equivalent
        outputs.extend((('stress', 'mechanics.stress', 'integration_point'),
                        ('strain', 'mechanics.strain', 'integration_point'),
                        ('von_mises', 'mechanics.von_mises_stress', 'integration_point')))
    else:
        # N/(s mm) to W/m² in the coherent N-mm-s-K backend units.
        data['heat_flux'] = _read_element(path, mesh, 'heat flux', 3, 1000.)
        outputs.append(('heat_flux', 'thermal.heat_flux', 'integration_point'))
    fields = []
    for field_id, name, association in outputs:
        quantity = registry.quantity(name)
        if association == 'node':
            axes = [{'id': 'node', 'kind': 'entity', 'count': mesh.node_count}]
        else:
            axes = [{'id': 'element', 'kind': 'entity', 'count': mesh.manifest['elements']['count']},
                    _integration_axis(mesh)]
        field = {'id': field_id, 'quantity': name, 'unit': quantity.unit,
                 'frame': 'document_world', 'association': association, 'domain': domain,
                 'components': list(quantity.components), 'dtype': 'f64le',
                 'shape': [axis['count'] for axis in axes] + [len(quantity.components)], 'axes': axes}
        if field_id == 'von_mises':
            field['derived_from'] = {'field': 'stress', 'method': 'von_mises_cauchy_stress'}
        fields.append(field)
    return fields, data


class CalculixAdapter:
    def __init__(self, executable='ccx'):
        found = shutil.which(os.fspath(executable))
        self.executable = str(Path(found).resolve()) if found else None
        self.version = 'unknown'
        if self.executable:
            try:
                result = subprocess.run([self.executable, '-v'], stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, timeout=5)
                match = re.search(r'Version\s+([^\s]+)', result.stdout)
                if match:
                    self.version = match.group(1)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def capabilities(self):
        ready = bool(self.executable and os.name == 'posix' and shutil.which('python3'))
        return SolverCapabilities('calculix', self.version, '1', bool(self.executable), ready,
                                  (_MECHANICAL, _THERMAL))

    def run(self, analysis, meshes, directory, registry, limits, *, cancelled=None):
        if len(meshes) != 1:
            raise ContractError('The initial CalculiX adapter requires one volume mesh.')
        if analysis.get('settings'):
            raise ContractError('The initial CalculiX adapter has no optional solve settings.')
        mesh_id, mesh = next(iter(meshes.items()))
        directory = Path(directory).resolve()
        directory.mkdir(parents=True, exist_ok=False)
        content = json.dumps(analysis, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
        (directory / 'analysis.json').write_bytes(content)
        _write_deck(directory / 'analysis.inp', analysis, mesh, registry)
        receipt = run_process([self.executable, 'analysis'], directory, limits, cancelled=cancelled)
        fields, values = [], {}
        mechanical = analysis['study_family'] == 'static_mechanical'
        result_budget = limits.file_mib * 1024 * 1024
        if receipt['status'] == 'completed':
            try:
                samples = mesh.manifest['elements']['count'] * _integration_axis(mesh)['count']
                expected_bytes = 8 * (mesh.node_count * (3 if mechanical else 1)
                                      + samples * (13 if mechanical else 3))
                if expected_bytes > result_budget:
                    raise ContractError('Calculated result fields exceed the result byte budget.')
                with (directory / 'solver.log').open('r', encoding='utf-8', errors='replace') as log:
                    finished = False
                    for line in log:
                        if '*ERROR' in line:
                            raise ContractError('CalculiX reported an error.')
                        finished |= 'Job finished' in line
                if not finished:
                    raise ContractError('CalculiX did not report successful completion.')
                fields, values = _result_fields(directory, mesh_id, mesh, registry, mechanical)
            except (OSError, ValueError) as error:
                receipt.update(status='failed', reason=str(error))
        manifest = {'schema': RESULT_SCHEMA, 'id': analysis['id'],
                    'analysis_sha256': sha256(content).hexdigest(),
                    'backend': {'id': 'calculix', 'version': self.version, 'adapter_revision': '1'},
                    'status': receipt['status'], 'diagnostics': receipt, 'fields': fields}
        path = directory / 'result.zip'
        try:
            result_hash = write_result(path, manifest, values, registry, max_bytes=result_budget)
        except ContractError as error:
            if receipt['status'] != 'completed':
                raise
            receipt.update(status='failed', reason=str(error))
            manifest.update(status='failed', fields=[])
            result_hash = write_result(path, manifest, {}, registry, max_bytes=result_budget)
        return {**receipt, 'result_sha256': result_hash, 'result_path': str(path)}
