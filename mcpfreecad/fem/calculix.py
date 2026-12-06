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

from .adapters import SolverCapabilities
from .contracts import RESULT_SCHEMA
from .quantities import ContractError
from .results import write_result
from .solver_process import run_process
from ..volume_mesh.export import write_calculix


from .continuum import (_MECHANICAL, _THERMAL, _TRANSIENT_THERMAL, _DYNAMIC, _THERMOELASTIC, _reference_temperature, _time_settings, _number, _sides,
                        _material_properties, _face_nodes, _region_nodes, _integration_axis)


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
    thermoelastic=analysis['study_family']=='steady_thermoelastic'
    mechanical=analysis['study_family'] in ('static_mechanical','steady_thermoelastic','transient_mechanical')
    reference=_reference_temperature(analysis) if thermoelastic else None
    transient = _time_settings(analysis)
    names = ('young_modulus', 'poisson_ratio') if mechanical else (
        ('conductivity','density','specific_heat') if transient else ('conductivity',))
    dynamic=analysis['study_family']=='transient_mechanical'
    if thermoelastic: names+=('conductivity','thermal_expansion')
    if dynamic: names+=('density',)
    materials = _material_properties(analysis, mesh, names)
    mappings = write_calculix(path.parent / 'mesh.inp', mesh, mesh.boundary,
                              {'analysis_regions': mesh.manifest.get('analysis_regions', {})})
    groups = {**mappings['boundary_groups'], **mappings['analysis_regions']}
    constraints = {}
    pressures, forces, fluxes, powers = {}, {}, {}, {}
    accelerations={}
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
                if dynamic:
                    density=properties['density']
                    if density<=0: raise ContractError('Dynamic mechanics requires positive density.')
                    stream.write(f'*DENSITY\n{_number(density*1e-12)}\n')
            if not mechanical or thermoelastic:
                conductivity = properties['conductivity']
                if conductivity <= 0:
                    raise ContractError('Thermal conductivity must be positive.')
                # W/(m K) has the same numeric scale in N, mm, s, K.
                stream.write(f'*CONDUCTIVITY\n{_number(conductivity)}\n')
                if transient:
                    density,capacity=properties['density'],properties['specific_heat']
                    if density<=0 or capacity<=0:
                        raise ContractError('Thermal density and heat capacity must be positive.')
                    # kg/m3 -> tonne/mm3; J/(kg K) -> N mm/(tonne K).
                    stream.write(f'*DENSITY\n{_number(density*1e-12)}\n'
                                 f'*SPECIFIC HEAT\n{_number(capacity*1e6)}\n')
            if thermoelastic:
                stream.write(f'*EXPANSION,ZERO={_number(reference)}\n{_number(properties["thermal_expansion"])}\n')
        if thermoelastic:
            stream.write(f'*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,{_number(reference)}\n'
                         '*STEP\n*COUPLED TEMPERATURE-DISPLACEMENT,STEADY STATE,SOLVER=ITERATIVE SCALING\n')
        elif dynamic:
            dt,steps,_=transient
            stream.write(f'*STEP,INC={steps}\n*DYNAMIC,DIRECT,ALPHA=0,SOLVER=ITERATIVE SCALING\n'
                         f'{_number(dt)},{_number(dt*steps)}\n')
        elif mechanical:
            stream.write('*STEP\n*STATIC,SOLVER=ITERATIVE SCALING\n')
        elif transient:
            dt,steps,initial=transient
            stream.write(f'*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,{_number(initial)}\n'
                         f'*STEP,INC={steps}\n*HEAT TRANSFER,DIRECT,SOLVER=ITERATIVE SCALING\n'
                         f'{_number(dt)},{_number(dt*steps)}\n')
        else:
            stream.write('*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,293.15\n'
                         '*STEP\n*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE SCALING\n')
        if any(b['port'] in ('displacement','temperature') for b in analysis['inputs']):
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
            elif port=='body_acceleration':
                element_set=mappings['material_regions'][name]
                total=accelerations.setdefault(element_set,[0.,0.,0.])
                for i,v in enumerate(value): total[i]+=v
            elif port == 'power_density':
                element_set = mappings['material_regions'][name]
                powers[element_set] = powers.get(element_set, 0.) + value * 1e-6
        if pressures or accelerations:
            stream.write('*DLOAD\n')
            for (element, side), value in sorted(pressures.items()):
                stream.write(f'{element + 1},P{side + 1},{_number(value)}\n')
            for element_set,value in sorted(accelerations.items()):
                magnitude=hypot(*value)
                if magnitude:
                    direction=','.join(_number(v/magnitude) for v in value)
                    stream.write(f'{element_set},GRAV,{_number(magnitude*1000)},{direction}\n')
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
        stream.write('*NODE PRINT,NSET=AllNodes,FREQUENCY=1\n')
        stream.write('U,NT\n' if thermoelastic else ('U\n' if mechanical else 'NT\n'))
        stream.write('*EL PRINT,ELSET=AllElements,FREQUENCY=1\n')
        stream.write('S,E,HFL\n' if thermoelastic else ('S,E\n' if mechanical else 'HFL\n'))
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


