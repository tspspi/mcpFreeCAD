import os
import shutil

import pytest

from mcpfreecad.fem.adapters import SolverRegistry
from mcpfreecad.fem.calculix import CalculixAdapter
from mcpfreecad.fem.contracts import ANALYSIS_SCHEMA
from mcpfreecad.fem.quantities import ContractError, standard_registry
from mcpfreecad.fem.results import read_result
from mcpfreecad.fem.solver_process import RunLimits
from mcpfreecad.volume_mesh.export import boundary_sides, write_native
from mcpfreecad.volume_mesh.handoff import read_native
from mcpfreecad.volume_mesh.sweep import Segment, sweep


CCX = os.environ.get('MCPFREECAD_FEM_TEST_CCX') or shutil.which('ccx')


def binding(id_, port, quantity, unit, value, target, name):
    return {'id': id_, 'port': port, 'target': {'mesh': 'body', 'kind': target, 'name': name},
            'data': {'kind': 'constant', 'quantity': quantity, 'unit': unit, 'value': value}}


def make_mesh(path, order, layered=False):
    segments = None
    if layered:
        segments = (Segment(.5, 2, 'one', ('bottom', 'interface_low'), {}),
                    Segment(1., 2, 'two', ('interface_high', 'top'), {}))
    mesh = sweep((0, 0, 0, 3, 0, 0, 3, 2, 0, 0, 2, 0), (0, 1, 2, 0, 2, 3),
                 {(0, 1): 'front', (1, 2): 'right', (2, 3): 'back', (0, 3): 'left'}, (0, 0, 2),
                 caps=('bottom', 'top'), material_region='solid', order=order, layers=3, segments=segments)
    write_native(path, mesh, boundary_sides(mesh), {'analysis_regions': {'support': ['bottom'], 'load': ['top']}})
    return read_native(path)


def analysis(mesh, family, inputs):
    return {'schema': ANALYSIS_SCHEMA, 'id': 'fixture', 'study_family': family,
            'meshes': [{'id': 'body', 'sha256': mesh.sha256}], 'inputs': inputs}


def mechanical_inputs():
    return [binding('modulus', 'young_modulus', 'mechanics.young_modulus', 'MPa', 2000, 'material_region', 'solid'),
            binding('poisson', 'poisson_ratio', 'mechanics.poisson_ratio', '1', 0, 'material_region', 'solid'),
            binding('fixed', 'displacement', 'mechanics.displacement', 'mm', [0, 0, 0], 'boundary_region', 'support'),
            binding('pressure', 'pressure', 'mechanics.pressure', 'MPa', 5, 'boundary_region', 'load')]


