"""Optional Elmer adapter for typed continuum field and eigenmode problems.

Elmer receives the same native tetrahedral mesh in SI coordinates. Derived
fields are evaluated from the solved nodal finite-element interpolants at
explicit reference quadrature points rather than importing smoothed fields.
"""

from array import array
from collections import defaultdict
from dataclasses import replace
from hashlib import sha256
import json
from math import hypot, isfinite, sqrt, pi
import os
from pathlib import Path
import re
import shutil
import subprocess
import struct
import sys
import xml.etree.ElementTree as ET

from .adapters import InputPort, OutputPort, SolverCapabilities, StudyCapabilities, StudySetting
from .continuum import (_MECHANICAL, _THERMAL, _TRANSIENT_THERMAL, _DYNAMIC, _THERMOELASTIC, _reference_temperature, _time_settings,
                        _integration_axis, _material_properties, _number, _region_nodes, _sides)
from .contracts import RESULT_SCHEMA
from .elmer_em import EM_MODAL,MAGNETIC_CURRENT,C0,write_em_modal_deck,write_magnetic_current_deck
from .quantities import ContractError
from .results import write_result
from .solver_process import run_process
from ..volume_mesh.sweep import TET_EDGES, TET_FACES

_EPSILON_0 = 8.8541878128e-12
_MU_0 = 1.25663706212e-6
_MATERIAL = ('material_region',)
_BOUNDARY = ('boundary_region',)
_TYPES = ('tet4', 'tet10')
_MODAL = StudyCapabilities('modal_mechanical',_TYPES,(
    InputPort('young_modulus','mechanics.young_modulus',_MATERIAL,True),
    InputPort('poisson_ratio','mechanics.poisson_ratio',_MATERIAL,True),
    InputPort('density','material.density',_MATERIAL,True),
    InputPort('displacement','mechanics.displacement',_BOUNDARY,True),
), (OutputPort('mode_frequency','mechanics.mode_frequency','global'),
    OutputPort('mode_shape','mechanics.mode_shape','node')),('eigenmode',),(
    StudySetting('mode_count','integer','1',minimum=1,maximum=100,description='Number of positive real natural modes'),
))

_ACOUSTIC_MODAL=StudyCapabilities('modal_acoustic',_TYPES,(
    InputPort('density','material.density',_MATERIAL,True),
    InputPort('sound_speed','acoustics.sound_speed',_MATERIAL,True),
    InputPort('pressure_release','acoustics.pressure',_BOUNDARY,True),
), (OutputPort('mode_frequency','acoustics.mode_frequency','global'),
    OutputPort('mode_shape','acoustics.mode_shape','node')),('eigenmode',),_MODAL.settings)


def _modal_settings(analysis):
    if analysis['study_family'] not in ('modal_mechanical','modal_acoustic'):
        return None
    settings=analysis.get('settings',{})
    n=settings.get('mode_count')
    if set(settings)!={'mode_count'} or type(n) is not int or not 1<=n<=100:
        raise ContractError('Modal analysis requires a mode_count in 1..100.')
    if any(any(b['data']['value']) for b in analysis['inputs'] if b['port']=='displacement'):
        raise ContractError('Modal support displacement must be homogeneous.')
    if any(b['data']['value']!=0 for b in analysis['inputs'] if b['port']=='pressure_release'):
        raise ContractError('Acoustic pressure-release boundaries require zero pressure.')
    return n


_ELECTROSTATIC = StudyCapabilities('electrostatic', _TYPES, (
    InputPort('relative_permittivity', 'electromagnetics.relative_permittivity', _MATERIAL, True),
    InputPort('potential', 'electromagnetics.potential', _BOUNDARY, True),
    InputPort('charge_density', 'electromagnetics.charge_density', _MATERIAL),
), (OutputPort('potential', 'electromagnetics.potential', 'node'),
    OutputPort('electric_field', 'electromagnetics.electric_field', 'integration_point'),
    OutputPort('electric_displacement', 'electromagnetics.electric_displacement', 'integration_point')))
_MAGNETOSTATIC_SCALAR=StudyCapabilities('magnetostatic_scalar',_TYPES,(
    InputPort('relative_permeability','electromagnetics.relative_permeability',_MATERIAL,True),
    InputPort('magnetic_potential','electromagnetics.magnetic_potential',_BOUNDARY,True),
), (OutputPort('magnetic_potential','electromagnetics.magnetic_potential','node'),
    OutputPort('magnetic_field_strength','electromagnetics.magnetic_field_strength','integration_point'),
    OutputPort('magnetic_flux_density','electromagnetics.magnetic_flux_density','integration_point')))
_ELECTRIC_CURRENT = StudyCapabilities('steady_electric_current', _TYPES, (
    InputPort('conductivity', 'electromagnetics.conductivity', _MATERIAL, True),
    InputPort('potential', 'electromagnetics.potential', _BOUNDARY, True),
), (OutputPort('potential', 'electromagnetics.potential', 'node'),
    OutputPort('electric_field', 'electromagnetics.electric_field', 'integration_point'),
    OutputPort('current_density', 'electromagnetics.current_density', 'integration_point'),
    OutputPort('joule_heating', 'thermal.power_density', 'integration_point')))



_DIFFUSION_INPUTS=(
    InputPort('diffusivity','transport.diffusivity',_MATERIAL,True),
    InputPort('advection_velocity','fluid.velocity',_MATERIAL),
    InputPort('mass_source','transport.mass_source',_MATERIAL),
    InputPort('mass_flux','transport.normal_mass_flux',_BOUNDARY),
)
_DIFFUSION_OUTPUTS=(
    OutputPort('concentration','transport.mass_concentration','node'),
    OutputPort('diffusive_flux','transport.diffusive_flux','integration_point'),
    OutputPort('mass_flux','transport.mass_flux','integration_point'),
)
_DIFFUSION=StudyCapabilities('steady_diffusion',_TYPES,_DIFFUSION_INPUTS+(
    InputPort('concentration','transport.mass_concentration',_BOUNDARY,True),),_DIFFUSION_OUTPUTS)
_TRANSIENT_DIFFUSION=StudyCapabilities('transient_diffusion',_TYPES,_DIFFUSION_INPUTS+(
    InputPort('concentration','transport.mass_concentration',_BOUNDARY),
    InputPort('initial_concentration','transport.mass_concentration',('domain',),True)),_DIFFUSION_OUTPUTS,
    ('transient',),_TRANSIENT_THERMAL.settings)
_DIFFUSION_FAMILIES=(_DIFFUSION.id,_TRANSIENT_DIFFUSION.id)

