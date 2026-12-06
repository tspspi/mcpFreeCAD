"""Elmer contract and independent analytical reference tests."""

import os
import shutil

import pytest

from mcpfreecad.fem.adapters import SolverRegistry
from mcpfreecad.fem.elmer import ElmerAdapter
from mcpfreecad.fem.quantities import standard_registry
from mcpfreecad.fem.results import read_result
from mcpfreecad.fem.solver_process import RunLimits
from test_fem_calculix import analysis, binding, make_mesh, mechanical_inputs

ELMER=os.environ.get('MCPFREECAD_FEM_TEST_ELMER') or shutil.which('ElmerSolver')

@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_reference_mechanics(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    result=registry.run('elmer',analysis(mesh,'static_mechanical',mechanical_inputs()),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['displacement','stress','strain','von_mises'])
    for value,z in zip(data['displacement'][2::3],mesh.points[2::3]):
        assert value==pytest.approx(-z*2.5e-6,abs=1e-10)
    assert all(v==pytest.approx(-5e6,rel=1e-5) for v in data['stress'][2::6])
    assert all(v==pytest.approx(5e6,rel=1e-5) for v in data['von_mises'])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_reference_electrostatics(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('epsilon','relative_permittivity','electromagnetics.relative_permittivity','1',1,'material_region','solid'),
            binding('ground','potential','electromagnetics.potential','V',0,'boundary_region','support'),
            binding('bias','potential','electromagnetics.potential','V',300,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'electrostatic',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['potential','electric_field','electric_displacement'])
    for v,z in zip(data['potential'],mesh.points[2::3]):
        assert v==pytest.approx(150*z,abs=1e-6)
    assert all(v==pytest.approx(-150000,rel=1e-6) for v in data['electric_field'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_reference_thermal(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('k','conductivity','thermal.conductivity','W/(m*K)',10,'material_region','solid'),
            binding('cold','temperature','thermal.temperature','K',300,'boundary_region','support'),
            binding('hot','temperature','thermal.temperature','K',310,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'steady_thermal',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['temperature','heat_flux'])
    for v,z in zip(data['temperature'],mesh.points[2::3]):
        assert v==pytest.approx(300+5*z,abs=1e-6)
    assert all(v==pytest.approx(-50000,rel=1e-6) for v in data['heat_flux'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_reference_electric_current(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('conductivity','conductivity','electromagnetics.conductivity','S/m',2,'material_region','solid'),
            binding('ground','potential','electromagnetics.potential','V',0,'boundary_region','support'),
            binding('bias','potential','electromagnetics.potential','V',.5,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'steady_electric_current',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['potential','electric_field','current_density','joule_heating'])
    for value,z in zip(data['potential'],mesh.points[2::3]):
        assert value==pytest.approx(.25*z,abs=1e-8)
    assert all(v==pytest.approx(-500,rel=1e-6) for v in data['current_density'][2::3])
    assert all(v==pytest.approx(125000,rel=1e-6) for v in data['joule_heating'])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_dielectric_interface(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order,layered=True)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('epsilon1','relative_permittivity','electromagnetics.relative_permittivity','1',1,'material_region','one'),
            binding('epsilon2','relative_permittivity','electromagnetics.relative_permittivity','1',2,'material_region','two'),
            binding('ground','potential','electromagnetics.potential','V',0,'boundary_region','support'),
            binding('bias','potential','electromagnetics.potential','V',300,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'electrostatic',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['potential','electric_displacement'])
    for v,z in zip(data['potential'],mesh.points[2::3]):
        assert v==pytest.approx(200*(min(z,1)+max(z-1,0)/2),abs=1e-7)
    assert all(v==pytest.approx(-200000*8.8541878128e-12,rel=1e-6) for v in data['electric_displacement'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
def test_elmer_volume_charge(tmp_path):
    mesh=make_mesh(tmp_path/'mesh.zip',2)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    epsilon=8.8541878128e-12
    inputs=[binding('epsilon','relative_permittivity','electromagnetics.relative_permittivity','1',1,'material_region','solid'),
            binding('charge','charge_density','electromagnetics.charge_density','C/m3',2*epsilon/(.002**2),'material_region','solid'),
            binding('ground','potential','electromagnetics.potential','V',0,'boundary_region','support'),
            binding('bias','potential','electromagnetics.potential','V',0,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'electrostatic',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['potential'])
    for v,z in zip(data['potential'],mesh.points[2::3]):
        assert v==pytest.approx(z*(2-z)/4,abs=1e-8)


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_force_and_flux(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=mechanical_inputs()[:-1]+[binding('load','force','mechanics.force','N',[0,0,-30],'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'static_mechanical',inputs),{'body':mesh},tmp_path/'mechanics',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['displacement'])
    assert data['displacement'][3*(mesh.node_count-1)+2]==pytest.approx(-mesh.points[-1]*2.5e-6,abs=1e-9)
    inputs=[binding('k','conductivity','thermal.conductivity','W/(m*K)',2,'material_region','solid'),
            binding('cold','temperature','thermal.temperature','K',293.15,'boundary_region','support'),
            binding('flux','heat_flux','thermal.normal_heat_flux','W/m2',10000,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'steady_thermal',inputs),{'body':mesh},tmp_path/'heat',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['temperature','heat_flux'])
    for v,z in zip(data['temperature'],mesh.points[2::3]):
        assert v==pytest.approx(293.15+5*z,abs=1e-7)
    assert all(v==pytest.approx(-10000,rel=1e-6) for v in data['heat_flux'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
def test_elmer_invalid_boundary_and_output(tmp_path):
    from mcpfreecad.fem.elmer import _read_solution
    from mcpfreecad.fem.quantities import ContractError
    mesh=make_mesh(tmp_path/'mesh.zip',1)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('epsilon','relative_permittivity','electromagnetics.relative_permittivity','1',1,'material_region','solid'),
            binding('ground','potential','electromagnetics.potential','V',0,'boundary_region','support'),
            binding('bias','potential','electromagnetics.potential','V',300,'boundary_region','load')]
    conflict=inputs+[binding('conflict','potential','electromagnetics.potential','V',1,'boundary_region','support')]
    with pytest.raises(ContractError,match='Overlapping'):
        registry.run('elmer',analysis(mesh,'electrostatic',conflict),{'body':mesh},tmp_path/'invalid',RunLimits())
    result=registry.run('elmer',analysis(mesh,'electrostatic',inputs),{'body':mesh},tmp_path/'valid',RunLimits())
    assert result['status']=='completed',result
    vtu=next((tmp_path/'valid').glob('*.vtu'))
    raw=vtu.read_bytes()
    vtu.write_bytes(raw[:-100])
    with pytest.raises(ContractError,match='size|trailing'):
        _read_solution(tmp_path/'valid',mesh,'potential',1,128*1024*1024)


def test_elmer_registry_discovery(tmp_path,monkeypatch):
    from mcpfreecad.fem import bridge
    from types import SimpleNamespace
    class Preferences:
        def __init__(self,group): self.group=group
        def GetBool(self,key,default): return False
        def GetString(self,key,default):
            return str(tmp_path/('not-ccx' if self.group.endswith('Ccx') else 'not-elmer'))
    app=SimpleNamespace(ParamGet=Preferences)
    solvers=bridge._registry(bridge._solver_executables(app)).discover()
    assert {s['id'] for s in solvers}=={'calculix','elmer'}
    assert not any(s['execution_available'] for s in solvers)


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_transient_uniform_heating(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('k','conductivity','thermal.conductivity','W/(m*K)',10,'material_region','solid'),
            binding('rho','density','material.density','kg/m3',1000,'material_region','solid'),
            binding('cp','specific_heat','thermal.specific_heat','J/(kg*K)',100,'material_region','solid'),
            binding('power','power_density','thermal.power_density','W/m3',200000,'material_region','solid'),
            {'id':'initial','port':'initial_temperature','target':{'mesh':'body','kind':'domain'},
             'data':{'kind':'constant','quantity':'thermal.temperature','unit':'K','value':300}}]
    definition=analysis(mesh,'transient_thermal',inputs)
    definition['settings']={'steps':3,'time_step_s':.5}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['temperature','heat_flux'])
    field=next(f for f in manifest['fields'] if f['id']=='temperature')
    assert field['axes'][1]['sample_values']==[.5,1,1.5]
    assert field['shape']==[mesh.node_count,3,1]
    for i in range(mesh.node_count):
        assert data['temperature'][i*3:(i+1)*3].tolist()==pytest.approx([301,302,303],abs=1e-7)
    assert max(map(abs,data['heat_flux']))<1e-5


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_modal_axial_rod(tmp_path,order):
    from math import hypot,sqrt
    from mcpfreecad.volume_mesh.sweep import sweep
    from mcpfreecad.volume_mesh.export import boundary_sides,write_native
    from mcpfreecad.volume_mesh.handoff import read_native
    geometry=sweep((0,0,0,.2,0,0,.2,.2,0,0,.2,0),(0,1,2,0,2,3),
                   {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,2),
                   caps=('bottom','top'),material_region='solid',order=order,layers=12)
    path=tmp_path/'mesh.zip'
    write_native(path,geometry,boundary_sides(geometry),{'analysis_regions':{'support':['bottom'],'sides':['front','right','back','left']}})
    mesh=read_native(path)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=mechanical_inputs()[:2]+[
        binding('density','density','material.density','kg/m3',1000,'material_region','solid'),
        binding('base','displacement','mechanics.displacement','m',[0,0,0],'boundary_region','support'),
        binding('slide','displacement','mechanics.displacement','m',[0,0,0],'boundary_region','sides')]
    inputs[-1]['target']['components']=['x','y']
    definition=analysis(mesh,'modal_mechanical',inputs)
    definition['settings']={'mode_count':3}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['mode_frequency','mode_shape'])
    frequency=data['mode_frequency']
    first=sqrt(2e9/1000)/(4*.002)
    assert frequency.tolist()==pytest.approx([first,3*first,5*first],rel=.03)
    assert max(hypot(*data['mode_shape'][n:n+3]) for n in range(0,len(data['mode_shape']),3))==pytest.approx(1)
    assert manifest['fields'][1]['normalization']=='maximum_nodal_vector_magnitude_one'


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
@pytest.mark.parametrize('family',['steady_stokes','steady_incompressible_flow'])
def test_elmer_couette_flow(tmp_path,order,family):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    speed=.01
    inputs=[binding('density','density','material.density','kg/m3',1000,'material_region','solid'),
            binding('viscosity','dynamic_viscosity','fluid.dynamic_viscosity','Pa*s',.1,'material_region','solid'),
            binding('fixed','velocity','fluid.velocity','m/s',[0,0,0],'boundary_region','support'),
            binding('moving','velocity','fluid.velocity','m/s',[speed,0,0],'boundary_region','load')]
    for side in ('front','right','back','left'):
        condition=binding('sliding_'+side,'velocity','fluid.velocity','m/s',[0,0,0],'boundary_region',side)
        condition['target']['components']=['y','z']
        inputs.append(condition)
    for side in ('left','right'):
        inputs.append(binding('pressure_'+side,'pressure','fluid.pressure','Pa',0,'boundary_region',side))
    result=registry.run('elmer',analysis(mesh,family,inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['velocity','pressure','vorticity','velocity_divergence'])
    for v,z in zip(data['velocity'][::3],mesh.points[2::3]):
        assert v==pytest.approx(speed*z/2,abs=1e-7)
    assert max(map(abs,data['pressure']))<1e-4
    assert all(v==pytest.approx(speed/.002,abs=1e-5) for v in data['vorticity'][1::3])
    assert max(map(abs,data['velocity_divergence']))<1e-5


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_current_free_magnetostatics(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order,layered=True)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('mu1','relative_permeability','electromagnetics.relative_permeability','1',1,'material_region','one'),
            binding('mu2','relative_permeability','electromagnetics.relative_permeability','1',2,'material_region','two'),
            binding('ground','magnetic_potential','electromagnetics.magnetic_potential','A',0,'boundary_region','support'),
            binding('bias','magnetic_potential','electromagnetics.magnetic_potential','A',3,'boundary_region','load')]
    result=registry.run('elmer',analysis(mesh,'magnetostatic_scalar',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['magnetic_potential','magnetic_field_strength','magnetic_flux_density'])
    for v,z in zip(data['magnetic_potential'],mesh.points[2::3]):
        assert v==pytest.approx(2*(min(z,1)+max(z-1,0)/2),abs=1e-8)
    assert all(v==pytest.approx(-2000*1.25663706212e-6,rel=1e-6) for v in data['magnetic_flux_density'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_steady_thermoelastic(tmp_path,order):
    from test_fem_calculix import thermoelastic_inputs
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    result=registry.run('elmer',analysis(mesh,'steady_thermoelastic',thermoelastic_inputs()),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['temperature','displacement','stress','strain','heat_flux'])
    assert all(v==pytest.approx(310,abs=1e-6) for v in data['temperature'])
    for v,z in zip(data['displacement'][2::3],mesh.points[2::3]):
        assert v==pytest.approx(z*1e-7,abs=1e-9)
    assert all(v==pytest.approx(-200000,rel=.01) for v in data['stress'][::6])
    assert max(abs(v) for v in data['stress'][2::6])<1000


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
@pytest.mark.parametrize('transient',[False,True])
def test_elmer_mass_diffusion(tmp_path,order,transient):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('diffusivity','diffusivity','transport.diffusivity','m2/s',1e-6,'material_region','solid')]
    if transient:
        inputs += [binding('source','mass_source','transport.mass_source','kg/(m3*s)',2,'material_region','solid'),
                   {'id':'initial','port':'initial_concentration','target':{'mesh':'body','kind':'domain'},
                    'data':{'kind':'constant','quantity':'transport.mass_concentration','unit':'kg/m3','value':1}}]
    else:
        inputs += [binding('low','concentration','transport.mass_concentration','kg/m3',1,'boundary_region','support'),
                   binding('high','concentration','transport.mass_concentration','kg/m3',3,'boundary_region','load')]
    definition=analysis(mesh,'transient_diffusion' if transient else 'steady_diffusion',inputs)
    if transient: definition['settings']={'steps':3,'time_step_s':.5}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['concentration','mass_flux'])
    if transient:
        for i in range(mesh.node_count):
            assert data['concentration'][i*3:i*3+3].tolist()==pytest.approx([2,3,4],abs=1e-7)
        assert max(map(abs,data['mass_flux']))<1e-9
    else:
        for v,z in zip(data['concentration'],mesh.points[2::3]):
            assert v==pytest.approx(1+z,abs=1e-7)
        assert all(v==pytest.approx(-.001,abs=1e-8) for v in data['mass_flux'][2::3])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_acoustic_quarter_wave(tmp_path,order):
    from mcpfreecad.volume_mesh.sweep import sweep
    from mcpfreecad.volume_mesh.export import boundary_sides,write_native
    from mcpfreecad.volume_mesh.handoff import read_native
    geometry=sweep((0,0,0,.2,0,0,.2,.2,0,0,.2,0),(0,1,2,0,2,3),
                   {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,2),
                   caps=('bottom','top'),material_region='solid',order=order,layers=12)
    path=tmp_path/'mesh.zip';write_native(path,geometry,boundary_sides(geometry),{'analysis_regions':{'support':['bottom']}})
    mesh=read_native(path)
    registry=SolverRegistry(standard_registry());registry.register(ElmerAdapter(ELMER))
    inputs=[binding('density','density','material.density','kg/m3',1.2,'material_region','solid'),
            binding('speed','sound_speed','acoustics.sound_speed','m/s',340,'material_region','solid'),
            binding('release','pressure_release','acoustics.pressure','Pa',0,'boundary_region','support')]
    definition=analysis(mesh,'modal_acoustic',inputs);definition['settings']={'mode_count':3}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['mode_frequency','mode_shape'])
    first=340/(4*.002)
    assert data['mode_frequency'].tolist()==pytest.approx([first,3*first,5*first],rel=.03)
    assert max(map(abs,data['mode_shape']))==pytest.approx(1)
    assert manifest['fields'][1]['quantity']=='acoustics.mode_shape'


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
def test_elmer_transient_mechanics_rigid_translation(tmp_path,order):
    from test_fem_calculix import rigid_dynamic_inputs
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    definition=analysis(mesh,'transient_mechanical',rigid_dynamic_inputs())
    definition['settings']={'steps':4,'time_step_s':.001}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['displacement','stress'])
    field=next(f for f in manifest['fields'] if f['id']=='displacement')
    assert field['axes'][1]['sample_values']==[.001,.002,.003,.004]
    for j in range(4):
        values=[data['displacement'][(i*4+j)*3+2] for i in range(mesh.node_count)]
        assert max(values)-min(values)<1e-8
        # Newmark starts with zero acceleration before the constant step load.
        expected=1e-6*((j+1)**2-(j+1)+.5)
        assert values[0]==pytest.approx(expected,abs=1e-7)
    assert max(map(abs,data['stress']))<1000


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
def test_elmer_electromagnetic_cavity_modes(tmp_path):
    from math import sqrt,hypot
    from mcpfreecad.fem.elmer_em import C0
    from mcpfreecad.volume_mesh.sweep import sweep
    from mcpfreecad.volume_mesh.export import boundary_sides,write_native
    from mcpfreecad.volume_mesh.handoff import read_native
    geometry=sweep((0,0,0,200,0,0,200,150,0,0,150,0),(0,1,2,0,2,3),
        {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,100),
        caps=('bottom','top'),material_region='vacuum',order=1,layers=5,size=30)
    path=tmp_path/'mesh.zip'
    write_native(path,geometry,boundary_sides(geometry),{'analysis_regions':{'wall':list(geometry.boundary)}})
    mesh=read_native(path)
    registry=SolverRegistry(standard_registry());registry.register(ElmerAdapter(ELMER))
    inputs=[binding('epsilon','relative_permittivity','electromagnetics.relative_permittivity','1',1,'material_region','vacuum'),
            binding('mu','relative_permeability','electromagnetics.relative_permeability','1',1,'material_region','vacuum'),
            binding('pec','tangential_electric_field','electromagnetics.tangential_electric_field','V/m',0,'boundary_region','wall')]
    definition=analysis(mesh,'modal_electromagnetic',inputs)
    expected=C0/2*sqrt((1/.2)**2+(1/.15)**2)
    definition['settings']={'mode_count':1,'target_frequency_hz':expected*.97}
    result=registry.run('elmer',definition,{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['mode_frequency','electric_mode_shape'])
    assert data['mode_frequency'][0]==pytest.approx(expected,rel=.03)
    assert max(hypot(*data['electric_mode_shape'][i:i+3]) for i in range(0,len(data['electric_mode_shape']),3))==pytest.approx(1)
    assert manifest['fields'][1]['sampling']=='elmer_hcurl_edge_solution_projected_to_nodes'


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
@pytest.mark.parametrize('order',[1,2])
@pytest.mark.parametrize('advection',[False,True])
def test_elmer_diffusion_flux_and_advection(tmp_path,order,advection):
    mesh=make_mesh(tmp_path/'mesh.zip',order)
    registry=SolverRegistry(standard_registry()); registry.register(ElmerAdapter(ELMER))
    inputs=[binding('D','diffusivity','transport.diffusivity','m2/s',1e-6,'material_region','solid'),
            binding('low','concentration','transport.mass_concentration','kg/m3',1,'boundary_region','support')]
    if advection:
        inputs += [binding('high','concentration','transport.mass_concentration','kg/m3',3,'boundary_region','load'),
                   binding('velocity','advection_velocity','fluid.velocity','m/s',[0,0,.001],'material_region','solid'),
                   binding('source','mass_source','transport.mass_source','kg/(m3*s)',1,'material_region','solid')]
    else:
        inputs.append(binding('flux','mass_flux','transport.normal_mass_flux','kg/(m2*s)',.001,'boundary_region','load'))
    result=registry.run('elmer',analysis(mesh,'steady_diffusion',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,_,data=read_result(result['result_path'],field_ids=['concentration','diffusive_flux','mass_flux'])
    assert data['concentration'].tolist()==pytest.approx([1+z for z in mesh.points[2::3]],abs=1e-7)
    assert all(v==pytest.approx(-.001,abs=1e-8) for v in data['diffusive_flux'][2::3])
    if advection:
        assert min(data['mass_flux'][2::3])>=-1e-8
        assert max(data['mass_flux'][2::3])<=.00200001
    else:
        assert data['mass_flux']==data['diffusive_flux']


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
def test_elmer_impressed_current_magnetostatics(tmp_path):
    from math import sqrt
    from mcpfreecad.volume_mesh.sweep import sweep
    from mcpfreecad.volume_mesh.export import boundary_sides,write_native
    from mcpfreecad.volume_mesh.handoff import read_native
    geometry=sweep((0,0,0,200,0,0,200,150,0,0,150,0),(0,1,2,0,2,3),
        {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,100),
        caps=('bottom','top'),material_region='solid',order=1,layers=5,size=30)
    path=tmp_path/'mesh.zip'
    write_native(path,geometry,boundary_sides(geometry),{'analysis_regions':{'fixed':['left','right','bottom','top']}})
    mesh=read_native(path)
    registry=SolverRegistry(standard_registry());registry.register(ElmerAdapter(ELMER))
    inputs=[binding('mu','relative_permeability','electromagnetics.relative_permeability','1',1,'material_region','solid'),
            binding('J','current_density','electromagnetics.current_density','A/m2',[0,0,100000],'material_region','solid'),
            binding('fixed','tangential_magnetic_vector_potential','electromagnetics.tangential_magnetic_vector_potential','T*m',0,'boundary_region','fixed')]
    result=registry.run('elmer',analysis(mesh,'magnetostatic_current',inputs),{'body':mesh},tmp_path/'run',RunLimits())
    assert result['status']=='completed',result
    _,manifest,data=read_result(result['result_path'],field_ids=['magnetic_flux_density','magnetic_field_strength'])
    mu=1.25663706212e-6
    B=data['magnetic_flux_density'];H=data['magnetic_field_strength']
    error=[b-mu*100000*(x*.001-.1) for b,x in zip(B[1::3],mesh.points[::3])]
    assert sqrt(sum(e*e for e in error)/len(error))<.00055
    assert max(map(abs,B[::3]))<.001
    assert max(abs(b-mu*h) for b,h in zip(B,H))<1e-9
    assert all(f['sampling']=='elmer_hcurl_edge_solution_projected_to_nodes' for f in manifest['fields'])


@pytest.mark.skipif(not ELMER or os.name!='posix',reason='Requires ElmerSolver')
def test_elmer_standard_and_configured_discovery_matches_mesh(tmp_path,monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace
    from mcpfreecad.fem import bridge
    from mcpfreecad.volume_mesh.solver_capabilities import external_solvers
    actual=str(Path(ELMER).resolve())
    (tmp_path/'ElmerSolver').symlink_to(actual)
    monkeypatch.setenv('PATH',str(tmp_path)+os.pathsep+os.environ.get('PATH',''))
    for standard in (True,False):
        class Preferences:
            def GetBool(self,key,default): return standard
            def GetString(self,key,default): return actual if 'elmer' in key.lower() else ''
        app=SimpleNamespace(ParamGet=lambda group:Preferences())
        registry=bridge._registry(bridge._solver_executables(app))
        solver=next(s for s in registry.discover() if s['id']=='elmer')
        assert registry.adapter('elmer').executable==actual
        assert solver['detected'] and solver['execution_available'] and solver['backend_version']!='unknown'
        mesh=next(s for s in external_solvers(app) if s['id']=='elmer')
        assert mesh['detected'] and mesh['mcp_execution_available']
        assert set(mesh['study_families'])=={s['id'] for s in solver['studies']}
        assert mesh['typical_result_fields']=={s['id']:[p['id'] for p in s['outputs']] for s in solver['studies']}