def _sampled_series(directory,mesh_id,mesh,registry,transient,cancelled,mechanical):
    """Import complete fixed-increment nodal and quadrature output blocks."""
    dt,steps,_=transient
    times=[dt*i for i in range(1,steps+1)]
    points=_integration_axis(mesh)['count']
    cells=mesh.manifest['elements']['count']
    # field ID, DAT label, quantity, association, components, SI scale
    specs=(('displacement','displacements','mechanics.displacement','node',3,.001),
           ('stress','stresses','mechanics.stress','integration_point',6,1e6),
           ('strain','strains','mechanics.strain','integration_point',6,1.)) if mechanical else (
           ('temperature','temperatures','thermal.temperature','node',1,1.),
           ('heat_flux','heat flux','thermal.heat_flux','integration_point',3,1000.))
    data={};masks={};found={}
    for name,_,_,association,width,_ in specs:
        count=mesh.node_count if association=='node' else cells*points
        data[name]=array('d',[0])*(count*steps*width)
        masks[name]=[bytearray(count) for _ in times]
        found[name]=set()
    active=None
    time_index=None
    with (directory/'analysis.dat').open(encoding='ascii') as stream:
        for line in stream:
            if cancelled and cancelled():
                raise ContractError('CalculiX transient result import cancelled.')
            stripped=line.strip()
            if not stripped: continue
            lower=stripped.lower()
            header=next((spec for spec in specs if lower.startswith(spec[1]) and
                         ('for set allnodes' if spec[3]=='node' else 'for set allelements') in lower),None)
            if header:
                active=header
                name=active[0]
                match=re.search(r'and time\s+([+\-0-9.eEdD]+)',stripped,re.I)
                if not match: raise ContractError('CalculiX transient block lacks time.')
                time=float(match.group(1).replace('D','E'))
                indexes=[i for i,x in enumerate(times) if abs(x-time)<=max(1e-12,abs(x)*1e-7)]
                if len(indexes)!=1 or indexes[0] in found[name]:
                    raise ContractError('Unexpected or repeated CalculiX transient time.')
                time_index=indexes[0]; found[name].add(time_index)
                continue
            if active is None: continue
            fields=stripped.split()
            if not fields[0].isdigit():
                active=None
                continue
            name,_,_,association,width,scale=active
            entity=int(fields[0])-1
            if association=='node':
                if len(fields)!=width+1 or not 0<=entity<mesh.node_count:
                    raise ContractError('Invalid transient nodal row.')
                mask_index=entity
                offset=(entity*steps+time_index)*width
                value_start=1
            else:
                if len(fields)!=width+2 or not fields[1].isdigit():
                    raise ContractError('Invalid transient element row.')
                point=int(fields[1])-1
                if not 0<=entity<cells or not 0<=point<points:
                    raise ContractError('Invalid transient element index.')
                mask_index=entity*points+point
                offset=((entity*steps+time_index)*points+point)*width
                value_start=2
            values=[float(v.replace('D','E'))*scale for v in fields[value_start:]]
            if masks[name][time_index][mask_index] or not all(isfinite(v) for v in values):
                raise ContractError('Duplicate or nonfinite CalculiX transient field row.')
            masks[name][time_index][mask_index]=1
            data[name][offset:offset+width]=array('d',values)
    if any(len(found[name])!=steps or any(0 in mask for mask in masks[name]) for name in masks):
        raise ContractError('CalculiX transient output omitted required samples.')
    if mechanical:
        equivalent=array('d')
        stress=data['stress']
        for i in range(0,len(stress),6):
            xx,yy,zz,xy,xz,yz=stress[i:i+6]
            equivalent.append(hypot((xx-yy)/2**.5,(yy-zz)/2**.5,(zz-xx)/2**.5,
                                     3**.5*xy,3**.5*xz,3**.5*yz))
        data['von_mises']=equivalent
        specs+=(('von_mises','','mechanics.von_mises_stress','integration_point',1,1.),)
    domain={'kind':'mesh','id':mesh_id,'sha256':mesh.sha256}
    time_axis={'id':'time','kind':'time','unit':'s','count':steps,'sample_values':times}
    descriptors=[]
    for name,_,quantity,association,width,_ in specs:
        axes=[{'id':'node','kind':'entity','count':mesh.node_count},time_axis] if association=='node' else [
              {'id':'element','kind':'entity','count':cells},time_axis,_integration_axis(mesh)]
        q=registry.quantity(quantity)
        descriptors.append({'id':name,'quantity':quantity,'unit':q.unit,'frame':'document_world',
                            'association':association,'domain':domain,'components':list(q.components),'dtype':'f64le',
                            'axes':axes,'shape':[a['count'] for a in axes]+[width]})
    return descriptors,data