_FLOW_INPUTS=(
    InputPort('density','material.density',_MATERIAL,True),
    InputPort('dynamic_viscosity','fluid.dynamic_viscosity',_MATERIAL,True),
    InputPort('velocity','fluid.velocity',_BOUNDARY,True),
    InputPort('pressure','fluid.pressure',_BOUNDARY,True),
    InputPort('body_acceleration','fluid.body_acceleration',_MATERIAL),
)
_FLOW_OUTPUTS=(
    OutputPort('velocity','fluid.velocity','node'),
    OutputPort('pressure','fluid.pressure','node'),
    OutputPort('vorticity','fluid.vorticity','integration_point'),
    OutputPort('velocity_divergence','fluid.velocity_divergence','integration_point'),
)
_STOKES=StudyCapabilities('steady_stokes',_TYPES,_FLOW_INPUTS,_FLOW_OUTPUTS)
_LAMINAR=StudyCapabilities('steady_incompressible_flow',_TYPES,_FLOW_INPUTS,_FLOW_OUTPUTS)
_FLOW_FAMILIES=(_STOKES.id,_LAMINAR.id)
_LINEAR_CHOICE=StudySetting('linear_solver','choice','1',required=False,choices=('auto','direct','iterative'),
                            description='Direct UMFPACK or bounded BiCGStab/ILU0; auto considers mesh size and memory limit.')
_ELMER_STUDIES=tuple(replace(study,settings=study.settings+(_LINEAR_CHOICE,))
                     if study.id not in (*_FLOW_FAMILIES,'modal_mechanical','modal_acoustic','modal_electromagnetic','magnetostatic_current') else study
                     for study in (_MECHANICAL,_DYNAMIC,_MODAL,_ACOUSTIC_MODAL,EM_MODAL,_THERMAL,_TRANSIENT_THERMAL,_THERMOELASTIC,_ELECTROSTATIC,
                                   _MAGNETOSTATIC_SCALAR,MAGNETIC_CURRENT,_ELECTRIC_CURRENT,_DIFFUSION,_TRANSIENT_DIFFUSION,_STOKES,_LAMINAR))


def _elmer_time_settings(analysis):
    return _time_settings({**analysis,'settings':{k:v for k,v in analysis.get('settings',{}).items()
                                                  if k!='linear_solver'}})



def _cell(mesh, element):
    width = mesh.element_width
    return mesh.elements[element*width:(element+1)*width]


def _face(mesh, element, side):
    cell = _cell(mesh, element)
    i, j, k = TET_FACES[side]
    edges = {tuple(sorted(edge)):cell[4+n] for n,edge in enumerate(TET_EDGES)} if len(cell)==10 else {}
    return [cell[n] for n in (i,j,k)] + [edges[tuple(sorted(edge))] for edge in ((i,j),(j,k),(k,i)) if edges]


