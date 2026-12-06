"""Lossless electromagnetic cavity eigenmodes using Elmer's H(curl) solver.

The scalar eigenvalue is computed in a wave-speed-normalized system with SI
geometry. Field visualization imports Elmer's explicitly projected nodal E
mode and normalizes its arbitrary amplitude.
"""

from math import isfinite,pi,hypot

from .adapters import InputPort,OutputPort,StudyCapabilities,StudySetting
from .continuum import _material_properties,_number,_sides
from .quantities import ContractError
from ..volume_mesh.sweep import TET_FACES

C0=299792458.0
EM_MODAL=StudyCapabilities('modal_electromagnetic',('tet4',),(
    InputPort('relative_permittivity','electromagnetics.relative_permittivity',('material_region',),True),
    InputPort('relative_permeability','electromagnetics.relative_permeability',('material_region',),True),
    InputPort('tangential_electric_field','electromagnetics.tangential_electric_field',('boundary_region',),True),
),(
    OutputPort('mode_frequency','electromagnetics.mode_frequency','global'),
    OutputPort('electric_mode_shape','electromagnetics.electric_mode_shape','node'),
),('eigenmode',),(
    StudySetting('mode_count','integer','1',minimum=1,maximum=20,description='Number of modes near the target frequency'),
    StudySetting('target_frequency_hz','real','Hz',minimum=0,minimum_exclusive=True,
                 description='Positive target frequency for shift-invert; excludes zero curl gradient modes'),
))


def write_em_modal_deck(directory,analysis,mesh,write_mesh):
    settings=analysis.get('settings',{})
    modes=settings.get('mode_count')
    target=settings.get('target_frequency_hz')
    if type(modes) is not int or not 1<=modes<=20 or type(target) not in (int,float) or not isfinite(target) or target<=0:
        raise ContractError('Electromagnetic modes require a positive target frequency and 1..20 modes.')
    shift=(2*pi*target/C0)**2
    if not isfinite(shift) or shift<=0:
        raise ContractError('Electromagnetic eigenfrequency shift is outside its numerical range.')
    materials=_material_properties(analysis,mesh,('relative_permittivity','relative_permeability'))
    exterior={pair for group in mesh.manifest['boundary_groups'] if group['location']=='exterior'
              for pair in _sides(mesh,group['name'])}
    pec=set()
    for b in analysis['inputs']:
        if b['port']=='tangential_electric_field':
            if b['data']['value']!=0:
                raise ContractError('Lossless cavity mode PEC boundaries require zero tangential electric field.')
            pec.update(_sides(mesh,b['target']['name']))
    if pec!=exterior:
        raise ContractError('PEC cavity mode analysis requires all exterior faces to be covered.')
    write_mesh(directory/'mesh',mesh,{(('E {e}',0.),):sorted(pec)})
    text=['Header','  CHECK KEYWORDS Warn','  Mesh DB "." "mesh"','End',
          'Simulation','  Coordinate System = Cartesian 3D','  Simulation Type = Steady State',
          '  Steady State Max Iterations = 1','  Output Intervals = 1','  Max Output Level = 4','End',
          'Constants','  Permittivity of Vacuum = Real 1','  Permeability of Vacuum = Real 1','End',
          'Equation 1','  Active Solvers(3) = 1 2 3','End',
          'Solver 1','  Equation = VectorWave','  Variable = E','  Procedure = "EMWaveSolver" "EMWaveSolver"',
          '  Linear System Solver = Direct','  Linear System Direct Method = UMFPACK',
          '  Use Global Mass Matrix = Logical True','  Eigen Analysis = Logical True',
          f'  Eigen System Values = Integer {modes}','  Eigen System Convergence Tolerance = Real 1.0e-10',
          '  Eigen System Select = String "smallest magnitude"',f'  Eigen System Shift = Real {_number(shift)}','End',
          'Solver 2','  Equation = "calcfields"','  Procedure = "EMWaveSolver" "EMWaveCalcFields"',
          '  Linear System Symmetric = Logical False','  Calculate Elemental Fields = Logical False',
          '  Calculate Nodal Fields = Logical True','  Linear System Solver = Direct',
          '  Linear System Direct Method = UMFPACK','  Steady State Convergence Tolerance = Real 1',
          '  Calculate Electric field derivatives = Logical True','  Exec Solver = Before Saving','End',
          'Solver 3','  Equation = "result output"','  Procedure = "ResultOutputSolve" "ResultOutputSolver"',
          '  Exec Solver = After Saving','  Output File Name = "case"','  Output Directory = "."',
          '  Vtu Format = Logical True','  Binary Output = Logical True','  Single Precision = Logical False',
          '  Save Bulk Only = Logical True','  Eigen Analysis = Logical True',
          '  Eigen Vector Component = String "re"','End']
    for i,(region,_,_) in enumerate(mesh.material_runs,1):
        epsilon,mu=(materials[region][key] for key in ('relative_permittivity','relative_permeability'))
        if epsilon<=0 or mu<=0:
            raise ContractError('Lossless dielectric cavity requires positive isotropic permittivity and permeability.')
        text += [f'Body {i}',f'  Target Bodies(1) = {i}','  Equation = 1',f'  Material = {i}','End',
                 f'Material {i}',f'  Relative Permittivity = Real {_number(epsilon)}',
                 f'  Relative Permeability = Real {_number(mu)}','End']
    text += ['Boundary Condition 1','  Target Boundaries(1) = 1','  E {e} = Real 0','End']
    (directory/'case.sif').write_text('\n'.join(text)+'\n',encoding='ascii')
    return 'elfield',materials,'direct_umfpack_hcurl'