class CalculixAdapter:
    def __init__(self, executable='ccx'):
        found = shutil.which(os.fspath(executable)) if executable else None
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
                                  (_MECHANICAL, _DYNAMIC, _THERMAL, _TRANSIENT_THERMAL, _THERMOELASTIC))

    def run(self, analysis, meshes, directory, registry, limits, *, cancelled=None):
        if len(meshes) != 1:
            raise ContractError('The initial CalculiX adapter requires one volume mesh.')
        transient=_time_settings(analysis)
        mesh_id, mesh = next(iter(meshes.items()))
        directory = Path(directory).resolve()
        directory.mkdir(parents=True, exist_ok=False)
        content = json.dumps(analysis, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
        (directory / 'analysis.json').write_bytes(content)
        _write_deck(directory / 'analysis.inp', analysis, mesh, registry)
        receipt = run_process([self.executable, 'analysis'], directory, limits, cancelled=cancelled)
        fields, values = [], {}
        thermoelastic=analysis['study_family']=='steady_thermoelastic'
        mechanical=analysis['study_family'] in ('static_mechanical','steady_thermoelastic','transient_mechanical')
        result_budget = limits.file_mib * 1024 * 1024
        if receipt['status'] == 'completed':
            try:
                samples = mesh.manifest['elements']['count'] * _integration_axis(mesh)['count']
                expected_bytes = 8 * (mesh.node_count * (3 if mechanical else 1)
                                      + samples * (13 if mechanical else 3))
                if thermoelastic: expected_bytes+=8*(mesh.node_count+samples*3)
                if expected_bytes * (transient[1] if transient else 1) > result_budget:
                    raise ContractError('Calculated result fields exceed the result byte budget.')
                with (directory / 'solver.log').open('r', encoding='utf-8', errors='replace') as log:
                    finished = False
                    for line in log:
                        if '*ERROR' in line:
                            raise ContractError('CalculiX reported an error.')
                        finished |= 'Job finished' in line
                if not finished:
                    raise ContractError('CalculiX did not report successful completion.')
                if transient:
                    fields,values=_sampled_series(directory,mesh_id,mesh,registry,transient,cancelled,mechanical)
                else:
                    fields, values = _result_fields(directory, mesh_id, mesh, registry, mechanical)
                    if thermoelastic:
                        thermal_fields,thermal_values=_result_fields(directory,mesh_id,mesh,registry,False)
                        fields.extend(thermal_fields); values.update(thermal_values)
            except (OSError, ValueError) as error:
                receipt.update(status='cancelled' if cancelled and cancelled() else 'failed', reason=str(error))
                fields, values = [], {}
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