def _normal_area(mesh, element, side):
    a,b,c = [mesh.points[3*n:3*n+3] for n in _face(mesh,element,side)[:3]]
    u,v = [b[i]-a[i] for i in range(3)], [c[i]-a[i] for i in range(3)]
    normal = (u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
    length = hypot(*normal)
    if not length:
        raise ContractError('Degenerate Elmer boundary triangle.')
    return tuple(n/length for n in normal), length*.5e-6


def _boundary_conditions(analysis, mesh):
    records = defaultdict(dict)
    prescribed = {}
    flow=analysis['study_family'] in _FLOW_FAMILIES
    locations = {b['name']:b.get('location','exterior') for b in mesh.manifest['boundary_groups']}
    regions = mesh.manifest.get('analysis_regions',{})
    for binding in analysis['inputs']:
        port,target,value=binding['port'],binding['target'],binding['data']['value']
        if target['kind']!='boundary_region':
            continue
        name = target['name']
        if any(locations.get(member)!='exterior' for member in regions.get(name,[name])):
            raise ContractError('Elmer boundary conditions currently require exterior CAD faces.')
        sides=sorted(set(_sides(mesh,name)))
        if not sides:
            raise ContractError('Elmer boundary region has no faces.')
        if port in ('potential','magnetic_potential','temperature','concentration','pressure_release','displacement','velocity') or (flow and port=='pressure'):
            if port in ('displacement','velocity'):
                selected=target.get('components',['x','y','z'])
                if not isinstance(selected,list) or not selected or len(set(selected))!=len(selected) or any(c not in ('x','y','z') for c in selected):
                    raise ContractError('Vector target components must be distinct x, y or z.')
                conditions={f'{port.title()} {i+1}':v for i,(c,v) in enumerate(zip(('x','y','z'),value)) if c in selected}
            else:
                if port in ('temperature','concentration') and value<0:
                    raise ContractError('Absolute temperature and concentration must be nonnegative.')
                conditions={('Potential' if port=='magnetic_potential' else 'Pressure' if port=='pressure_release' else port.title()):value}
            for node in _region_nodes(mesh,name):
                for key,v in conditions.items():
                    if (node,key) in prescribed and prescribed[node,key]!=v:
                        raise ContractError('Overlapping Elmer boundary constraints prescribe different values.')
                    prescribed[node,key]=v
            for side in sides:
                records[side].update(conditions)
        elif port in ('force','pressure'):
            area=sum(_normal_area(mesh,*side)[1] for side in sides) if port=='force' else None
            for side in sides:
                normal,_=_normal_area(mesh,*side)
                traction=[v/area for v in value] if port=='force' else [-value*n for n in normal]
                for i,v in enumerate(traction,1):
                    key=f'Force {i}'
                    records[side][key]=records[side].get(key,0.)+v
        elif port in ('heat_flux','mass_flux'):
            key='Heat Flux' if port=='heat_flux' else 'Concentration Flux'
            for side in sides:
                records[side][key]=records[side].get(key,0.)+value
    # Preserve all exterior facets, including natural zero-flux/traction
    # boundaries, so an insulated transient domain has a complete mesh.
    for name,location in locations.items():
        if location=='exterior':
            for side in _sides(mesh,name):
                records[side]
    # Group identical face conditions. Each physical exterior face is written
    # once, even when named selectors overlap.
    groups={}
    for side,values in sorted(records.items()):
        key=tuple(sorted(values.items()))
        groups.setdefault(key,[]).append(side)
    return groups


def _write_mesh(directory, mesh, groups):
    directory.mkdir()
    count=mesh.manifest['elements']['count']
    width=mesh.element_width
    volume_type=504 if width==4 else 510
    face_type=303 if width==4 else 306
    boundaries=sum(len(sides) for sides in groups.values())
    (directory/'mesh.header').write_text(f'{mesh.node_count} {count} {boundaries}\n2\n{volume_type} {count}\n{face_type} {boundaries}\n',encoding='ascii')
    with (directory/'mesh.nodes').open('w',encoding='ascii') as output:
        for node in range(mesh.node_count):
            coords=' '.join(format(v*.001,'.17g') for v in mesh.points[3*node:3*node+3])
            output.write(f'{node+1} -1 {coords}\n')
    with (directory/'mesh.elements').open('w',encoding='ascii') as output:
        for material,(_,start,size) in enumerate(mesh.material_runs,1):
            for element in range(start,start+size):
                nodes=' '.join(str(n+1) for n in _cell(mesh,element))
                output.write(f'{element+1} {material} {volume_type} {nodes}\n')
    index=0
    with (directory/'mesh.boundary').open('w',encoding='ascii') as output:
        for boundary,sides in enumerate(groups.values(),1):
            for element,side in sides:
                index+=1
                nodes=' '.join(str(n+1) for n in _face(mesh,element,side))
                output.write(f'{index} {boundary} {element+1} 0 {face_type} {nodes}\n')


def _write_deck(directory, analysis, mesh, memory_mib=512):
    family=analysis['study_family']
    if family=='modal_electromagnetic': return write_em_modal_deck(directory,analysis,mesh,_write_mesh)
    if family=='magnetostatic_current': return write_magnetic_current_deck(directory,analysis,mesh,_write_mesh)
    modes=_modal_settings(analysis)
    transient=None if modes else _elmer_time_settings(analysis)
    flow=family in _FLOW_FAMILIES
    dynamic=family=='transient_mechanical'
    diffusion=family in _DIFFUSION_FAMILIES
    thermo=family=='steady_thermoelastic'
    reference=_reference_temperature(analysis) if thermo else None
    if family in ('static_mechanical','modal_mechanical','transient_mechanical'):
        names=('young_modulus','poisson_ratio','density') if modes or dynamic else ('young_modulus','poisson_ratio')
        equation,procedure,variable,dofs='Linear elasticity','"StressSolve" "StressSolver"','Displacement',3
    elif family=='modal_acoustic':
        names=('density','sound_speed')
        equation,procedure,variable,dofs='Wave equation','"WaveSolver" "WaveSolver"','Pressure',1
    elif thermo:
        names=('young_modulus','poisson_ratio','conductivity','thermal_expansion')
        equation,procedure,variable,dofs='Heat Equation','"HeatSolve" "HeatSolver"','Temperature',1
    elif family in ('steady_thermal','transient_thermal'):
        names=('conductivity','density','specific_heat') if transient else ('conductivity',)
        equation,procedure,variable,dofs='Heat Equation','"HeatSolve" "HeatSolver"','Temperature',1
    elif family=='electrostatic':
        names=('relative_permittivity',)
        equation,procedure,variable,dofs='Electrostatics','"StatElecSolve" "StatElecSolver"','Potential',1
    elif family=='magnetostatic_scalar':
        # Curl-free H=-grad(psi), div(mu_r grad(psi))=0. Reuse the
        # exact same scalar elliptic operator, never a vector-potential
        # current-carrying or magnetization model.
        names=('relative_permeability',)
        equation,procedure,variable,dofs='Magnetostatic scalar Laplace','"StatElecSolve" "StatElecSolver"','Potential',1
    elif family=='steady_electric_current':
        names=('conductivity',)
        equation,procedure,variable,dofs='Static current','"StatCurrentSolve" "StatCurrentSolver"','Potential',1
    elif diffusion:
        names=('diffusivity',)
        equation,procedure,variable,dofs='Advection Diffusion','"AdvectionDiffusion" "AdvectionDiffusionSolver"','Concentration',1
    elif flow:
        names=('density','dynamic_viscosity')
        equation,procedure,variable,dofs='Navier-Stokes','"FlowSolve" "FlowSolver"','Flow Solution[Velocity:3 Pressure:1]',4
    else:
        raise ContractError('Unsupported Elmer study family.')
    materials=_material_properties(analysis,mesh,names)
    if diffusion:
        for region,props in materials.items():
            vs=[b['data']['value'] for b in analysis['inputs'] if b['port']=='advection_velocity' and b['target']['name']==region]
            if len(vs)>1: raise ContractError('Duplicate material advection velocity.')
            props['advection']=vs[0] if vs else [0,0,0]
    groups=_boundary_conditions(analysis,mesh)
    method=analysis.get('settings',{}).get('linear_solver','auto')
    if method not in ('auto','direct','iterative') or (method!='auto' and (modes or flow)):
        raise ContractError('Unsupported Elmer linear solver selection.')
    iterative=method=='iterative' or (method=='auto' and mesh.node_count>=12000
                                      and memory_mib<1536 and not modes and not flow)
    _write_mesh(directory/'mesh',mesh,groups)
    text=['Header','  CHECK KEYWORDS Warn','  Mesh DB "." "mesh"','End',
          'Simulation','  Max Output Level = 4','  Coordinate System = Cartesian 3D',
          '  Simulation Type = Transient' if transient else '  Simulation Type = Steady State',
          '  Steady State Max Iterations = 1',
          *([*(['  Timestepping Method = Newmark','  Newmark Beta = Real 0.25'] if dynamic else
               ['  Timestepping Method = BDF','  BDF Order = 1']),
            f'  Timestep Intervals = {transient[1]}',f'  Timestep Sizes = Real {_number(transient[0])}'] if transient else []),
          '  Output Intervals = 1','End',
          'Constants',f'  Permittivity of Vacuum = Real {_number(_EPSILON_0)}','End',
          'Equation 1', '  Active Solvers(3) = 1 2 3' if thermo else '  Active Solvers(2) = 1 2',
          *(['  Concentration Units = String "Absolute Mass"','  Concentration Convection = String "Constant"']
            if diffusion else []),'End',
          'Solver 1',f'  Equation = "{equation}"',f'  Procedure = {procedure}',
          f'  Variable = "{variable}"',f'  Variable DOFs = {dofs}',
          *(['  Linear System Solver = Iterative','  Linear System Iterative Method = BiCGStab',
             '  Linear System Preconditioning = ILU0','  Linear System Convergence Tolerance = Real 1.0e-10',
             '  Linear System Max Iterations = Integer 3000','  Linear System Abort Not Converged = Logical True',
             '  Linear System Residual Output = Integer 100'] if iterative else
            ['  Linear System Solver = Direct','  Linear System Direct Method = UMFPACK']),
          '  Steady State Convergence Tolerance = 1.0e-9',
          '  Nonlinear System Max Iterations = 50' if flow else '  Nonlinear System Max Iterations = 1',
          *([f'  Flow Model = String "{"Stokes" if family=="steady_stokes" else "Full"}"',
             '  Stabilization Method = String "Stabilized"','  Nonlinear System Convergence Tolerance = Real 1.0e-9',
             '  Nonlinear System Newton After Iterations = Integer 3',
             '  Nonlinear System Newton After Tolerance = Real 1.0e-3'] if flow else []),
          *(['  Eigen Analysis = Logical True',f'  Eigen System Values = Integer {modes}',
             '  Eigen System Select = String "SM"','  Eigen System Convergence Tolerance = Real 1.0e-10'] if modes else []),
          'End',
          *(['Solver 2','  Equation = "Linear elasticity"','  Procedure = "StressSolve" "StressSolver"',
             '  Variable = "Displacement"','  Variable DOFs = 3',
             '  Linear System Solver = Direct','  Linear System Direct Method = UMFPACK',
             '  Steady State Convergence Tolerance = 1.0e-9','  Nonlinear System Max Iterations = 1','End'] if thermo else []),
          'Solver 3' if thermo else 'Solver 2','  Equation = "Result output"','  Procedure = "ResultOutputSolve" "ResultOutputSolver"',
          '  Exec Solver = After Saving','  Output File Name = "case"','  Output Directory = "."',
          '  Vtu Format = Logical True','  Binary Output = Logical True','  Single Precision = Logical False',
          '  Displace Mesh = Logical False',
          '  Save Bulk Only = Logical True',
          *(['  Eigen Analysis = Logical True','  Save Eigenvalues = Logical True'] if modes else []),'End']
    for number,(region,_,_) in enumerate(mesh.material_runs,1):
        properties=materials[region]
        text += [f'Body {number}',f'  Target Bodies(1) = {number}','  Equation = 1',f'  Material = {number}']
        if family in ('steady_thermal','transient_thermal','electrostatic') or flow or thermo or diffusion or dynamic:
            text += [f'  Body Force = {number}']
        if transient and not dynamic: text += ['  Initial Condition = 1']
        text += ['End',f'Material {number}']
        if family in ('static_mechanical','modal_mechanical','transient_mechanical'):
            e,nu=properties['young_modulus'],properties['poisson_ratio']
            if e<=0 or not -1<nu<.5:
                raise ContractError('Isotropic elasticity requires positive modulus and -1 < Poisson ratio < 0.5.')
            text += [f'  Youngs Modulus = Real {_number(e)}',f'  Poisson Ratio = Real {_number(nu)}']
            if modes or dynamic:
                density=properties['density']
                if density<=0: raise ContractError('Modal mechanics requires positive density.')
                text += [f'  Density = Real {_number(density)}']
        elif family=='modal_acoustic':
            density,speed=properties['density'],properties['sound_speed']
            if density<=0 or speed<=0: raise ContractError('Acoustics requires positive density and sound speed.')
            text += [f'  Density = Real {_number(density)}',f'  Sound Speed = Real {_number(speed)}']
        elif thermo:
            e,nu,k=properties['young_modulus'],properties['poisson_ratio'],properties['conductivity']
            if e<=0 or not -1<nu<.5 or k<=0:
                raise ContractError('Invalid thermoelastic modulus, Poisson ratio or conductivity.')
            text += [f'  Youngs Modulus = Real {_number(e)}',f'  Poisson Ratio = Real {_number(nu)}',
                     f'  Heat Conductivity = Real {_number(k)}','  Density = Real 1','  Heat Capacity = Real 1',
                     f'  Heat Expansion Coefficient = Real {_number(properties["thermal_expansion"])}',
                     f'  Reference Temperature = Real {_number(reference)}']
        elif family in ('steady_thermal','transient_thermal'):
            k=properties['conductivity']
            if k<=0: raise ContractError('Thermal conductivity must be positive.')
            density,capacity=properties.get('density',1),properties.get('specific_heat',1)
            if density<=0 or capacity<=0:
                raise ContractError('Thermal density and heat capacity must be positive.')
            text += [f'  Heat Conductivity = Real {_number(k)}',f'  Density = Real {_number(density)}',f'  Heat Capacity = Real {_number(capacity)}']
        elif family=='electrostatic':
            epsilon=properties['relative_permittivity']
            if epsilon<=0: raise ContractError('Relative permittivity must be positive.')
            text += [f'  Relative Permittivity = Real {_number(epsilon)}']
        elif family=='magnetostatic_scalar':
            mu=properties['relative_permeability']
            if mu<=0: raise ContractError('Relative magnetic permeability must be positive.')
            text += [f'  Relative Permittivity = Real {_number(mu)}']
        elif diffusion:
            diffusivity=properties['diffusivity']
            if diffusivity<=0: raise ContractError('Mass diffusivity must be positive.')
            text += [f'  Concentration Diffusivity = Real {_number(diffusivity)}','  Density = Real 1',
                     *(f'  Convection Velocity {i+1} = Real {_number(v)}' for i,v in enumerate(properties['advection']))]
        elif flow:
            density,viscosity=properties['density'],properties['dynamic_viscosity']
            if density<=0 or viscosity<=0: raise ContractError('Fluid density and viscosity must be positive.')
            text += [f'  Density = Real {_number(density)}',f'  Viscosity = Real {_number(viscosity)}']
        else:
            k=properties['conductivity']
            if k<=0: raise ContractError('Electrical conductivity must be positive.')
            text += [f'  Electric Conductivity = Real {_number(k)}']
        text += ['End']
        if family in ('steady_thermal','transient_thermal','electrostatic') or thermo:
            source_port,keyword=('power_density','Volumetric Heat Source') if family in ('steady_thermal','transient_thermal','steady_thermoelastic') else ('charge_density','Charge Density')
            source=sum(b['data']['value'] for b in analysis['inputs'] if b['port']==source_port and b['target']['name']==region)
            text += [f'Body Force {number}',f'  {keyword} = Real {_number(source)}','End']
        elif diffusion:
            source=sum(b['data']['value'] for b in analysis['inputs'] if b['port']=='mass_source' and b['target']['name']==region)
            text += [f'Body Force {number}',f'  Concentration Diffusion Source = Real {_number(source)}','End']
        elif dynamic:
            accelerations=[b['data']['value'] for b in analysis['inputs'] if b['port']=='body_acceleration' and b['target']['name']==region]
            load=[properties['density']*sum(v[i] for v in accelerations) for i in range(3)]
            text += [f'Body Force {number}',*(f'  Stress Bodyforce {i+1} = Real {_number(v)}' for i,v in enumerate(load)),'End']
        elif flow:
            accelerations=[b['data']['value'] for b in analysis['inputs'] if b['port']=='body_acceleration' and b['target']['name']==region]
            acceleration=[sum(v[i] for v in accelerations) for i in range(3)]
            text += [f'Body Force {number}',*(f'  Flow Bodyforce {i+1} = Real {_number(v)}' for i,v in enumerate(acceleration)),'End']
    if transient and not dynamic:
        initial_name='Concentration' if diffusion else 'Temperature'
        text += ['Initial Condition 1',f'  {initial_name} = Real {_number(transient[2])}','End']
    for number,conditions in enumerate(groups,1):
        text += [f'Boundary Condition {number}',f'  Target Boundaries(1) = {number}']
        for key,value in conditions:
            if key=='Heat Flux': text += ['  Heat Flux BC = Logical True']
            text += [f'  {key} = Real {_number(value)}']
        text += ['End']
    (directory/'case.sif').write_text('\n'.join(text)+'\n',encoding='ascii')
    return variable.lower(),materials,'iterative_bicgstab_ilu0' if iterative else 'direct_umfpack'


def _read_solution(directory,mesh,variable,width,budget,selected_file=None):
    files=[selected_file] if selected_file else list(directory.rglob('*.vtu'))
    if len(files)!=1 or files[0].stat().st_size>budget:
        raise ContractError('Expected one bounded Elmer VTU result.')
    raw=files[0].read_bytes()
    if len(raw)>budget: raise ContractError('Elmer VTU exceeds its byte budget.')
    marker=b'<AppendedData encoding="raw">'
    index=raw.find(marker)
    appended=None
    if index!=-1:
        offset=index+len(marker)
        while offset<len(raw) and raw[offset] in b' \t\r\n':
            offset+=1
        if raw[offset:offset+1]!=b'_':
            raise ContractError('Malformed Elmer VTU raw data marker.')
        appended=offset+1
        root=ET.fromstring(raw[:index]+b'</VTKFile>')
    else:
        root=ET.fromstring(raw)
    piece=root.find('./UnstructuredGrid/Piece')
    if piece is None or int(piece.get('NumberOfPoints','0'))!=mesh.node_count:
        raise ContractError('Elmer result node count differs from native mesh.')
    byte_order=root.get('byte_order')
    if byte_order not in ('LittleEndian','BigEndian') or root.get('compressor'):
        raise ContractError('Unsupported Elmer VTU byte order or compression.')
    endian='<' if byte_order=='LittleEndian' else '>'
    consumed=[]
    def values(element,count):
        if element is None:
            raise ContractError('Missing Elmer VTU array.')
        fmt=element.get('format',element.get('FORMAT','ascii')).lower()
        if fmt=='ascii':
            result=array('d',(float(v) for v in (element.text or '').split()))
        elif fmt=='appended' and appended is not None:
            typecode,size={'Float64':('d',8),'Int32':('i',4),'UInt8':('B',1)}.get(element.get('type'),(None,0))
            if typecode is None:
                raise ContractError('Unsupported Elmer VTU numeric type.')
            header_type=root.get('header_type','UInt32')
            header_format={'UInt32':'I','UInt64':'Q'}.get(header_type)
            if not header_format: raise ContractError('Unsupported Elmer VTU length header.')
            header_size=struct.calcsize(header_format)
            position=appended+int(element.get('offset','-1'))
            if position<appended or position+header_size>len(raw):
                raise ContractError('Invalid Elmer VTU offset.')
            length=struct.unpack_from(endian+header_format,raw,position)[0]
            end=position+header_size+length
            if length!=count*size or end>len(raw) or any(position<b and end>a for a,b in consumed):
                raise ContractError('Invalid Elmer VTU array size or overlap.')
            consumed.append((position,end))
            result=array(typecode)
            result.frombytes(memoryview(raw)[position+header_size:end])
            if result.itemsize!=size:
                raise ContractError('Unsupported Elmer VTU array storage.')
            if (sys.byteorder=='little')!=(endian=='<'): result.byteswap()
        else:
            raise ContractError('Unsupported Elmer VTU data encoding.')
        if len(result)!=count or not all(isfinite(v) for v in result):
            raise ContractError('Invalid Elmer VTU field data.')
        return result
    points=values(piece.find('./Points/DataArray'),mesh.node_count*3)
    count=mesh.manifest['elements']['count']
    if int(piece.get('NumberOfCells','0'))!=count:
        raise ContractError('Elmer VTU cell count differs from native mesh.')
    cells={node.get('Name','').lower():node for node in piece.findall('./Cells/DataArray')}
    connectivity=values(cells.get('connectivity'),len(mesh.elements))
    if any(actual!=expected for actual,expected in zip(connectivity,mesh.elements)):
        raise ContractError('Elmer VTU connectivity differs from native mesh.')
    offsets=values(cells.get('offsets'),count)
    types=values(cells.get('types'),count)
    if any(v!=(i+1)*mesh.element_width for i,v in enumerate(offsets)) or any(
            v!=(10 if mesh.element_width==4 else 24) for v in types):
        raise ContractError('Elmer VTU cell layout differs from native mesh.')
    fields={node.get('Name','').lower():node for node in piece.findall('./PointData/DataArray')}
    requested=variable if isinstance(variable,dict) else {variable:width}
    data_map={name:values(fields.get(name),mesh.node_count*components) for name,components in requested.items()}
    if any(data.typecode!='d' for data in data_map.values()): raise ContractError('Elmer nodal field must use Float64.')
    data=data_map.get('displacement')
    reference=all(abs(v-expected*.001)<=max(1e-12,abs(expected*.001)*1e-10)
                  for v,expected in zip(points,mesh.points))
    # Some Elmer versions write displaced points for StressSolve even when
    # Displace Mesh is false. Accept the exact returned displacement mapping;
    # all shared results still refer to the original immutable native mesh.
    displaced=data is not None and all(
        abs(v-expected*.001-d)<=max(1e-12,abs(expected*.001)*1e-10)
        for v,expected,d in zip(points,mesh.points,data))
    if not (reference or displaced):
        raise ContractError('Elmer VTU coordinates or node order differ from native mesh.')
    if appended is not None:
        end=max(b for _,b in consumed)
        if raw[end:].strip()!=b'</AppendedData>\n</VTKFile>':
            # Do not accept a truncated result or uninspected appended arrays.
            raise ContractError('Unexpected trailing Elmer VTU data.')
    return data_map if isinstance(variable,dict) else data_map[variable]


def _cross(a,b):
    return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])