MAGNETIC_CURRENT=StudyCapabilities('magnetostatic_current',('tet4',),(
    InputPort('relative_permeability','electromagnetics.relative_permeability',('material_region',),True),
    InputPort('current_density','electromagnetics.current_density',('material_region',),True),
    InputPort('tangential_magnetic_vector_potential','electromagnetics.tangential_magnetic_vector_potential',('boundary_region',),True),
),(
    OutputPort('magnetic_flux_density','electromagnetics.magnetic_flux_density','node'),
    OutputPort('magnetic_field_strength','electromagnetics.magnetic_field_strength','node'),
))


def write_magnetic_current_deck(directory,analysis,mesh,write_mesh):
    # One homogeneous material, constant divergence-free impressed current;
    # general conductor interfaces and coil circuit coupling are not provided.
    if len(mesh.material_runs)!=1:
        raise ContractError('Impressed-current magnetostatics currently requires one homogeneous material region.')
    materials=_material_properties(analysis,mesh,('relative_permeability','current_density'))
    props=next(iter(materials.values()))
    mu=props['relative_permeability']
    if mu<=0: raise ContractError('Magnetic permeability must be positive.')
    exterior={pair for group in mesh.manifest['boundary_groups'] if group['location']=='exterior'
              for pair in _sides(mesh,group['name'])}
    fixed=set()
    for b in analysis['inputs']:
        if b['port']=='tangential_magnetic_vector_potential':
            if b['data']['value']!=0:
                raise ContractError('Only homogeneous tangential magnetic vector potential is supported.')
            fixed.update(_sides(mesh,b['target']['name']))
    if not fixed or not fixed<=exterior:
        raise ContractError('Magnetic vector potential boundaries must be exterior faces.')
    # A prescribed impressed current must not cross a natural magnetic
    # wall: the natural tangential H condition implies zero normal curl H.
    current=props['current_density']
    magnitude=hypot(*current)
    for element,side in exterior-fixed:
        cell=mesh.elements[4*element:4*element+4]
        a,b,c=[mesh.points[3*cell[i]:3*cell[i]+3] for i in TET_FACES[side]]
        u,v=[b[i]-a[i] for i in range(3)],[c[i]-a[i] for i in range(3)]
        normal=(u[1]*v[2]-u[2]*v[1],u[2]*v[0]-u[0]*v[2],u[0]*v[1]-u[1]*v[0])
        if abs(sum(j*n for j,n in zip(current,normal)))>1e-10*magnitude*hypot(*normal):
            raise ContractError('Impressed current crosses an unconstrained natural magnetic boundary.')
    groups={(('AV {e}',0.),):sorted(fixed)}
    if exterior-fixed: groups[()]=sorted(exterior-fixed)
    write_mesh(directory/'mesh',mesh,groups)
    text=['Header','  CHECK KEYWORDS Warn','  Mesh DB "." "mesh"','End',
          'Simulation','  Coordinate System = Cartesian 3D','  Simulation Type = Steady State',
          '  Steady State Max Iterations = 1','  Output Intervals = 1','  Max Output Level = 4','End',
          'Constants','  Permeability of Vacuum = Real 1.25663706212e-6','End',
          'Body 1','  Target Bodies(1) = 1','  Equation = 1','  Material = 1','  Body Force = 1','End',
          'Material 1',f'  Relative Permeability = Real {_number(mu)}','  Electric Conductivity = Real 0','End',
          'Body Force 1',*[f'  Current Density {i} = Real {_number(j)}' for i,j in enumerate(props['current_density'],1)],'End',
          'Equation 1','  Active Solvers(3) = 1 2 3','End',
          'Solver 1','  Equation = MGDynamics','  Variable = AV',
          '  Procedure = "MagnetoDynamics" "WhitneyAVSolver"','  Edge Basis = Logical True',
          '  Use Tree Gauge = Logical True','  Linear System Solver = Direct','  Linear System Direct Method = UMFPACK',
          '  Nonlinear System Max Iterations = Integer 1','  Steady State Convergence Tolerance = Real 1e-9','End',
          'Solver 2','  Equation = MGDynamicsCalc','  Procedure = "MagnetoDynamics" "MagnetoDynamicsCalcFields"',
          '  Potential Variable = String "AV"','  Calculate Current Density = Logical False',
          '  Calculate Electric Field = Logical False','  Calculate Magnetic Field Strength = Logical True',
          '  Calculate Magnetic Flux Density = Logical True','  Calculate Joule Heating = Logical False',
          '  Calculate Magnetic Vector Potential = Logical False','  Calculate Nodal Fields = Logical True',
          '  Calculate Elemental Fields = Logical False','  Linear System Solver = Direct',
          '  Linear System Direct Method = UMFPACK','  Exec Solver = Before Saving','End',
          'Solver 3','  Equation = "result output"','  Procedure = "ResultOutputSolve" "ResultOutputSolver"',
          '  Exec Solver = After Saving','  Output File Name = "case"','  Output Directory = "."',
          '  Vtu Format = Logical True','  Binary Output = Logical True','  Single Precision = Logical False',
          '  Save Bulk Only = Logical True','End','Boundary Condition 1','  Target Boundaries(1) = 1',
          '  AV {e} = Real 0','End']
    if exterior-fixed: text += ['Boundary Condition 2','  Target Boundaries(1) = 2','End']
    (directory/'case.sif').write_text('\n'.join(text)+'\n',encoding='ascii')
    return 'magnetic flux density',materials,'direct_umfpack_hcurl'