@pytest.mark.skipif(not CCX or os.name != 'posix', reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order', [1, 2])
def test_calculix_compression_result_contract(tmp_path, order):
    mesh = make_mesh(tmp_path / 'mesh.zip', order)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    definition = analysis(mesh, 'static_mechanical', mechanical_inputs())
    result = registry.run('calculix', definition, {'body': mesh}, tmp_path / 'run', RunLimits())
    assert result['status'] == 'completed', result
    _, manifest, values = read_result(result['result_path'], field_ids=['displacement', 'stress', 'strain', 'von_mises'],
                                      expected_sha256=result['result_sha256'])
    assert manifest['fields'][0]['domain']['sha256'] == mesh.sha256
    assert manifest['fields'][0]['unit'] == 'm'
    for i, z in enumerate(mesh.points[2::3]):
        expected = -z * 5 / 2000 * .001
        assert values['displacement'][3*i+2] == pytest.approx(expected, abs=1e-8)
    assert all(value == pytest.approx(-5e6, abs=30000) for value in values['stress'][2::6])
    assert all(value == pytest.approx(-.0025, abs=1.5e-5) for value in values['strain'][2::6])
    assert all(value == pytest.approx(5e6, abs=30000) for value in values['von_mises'])
    stress = next(field for field in manifest['fields'] if field['id'] == 'stress')
    assert stress['axes'][1]['count'] == (1 if order == 1 else 4)


@pytest.mark.skipif(not CCX or os.name != 'posix', reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order', [1, 2])
def test_calculix_layered_thermal_result_contract(tmp_path, order):
    mesh = make_mesh(tmp_path / 'mesh.zip', order, layered=True)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs = [binding('k1', 'conductivity', 'thermal.conductivity', 'W/(m*K)', 1, 'material_region', 'one'),
              binding('k2', 'conductivity', 'thermal.conductivity', 'W/(m*K)', 2, 'material_region', 'two'),
              binding('cold', 'temperature', 'thermal.temperature', 'degC', 0, 'boundary_region', 'support'),
              binding('hot', 'temperature', 'thermal.temperature', 'degC', 100, 'boundary_region', 'load')]
    definition = analysis(mesh, 'steady_thermal', inputs)
    result = registry.run('calculix', definition, {'body': mesh}, tmp_path / 'run', RunLimits())
    assert result['status'] == 'completed', result
    _, manifest, values = read_result(result['result_path'], field_ids=['temperature', 'heat_flux'])
    assert manifest['fields'][0]['unit'] == 'K'
    for actual, z in zip(values['temperature'], mesh.points[2::3]):
        expected = 273.15 + 100 * (min(z, 1) + max(z-1, 0)/2) / 1.5
        assert actual == pytest.approx(expected, abs=.01)
    assert all(value == pytest.approx(-100000/1.5, abs=10) for value in values['heat_flux'][2::3])


@pytest.mark.skipif(not CCX or os.name != 'posix', reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order', [1, 2])
def test_total_force_matches_uniform_pressure(tmp_path, order):
    mesh = make_mesh(tmp_path / 'mesh.zip', order)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs = mechanical_inputs()[:-1]
    inputs.append(binding('force', 'force', 'mechanics.force', 'N', [0, 0, -30], 'boundary_region', 'load'))
    result = registry.run('calculix', analysis(mesh, 'static_mechanical', inputs), {'body': mesh},
                          tmp_path / 'run', RunLimits())
    assert result['status'] == 'completed', result
    _, _, values = read_result(result['result_path'], field_ids=['displacement'])
    assert values['displacement'][-1] == pytest.approx(-.000005, abs=1e-8)


@pytest.mark.skipif(not CCX or os.name != 'posix', reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order', [1, 2])
def test_prescribed_heat_flux_units_and_sign(tmp_path, order):
    mesh = make_mesh(tmp_path / 'mesh.zip', order)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs = [binding('k', 'conductivity', 'thermal.conductivity', 'W/(m*K)', 2, 'material_region', 'solid'),
              binding('cold', 'temperature', 'thermal.temperature', 'K', 293.15, 'boundary_region', 'support'),
              binding('flux', 'heat_flux', 'thermal.normal_heat_flux', 'W/m2', 10000, 'boundary_region', 'load')]
    result = registry.run('calculix', analysis(mesh, 'steady_thermal', inputs), {'body': mesh},
                          tmp_path / 'run', RunLimits())
    assert result['status'] == 'completed', result
    _, _, values = read_result(result['result_path'], field_ids=['temperature', 'heat_flux'])
    for value, z in zip(values['temperature'], mesh.points[2::3]):
        assert value == pytest.approx(293.15 + z * 5, abs=.01)
    assert all(value == pytest.approx(-10000, abs=2) for value in values['heat_flux'][2::3])


def test_registry_discovery_and_mesh_identity_validation(tmp_path):
    mesh = make_mesh(tmp_path / 'mesh.zip', 1)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter('unavailable-calculix-executable'))
    assert registry.discover()[0]['execution_available'] is False
    with pytest.raises(ContractError, match='unavailable'):
        registry.validate('calculix', analysis(mesh, 'static_mechanical', mechanical_inputs()), {'body': mesh})


@pytest.mark.skipif(not CCX or os.name != 'posix', reason='CalculiX and POSIX resource limits required')
def test_volumetric_heat_source_and_cancelled_run(tmp_path):
    mesh = make_mesh(tmp_path / 'mesh.zip', 2)
    registry = SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs = [binding('k', 'conductivity', 'thermal.conductivity', 'W/(m*K)', 2, 'material_region', 'solid'),
              binding('cold', 'temperature', 'thermal.temperature', 'K', 293.15, 'boundary_region', 'support'),
              binding('power', 'power_density', 'thermal.power_density', 'W/m3', 1e7, 'material_region', 'solid')]
    definition = analysis(mesh, 'steady_thermal', inputs)
    result = registry.run('calculix', definition, {'body': mesh}, tmp_path / 'run', RunLimits())
    assert result['status'] == 'completed', result
    _, _, values = read_result(result['result_path'], field_ids=['temperature'])
    for value, z in zip(values['temperature'], mesh.points[2::3]):
        assert value == pytest.approx(293.15 + 5 * (2*z-z*z/2), abs=.01)
    cancelled = registry.run('calculix', definition, {'body': mesh}, tmp_path / 'cancel', RunLimits(),
                             cancelled=lambda: True)
    assert cancelled['status'] == 'cancelled'
    assert read_result(cancelled['result_path'])[1]['fields'] == []


@pytest.mark.skipif(not CCX or os.name!='posix',reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order',[1,2])
def test_cantilever_remeshing_reference(tmp_path,order):
    """Slender elastic beam, compare two mesh resolutions to beam theory."""
    registry=SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs=[binding('modulus','young_modulus','mechanics.young_modulus','MPa',2000,'material_region','solid'),
            binding('poisson','poisson_ratio','mechanics.poisson_ratio','1',.3,'material_region','solid'),
            binding('fixed','displacement','mechanics.displacement','mm',[0,0,0],'boundary_region','support'),
            binding('force','force','mechanics.force','N',[.1,0,0],'boundary_region','load')]
    responses=[]
    levels=((1.5,15),(.65,30),(.4,60)) if order==1 else ((1.5,15),(.65,30))
    for index,(size,layers) in enumerate(levels):
        mesh_path=tmp_path/f'mesh{index}.zip'
        native=sweep((0,0,0,2,0,0,2,2,0,0,2,0),(0,1,2,0,2,3),
            {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,30),
            caps=('bottom','top'),material_region='solid',order=order,layers=layers,size=size)
        write_native(mesh_path,native,boundary_sides(native),{'analysis_regions':{'support':['bottom'],'load':['top']}})
        mesh=read_native(mesh_path)
        result=registry.run('calculix',analysis(mesh,'static_mechanical',inputs),{'body':mesh},
                            tmp_path/f'run{index}',RunLimits(timeout_seconds=90))
        assert result['status']=='completed',result
        _,_,values=read_result(result['result_path'],field_ids=['displacement'])
        top=[values['displacement'][i*3]*1000 for i,z in enumerate(mesh.points[2::3]) if abs(z-30)<1e-9]
        responses.append(sum(top)/len(top))
    expected=.1*30**3/(3*2000*(2*2**3/12))
    if order==1:
        assert all(abs(b-expected)<abs(a-expected) for a,b in zip(responses,responses[1:]))
        assert responses[-1]==pytest.approx(expected,rel=.15)
    else:
        assert responses[1]==pytest.approx(expected,rel=.04)
        assert abs(responses[1]-responses[0])<.02
    (tmp_path/'beam-response.txt').write_text(str(responses))


@pytest.mark.skipif(not CCX or os.name!='posix',reason='CalculiX and POSIX resource limits required')
@pytest.mark.parametrize('order',[1,2])
def test_thermal_volumetric_reference_refinement(tmp_path,order):
    from math import sqrt
    registry=SolverRegistry(standard_registry())
    registry.register(CalculixAdapter(CCX))
    inputs=[binding('k','conductivity','thermal.conductivity','W/(m*K)',2,'material_region','solid'),
            binding('cold','temperature','thermal.temperature','K',293.15,'boundary_region','support'),
            binding('power','power_density','thermal.power_density','W/m3',1e7,'material_region','solid')]
    errors=[]
    for index,(size,layers) in enumerate(((2.,2),(.7,8))):
        mesh_path=tmp_path/f'mesh{index}.zip'
        native=sweep((0,0,0,3,0,0,3,2,0,0,2,0),(0,1,2,0,2,3),
            {(0,1):'front',(1,2):'right',(2,3):'back',(0,3):'left'},(0,0,2),
            caps=('bottom','top'),material_region='solid',order=order,layers=layers,size=size)
        write_native(mesh_path,native,boundary_sides(native),{'analysis_regions':{'support':['bottom'],'load':['top']}})
        mesh=read_native(mesh_path)
        result=registry.run('calculix',analysis(mesh,'steady_thermal',inputs),{'body':mesh},
                            tmp_path/f'run{index}',RunLimits())
        assert result['status']=='completed',result
        _,manifest,values=read_result(result['result_path'],field_ids=['temperature','heat_flux'])
        temp=max(abs(T-(293.15+5*(2*z-z*z/2))) for T,z in zip(values['temperature'],mesh.points[2::3]))
        axis=next(field['axes'][1] for field in manifest['fields'] if field['id']=='heat_flux')
        numerator=denominator=0.
        for cell in range(native.element_count):
            corners=mesh.elements[cell*mesh.element_width:cell*mesh.element_width+4]
            for q,coordinate in enumerate(axis['coordinates']):
                z=sum(w*mesh.points[3*n+2] for w,n in zip(coordinate,corners))
                expected=-1e4*(2-z)
                actual=values['heat_flux'][(cell*axis['count']+q)*3+2]
                numerator+=(actual-expected)**2
                denominator+=expected**2
        errors.append((temp,sqrt(numerator/denominator)))
    if order==1:
        assert errors[1][0]<errors[0][0]
        assert errors[1][1]<errors[0][1]
    else:
        assert max(e[0] for e in errors)<.02
        assert max(e[1] for e in errors)<.002
    (tmp_path/'thermal-errors.txt').write_text(str(errors))