def _basis_gradients(mesh,cell,point):
    coords=[mesh.points[3*n:3*n+3] for n in cell[:4]]
    # Coordinates are in mm; gradients below require 1/m. Form inverse
    # using mm differences, then multiply by 1000.
    a,b,c=([coords[j][i]-coords[0][i] for i in range(3)] for j in (1,2,3))
    cross=(_cross(b,c),_cross(c,a),_cross(a,b))
    det=sum(a[i]*cross[0][i] for i in range(3))
    if det<=0: raise ContractError('Invalid tetrahedron orientation.')
    g=[tuple(1000*v/det for v in row) for row in cross]
    g.insert(0,tuple(-sum(row[i] for row in g) for i in range(3)))
    if len(cell)==4: return g
    return [tuple((4*point[n]-1)*v for v in g[n]) for n in range(4)]+[
        tuple(4*(point[i]*g[j][k]+point[j]*g[i][k]) for k in range(3)) for i,j in TET_EDGES]


def _fields(mesh_id,mesh,registry,study,nodal,materials):
    family=study.id
    axis=_integration_axis(mesh)
    count=mesh.manifest['elements']['count']
    domain={'kind':'mesh','id':mesh_id,'sha256':mesh.sha256}
    data={}
    fields=[]
    primary=next(p.id for p in study.outputs if p.association=='node')
    for port in study.outputs:
        q=registry.quantity(port.quantity)
        axes=[{'id':'node','kind':'entity','count':mesh.node_count}] if port.association=='node' else [
            {'id':'element','kind':'entity','count':count},axis]
        fields.append({'id':port.id,'quantity':port.quantity,'unit':q.unit,'frame':'document_world',
                       'association':port.association,'domain':domain,'components':list(q.components),'dtype':'f64le',
                       'shape':[a['count'] for a in axes]+[len(q.components)],'axes':axes})
        if port.association!='node':
            fields[-1]['derived_from']={'field':primary,'method':'native_tetrahedral_shape_gradient'}
        data[port.id]=nodal if port.association=='node' else array('d')
    for region,start,size in mesh.material_runs:
        props=materials[region]
        for element in range(start,start+size):
            cell=_cell(mesh,element)
            for point in axis['coordinates']:
                basis=_basis_gradients(mesh,cell,point)
                width=3 if family in ('static_mechanical','transient_mechanical') else 1
                grad=[[sum(nodal[width*n+d]*b[i] for n,b in zip(cell,basis)) for i in range(3)] for d in range(width)]
                if family=='electrostatic':
                    e=[-v for v in grad[0]]
                    data['electric_field'].extend(e)
                    data['electric_displacement'].extend(v*_EPSILON_0*props['relative_permittivity'] for v in e)
                elif family=='magnetostatic_scalar':
                    h=[-v for v in grad[0]]
                    data['magnetic_field_strength'].extend(h)
                    data['magnetic_flux_density'].extend(v*_MU_0*props['relative_permeability'] for v in h)
                elif family=='steady_electric_current':
                    e=[-v for v in grad[0]]
                    current=[v*props['conductivity'] for v in e]
                    data['electric_field'].extend(e); data['current_density'].extend(current)
                    data['joule_heating'].append(sum(a*b for a,b in zip(e,current)))
                elif family in _DIFFUSION_FAMILIES:
                    diffusive=[-v*props['diffusivity'] for v in grad[0]]
                    weights=point if len(cell)==4 else [v*(2*v-1) for v in point]+[4*point[i]*point[j] for i,j in TET_EDGES]
                    concentration=sum(nodal[n]*w for n,w in zip(cell,weights))
                    data['diffusive_flux'].extend(diffusive)
                    data['mass_flux'].extend(v+concentration*u for v,u in zip(diffusive,props['advection']))
                elif family in ('steady_thermal','transient_thermal'):
                    data['heat_flux'].extend(-v*props['conductivity'] for v in grad[0])
                else:
                    strain=[grad[0][0],grad[1][1],grad[2][2],
                            (grad[0][1]+grad[1][0])/2,(grad[0][2]+grad[2][0])/2,(grad[1][2]+grad[2][1])/2]
                    young,nu=props['young_modulus'],props['poisson_ratio']
                    mu=young/(2*(1+nu)); lam=young*nu/((1+nu)*(1-2*nu))
                    trace=sum(strain[:3])
                    stress=[2*mu*v+(lam*trace if i<3 else 0) for i,v in enumerate(strain)]
                    x,y,z,xy,xz,yz=stress
                    mises=sqrt(((x-y)**2+(x-z)**2+(y-z)**2)/2+3*(xy*xy+xz*xz+yz*yz))
                    data['strain'].extend(strain); data['stress'].extend(stress); data['von_mises'].append(mises)
    return fields,data


def _time_series(mesh_id,mesh,registry,study,materials,files,dt,budget,cancelled,variable='temperature'):
    """Accumulate dense entity-major, time-sampled fields with exact step axes."""
    if sum(p.stat().st_size for p in files)>budget:
        raise ContractError('Elmer transient VTU files exceed the aggregate result budget.')
    result_fields=None
    result={}
    steps=len(files)
    for i,path in enumerate(files):
        if cancelled and cancelled():
            raise ContractError('Elmer transient result import cancelled.')
        nodal=_read_solution(path.parent,mesh,variable,3 if study.id=='transient_mechanical' else 1,budget,path)
        fields,values=_fields(mesh_id,mesh,registry,study,nodal,materials)
        if result_fields is None:
            result_fields=fields
            for f in fields:
                result[f['id']]=array('d',[0])*(len(values[f['id']])*steps)
                f['shape'].insert(1,steps)
                f['axes'].insert(1,{'id':'time','kind':'time','unit':'s','count':steps,
                                    'sample_values':[dt*j for j in range(1,steps+1)]})
        for f in fields:
            name=f['id']; src=values[name]; dest=result[name]
            entities=f['shape'][0]
            stride=len(src)//entities
            for n in range(entities):
                first=(n*steps+i)*stride
                dest[first:first+stride]=src[n*stride:(n+1)*stride]
    return result_fields,result


def _modal_fields(directory,mesh_id,mesh,registry,modes,budget,cancelled,acoustic=False,electromagnetic=False):
    eigenvalues={}
    with (directory/'solver.log').open(encoding='utf-8',errors='replace') as log:
        for line in log:
            match=re.match(r'\s*EigenSolve:\s*(\d+):\s*([+\-0-9.eEdD]+)\s+([+\-0-9.eEdD]+)',line)
            if match:
                index=int(match.group(1))
                value,imaginary=(float(v.replace('D','E')) for v in match.groups()[1:])
                if index in eigenvalues or value<=0 or not isfinite(value) or imaginary!=0:
                    raise ContractError('Elmer modal result requires positive real eigenvalues.')
                eigenvalues[index]=value
    if set(eigenvalues)!=set(range(1,modes+1)):
        raise ContractError('Elmer did not return every requested eigenvalue.')
    files=sorted(directory.glob('case_t*.vtu'))
    if len(files)!=modes or sum(p.stat().st_size for p in files)>budget or mesh.node_count*modes*24>budget:
        raise ContractError('Elmer modal VTU sequence is incomplete or exceeds its budget.')
    mode_axis={'id':'mode','kind':'mode','count':modes,'unit':'1','sample_values':list(range(1,modes+1))}
    source_indices=sorted(eigenvalues,key=eigenvalues.get) if electromagnetic else list(range(1,modes+1))
    frequency=array('d',(sqrt(eigenvalues[i])/(2*pi)*(C0 if electromagnetic else 1.) for i in source_indices))
    if any(b<a for a,b in zip(frequency,frequency[1:])):
        raise ContractError('Elmer eigenfrequencies are out of order.')
    width=1 if acoustic else 3
    shape=array('d',[0])*(mesh.node_count*modes*width)
    for i,source_index in enumerate(source_indices):
        path=files[source_index-1]
        if cancelled and cancelled(): raise ContractError('Elmer modal result import cancelled.')
        if path.name!=f'case_t{source_index:04d}.vtu': raise ContractError('Elmer mode file numbering differs.')
        variable='elfield' if electromagnetic else 'pressure' if acoustic else 'displacement'
        data=_read_solution(directory,mesh,variable,width,budget,path)
        norm=max(hypot(*data[n:n+width]) for n in range(0,len(data),width))
        if not isfinite(norm) or norm<=0: raise ContractError('Elmer returned an empty mode shape.')
        pivot=max(data,key=abs)
        for node in range(mesh.node_count):
            first=(node*modes+i)*width
            shape[first:first+width]=array('d',(v/norm*(1 if pivot>0 else -1) for v in data[node*width:node*width+width]))
    domain={'kind':'mesh','id':mesh_id,'sha256':mesh.sha256}
    fields=[{'id':'mode_frequency','quantity':'electromagnetics.mode_frequency' if electromagnetic else 'acoustics.mode_frequency' if acoustic else 'mechanics.mode_frequency','unit':'Hz','frame':'document_world',
             'association':'global','domain':domain,'components':['value'],'dtype':'f64le',
             'shape':[modes,1],'axes':[mode_axis]},
            {'id':'electric_mode_shape' if electromagnetic else 'mode_shape','quantity':'electromagnetics.electric_mode_shape' if electromagnetic else 'acoustics.mode_shape' if acoustic else 'mechanics.mode_shape','unit':'1','frame':'document_world',
             'association':'node','domain':domain,'components':['value'] if acoustic else ['x','y','z'],'dtype':'f64le',
             'shape':[mesh.node_count,modes,width],'axes':[{'id':'node','kind':'entity','count':mesh.node_count},mode_axis],
             'normalization':'maximum_nodal_vector_magnitude_one','physical_amplitude':'unspecified'}]
    if electromagnetic:
        fields[0]['source_mode_indices']=source_indices
        fields[1]['source_mode_indices']=source_indices
        fields[1]['sampling']='elmer_hcurl_edge_solution_projected_to_nodes'
    return fields,{'mode_frequency':frequency,fields[1]['id']:shape}


def _flow_fields(directory,mesh_id,mesh,registry,study,budget):
    last=None
    with (directory/'solver.log').open(encoding='utf-8',errors='replace') as log:
        for line in log:
            match=re.search(r'FlowSolve:\s*Relative Change\s*:\s*([+\-0-9.eEdD]+)',line)
            if match: last=float(match.group(1).replace('D','E'))
    if last is None or not isfinite(last) or last>1e-9:
        raise ContractError('Elmer stationary flow did not meet its nonlinear convergence tolerance.')
    axis=_integration_axis(mesh)
    count=mesh.manifest['elements']['count']
    if 8*(mesh.node_count*4+count*axis['count']*4)>budget:
        raise ContractError('Elmer flow fields exceed their result budget.')
    data=_read_solution(directory,mesh,{'velocity':3,'pressure':1},None,budget)
    fields=[]
    domain={'kind':'mesh','id':mesh_id,'sha256':mesh.sha256}
    for port in study.outputs:
        quantity=registry.quantity(port.quantity)
        axes=[{'id':'node','kind':'entity','count':mesh.node_count}] if port.association=='node' else [
            {'id':'element','kind':'entity','count':count},axis]
        fields.append({'id':port.id,'quantity':port.quantity,'unit':quantity.unit,
                       'association':port.association,'frame':'document_world','domain':domain,
                       'components':list(quantity.components),'dtype':'f64le','axes':axes,
                       'shape':[a['count'] for a in axes]+[len(quantity.components)]})
        if port.association!='node': data[port.id]=array('d')
    velocity=data['velocity']
    for element in range(count):
        cell=_cell(mesh,element)
        for point in axis['coordinates']:
            basis=_basis_gradients(mesh,cell,point)
            grad=[[sum(velocity[3*n+d]*b[i] for n,b in zip(cell,basis)) for i in range(3)] for d in range(3)]
            data['vorticity'].extend((grad[2][1]-grad[1][2],grad[0][2]-grad[2][0],grad[1][0]-grad[0][1]))
            data['velocity_divergence'].append(sum(grad[i][i] for i in range(3)))
    return fields,data


def _thermo_fields(directory,mesh_id,mesh,registry,materials,reference,budget):
    count=mesh.manifest['elements']['count']
    axis=_integration_axis(mesh)
    if 8*(mesh.node_count*4+count*axis['count']*16)>budget:
        raise ContractError('Elmer thermoelastic fields exceed their result budget.')
    nodal=_read_solution(directory,mesh,{'temperature':1,'displacement':3},None,budget)
    fields,values=_fields(mesh_id,mesh,registry,_MECHANICAL,nodal['displacement'],materials)
    thermal_fields,thermal_values=_fields(mesh_id,mesh,registry,_THERMAL,nodal['temperature'],materials)
    fields.extend(thermal_fields);values.update(thermal_values)
    stress=values['stress']
    for region,start,size in mesh.material_runs:
        props=materials[region]
        bulk_3=props['young_modulus']/(1-2*props['poisson_ratio'])
        for element in range(start,start+size):
            cell=_cell(mesh,element)
            for q,point in enumerate(axis['coordinates']):
                basis=point if len(cell)==4 else [v*(2*v-1) for v in point]+[
                    4*point[i]*point[j] for i,j in TET_EDGES]
                temperature=sum(nodal['temperature'][n]*b for n,b in zip(cell,basis))
                shift=bulk_3*props['thermal_expansion']*(temperature-reference)
                offset=(element*axis['count']+q)*6
                for i in range(3): stress[offset+i]-=shift
    next(f for f in fields if f['id']=='stress')['derived_from']={
        'field':'displacement','temperature_field':'temperature','method':'linear_thermoelastic_shape_gradient'}
    return fields,values


class ElmerAdapter:
    def __init__(self,executable='ElmerSolver'):
        found=shutil.which(os.fspath(executable)) if executable else None
        self.executable=str(Path(found).resolve()) if found else None
        self.version='unknown'
        if self.executable:
            try:
                result=subprocess.run([self.executable,'--version'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                      text=True,timeout=5)
                match=re.search(r'Version:\s+([^\s]+)',result.stdout)
                if match: self.version=match.group(1)
            except (OSError,subprocess.TimeoutExpired):
                pass

    def capabilities(self):
        ready=bool(self.executable and os.name=='posix' and shutil.which('python3'))
        return SolverCapabilities('elmer',self.version,'1',bool(self.executable),ready,
                                  _ELMER_STUDIES)

    def run(self,analysis,meshes,directory,registry,limits,*,cancelled=None):
        if len(meshes)!=1:
            raise ContractError('Elmer currently requires one native mesh.')
        electromagnetic=analysis['study_family']=='modal_electromagnetic'
        modes=analysis.get('settings',{}).get('mode_count') if electromagnetic else _modal_settings(analysis)
        transient=None if modes else _elmer_time_settings(analysis)
        mesh_id,mesh=next(iter(meshes.items()))
        study=next(s for s in self.capabilities().studies if s.id==analysis['study_family'])
        directory=Path(directory).resolve(); directory.mkdir(parents=True,exist_ok=False)
        content=json.dumps(analysis,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        (directory/'analysis.json').write_bytes(content)
        variable,materials,method=_write_deck(directory,analysis,mesh,limits.memory_mib)
        receipt=run_process([self.executable,'case.sif'],directory,limits,cancelled=cancelled)
        receipt['linear_solver']=method
        if receipt['status']=='failed':
            log_path=directory/'solver.log'
            if log_path.exists():
                with log_path.open('rb') as log:
                    log.seek(max(0,log_path.stat().st_size-4096))
                    receipt['solver_diagnostic']=log.read(4096).decode('utf-8',errors='replace').strip()[-2048:]
        fields,values=[],{}
        budget=limits.file_mib*1024*1024
        if receipt['status']=='completed':
            try:
                with (directory/'solver.log').open(encoding='utf-8',errors='replace') as log:
                    finished=False
                    for line in log:
                        if 'ERROR::' in line or 'FATAL' in line:
                            raise ContractError('Elmer reported an error.')
                        finished|='ELMER SOLVER FINISHED' in line
                if not finished: raise ContractError('Elmer did not report successful completion.')
                if study.id=='steady_thermoelastic':
                    fields,values=_thermo_fields(directory,mesh_id,mesh,registry,materials,_reference_temperature(analysis),budget)
                elif study.id=='magnetostatic_current':
                    if mesh.node_count*6*8>budget:
                        raise ContractError('Projected magnetic fields exceed their result budget.')
                    raw=_read_solution(directory,mesh,{'magnetic flux density':3,'magnetic field strength':3},None,budget)
                    for port in study.outputs:
                        quantity=registry.quantity(port.quantity)
                        fields.append({'id':port.id,'quantity':port.quantity,'unit':quantity.unit,
                            'association':'node','frame':'document_world','domain':{'kind':'mesh','id':mesh_id,'sha256':mesh.sha256},
                            'components':list(quantity.components),'dtype':'f64le','axes':[{'id':'node','kind':'entity','count':mesh.node_count}],
                            'shape':[mesh.node_count,3],'sampling':'elmer_hcurl_edge_solution_projected_to_nodes'})
                        values[port.id]=raw[port.id.replace('_',' ')]
                elif study.id in _FLOW_FAMILIES:
                    fields,values=_flow_fields(directory,mesh_id,mesh,registry,study,budget)
                elif modes:
                    fields,values=_modal_fields(directory,mesh_id,mesh,registry,modes,budget,cancelled,study.id=='modal_acoustic',electromagnetic)
                else:
                    width=3 if study.id=='static_mechanical' else 1
                    cells=mesh.manifest['elements']['count']
                    quadrature=_integration_axis(mesh)['count']
                    expected=8*sum(len(registry.quantity(port.quantity).components)*(
                        mesh.node_count if port.association=='node' else cells*quadrature)
                        for port in study.outputs)
                    if expected*(transient[1] if transient else 1)>budget:
                        raise ContractError('Elmer result fields exceed the result byte budget.')
                    if transient:
                        dt,steps,_=transient
                        files=sorted(directory.glob('case_t*.vtu'))
                        if len(files)!=steps or any(path.name!=f'case_t{i:04d}.vtu' for i,path in enumerate(files,1)):
                            raise ContractError('Elmer did not return every requested transient step.')
                        fields,values=_time_series(mesh_id,mesh,registry,study,materials,files,dt,budget,cancelled,variable)
                    else:
                        nodal=_read_solution(directory,mesh,variable,width,budget)
                        fields,values=_fields(mesh_id,mesh,registry,study,nodal,materials)
            except (OSError,ValueError,ET.ParseError) as error:
                receipt.update(status='cancelled' if cancelled and cancelled() else 'failed',reason=str(error)); fields,values=[],{}
        manifest={'schema':RESULT_SCHEMA,'id':analysis['id'],'analysis_sha256':sha256(content).hexdigest(),
                  'backend':{'id':'elmer','version':self.version,'adapter_revision':'1'},
                  'status':receipt['status'],'diagnostics':receipt,'fields':fields}
        path=directory/'result.zip'
        try:
            digest=write_result(path,manifest,values,registry,max_bytes=budget)
        except ContractError as error:
            if receipt['status']!='completed': raise
            receipt.update(status='failed',reason=str(error)); manifest.update(status='failed',fields=[])
            digest=write_result(path,manifest,{},registry,max_bytes=budget)
        return {**receipt,'result_sha256':digest,'result_path':str(path)}
