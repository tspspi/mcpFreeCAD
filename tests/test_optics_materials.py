"""Per-wrapper optical models and source-bound compound-solid selection."""
import asyncio
import json
import math
from types import SimpleNamespace

from mcp import Client
import pytest

from mcpfreecad.app import server as app
from mcpfreecad.app.optics_tools import target_commands
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad import optics,optics_materials as materials


def provider():
    coefficients={'?':[0]*6,'TestGlass':[1.,0.,0.,10000.,0.,0.]}
    def evaluate(wavelength,values):
        return math.sqrt(1.+values[0]*wavelength**2/(wavelength**2-values[3]))
    return SimpleNamespace(OpticalObject=SimpleNamespace(getMaterials=lambda:coefficients,
        refraction_index_from_sellmeier=evaluate))


class Lens:
    def __init__(self,module):
        object.__setattr__(self,'module',module)
        object.__setattr__(self,'OpticalType','lens')
        object.__setattr__(self,'Material','?')
        object.__setattr__(self,'RefractionIndex',1.)
        object.__setattr__(self,'Sellmeier',[])

    def __setattr__(self,key,value):
        object.__setattr__(self,key,value)
        if key=='RefractionIndex':
            object.__setattr__(self,'Material','?');object.__setattr__(self,'Sellmeier',[])
        elif key=='Sellmeier' and len(value)==6:
            object.__setattr__(self,'RefractionIndex',self.module.OpticalObject.refraction_index_from_sellmeier(580.,value))

    def addProperty(self,*args):pass


def test_catalog_is_supplied_by_target_and_evaluated_at_requested_wavelength():
    module=provider()
    blue=materials.catalog(module,450.)
    red=materials.catalog(module,650.)
    assert [row['name'] for row in blue['materials']]==['TestGlass']
    assert blue['materials'][0]['refraction_index']>red['materials'][0]['refraction_index']
    assert blue['materials'][0]['coefficient_units'][3:]==['nm^2']*3
    assert not blue['materials'][0]['validity_range_verified']


def test_installed_model_pole_is_reported_without_a_fabricated_index():
    result=materials.catalog(provider(),100.)
    assert result['materials'][0]['evaluation_available'] is False
    assert result['materials'][0]['refraction_index'] is None


def test_separate_lenses_keep_independent_catalog_and_constant_materials():
    module=provider();first=Lens(module);second=Lens(module)
    named=materials.set_material(module,first,material_name='TestGlass',specification_source='Glass requirement A')
    constant=materials.set_material(module,second,refraction_index=1.49,specification_source='Lens requirement B')
    assert named['material_name']=='TestGlass' and named['model']=='installed_sellmeier'
    assert constant['refraction_index_at_580_nm']==1.49 and constant['model']=='constant_index'
    materials.set_material(module,first,refraction_index=1.52,specification_source='Revised glass A')
    assert second.RefractionIndex==1.49 and materials.material_details(second)['material_definition_current']
    assert materials.material_details(first)['specification_source']=='Revised glass A'


@pytest.mark.parametrize('kwargs',[
    {},{'material_name':'missing'},{'material_name':'TestGlass','refraction_index':1.5},
    {'refraction_index':True},{'refraction_index':float('nan')},
    {'refraction_index':1.5,'specification_source':''},
])
def test_missing_unknown_or_ambiguous_material_intent_is_refused(kwargs):
    module=provider();lens=Lens(module)
    values=dict(specification_source='Requirement');values.update(kwargs)
    with pytest.raises(ValueError):materials.set_material(module,lens,**values)
    assert not hasattr(lens,'MCPOpticsMaterialJson')


def test_manual_model_change_retires_its_recorded_material_definition():
    module=provider();lens=Lens(module)
    materials.set_material(module,lens,material_name='TestGlass',specification_source='Glass A')
    lens.RefractionIndex=1.7
    assert not materials.material_details(lens)['material_definition_current']
    materials.set_material(module,lens,refraction_index=1.7,specification_source='Revised A')
    assert materials.material_details(lens)['material_definition_current']


def test_legacy_material_is_readable_without_inventing_provenance():
    info=materials.material_details(Lens(provider()))
    assert not info['material_assignment_recorded'] and info['specification_source'] is None
    assert info['material_definition_current'] is None


def placed(name,x=0.):
    pose=SimpleNamespace(toMatrix=lambda:SimpleNamespace(A=[1.,0.,0.,x,0.,1.,0.,0.,0.,0.,1.,0.,0.,0.,0.,1.]))
    obj=SimpleNamespace(Name=name,Placement=pose)
    obj.getGlobalPlacement=lambda:obj.Placement
    return obj


def test_solid_reference_tokens_bind_geometry_and_current_world_pose(monkeypatch):
    source=placed('Compound')
    row=dict(name='Solid1',geometry_sha256='a'*64,volume_mm3=100.)
    monkeypatch.setattr(materials,'_selected',lambda *args:([dict(row)],2))
    doc=SimpleNamespace(Name='Fixture',getObject=lambda name:source)
    ref=dict(object_name='Compound',solid_name='Solid1',reference_token=materials._token(doc,source,row))
    assert materials.selected_references(doc,['Compound'],[ref],None)[0]['solid_name']=='Solid1'
    source.Placement=placed('Other',20.).Placement
    with pytest.raises(ValueError,match='changed'):materials.selected_references(doc,['Compound'],[ref],None)


def test_duplicate_solid_and_mismatched_base_population_are_refused(monkeypatch):
    source=placed('Compound');row=dict(name='Solid1',geometry_sha256='a'*64,volume_mm3=100.)
    monkeypatch.setattr(materials,'_selected',lambda *args:([dict(row)],2))
    doc=SimpleNamespace(Name='Fixture',getObject=lambda name:source)
    ref=dict(object_name='Compound',solid_name='Solid1',reference_token=materials._token(doc,source,row))
    with pytest.raises(ValueError,match='distinct'):materials.selected_references(doc,['Compound'],[ref,ref],None)
    with pytest.raises(ValueError,match='match'):materials.selected_references(doc,['Other'],[ref],None)


def binding_fixture(monkeypatch):
    source=placed('Compound',110.);binder=placed('OpticalSolid',110.)
    binder.Support=[(source,['Solid2'])];binder.BindMode='Synchronized';binder.Relative=False
    obj=SimpleNamespace(Name='Lens',OpticalType='lens',Base=[binder])
    bindings=[dict(source_name=source.Name,solid_name='Solid2',geometry_sha256='b'*64,binder_name=binder.Name)]
    obj.MCPOpticsSolidBindingsJson=json.dumps(dict(policy=materials.SOLID_POLICY,bindings=bindings))
    objects={source.Name:source,binder.Name:binder,obj.Name:obj}
    doc=SimpleNamespace(Name='Fixture',Objects=list(objects.values()),getObject=objects.get,recompute=lambda:None)
    monkeypatch.setattr(materials,'_selected',lambda *args:([dict(name='Solid2',geometry_sha256='b'*64)],2))
    return source,binder,obj,doc


def test_world_move_preserves_material_binding_and_refreshes_optical_solid_placement(monkeypatch):
    source,binder,obj,doc=binding_fixture(monkeypatch)
    source.Placement=placed('NewPose',210.).Placement
    info=materials.binding_details(doc,obj,None)
    assert info['solid_bindings_current'] and not info['solid_placements_current']
    materials.refresh_placements(doc,[obj],None)
    assert materials.binding_details(doc,obj,None)['solid_placements_current']


def test_changed_solid_geometry_and_rebound_native_support_are_refused(monkeypatch):
    source,binder,obj,doc=binding_fixture(monkeypatch)
    binder.Support=[(source,['Solid1'])]
    assert not materials.binding_details(doc,obj,None)['solid_bindings_current']
    with pytest.raises(ValueError):materials.refresh_placements(doc,[obj],None)
    binder.Support=[(source,['Solid2'])]
    monkeypatch.setattr(materials,'_selected',lambda *args:([dict(name='Solid2',geometry_sha256='c'*64)],2))
    assert not materials.binding_details(doc,obj,None)['solid_bindings_current']


def test_partial_target_keeps_older_tools_and_hides_only_new_operations(tmp_path,monkeypatch):
    supported={'list_optics_objects','create_optics_ray','create_optics_element','trace_optics_rays','get_optics_hits','render_optics_scene'}
    support=dict(available=True,implementation='classic-OpticsWorkbench',commands=sorted(supported))
    config=Config();config.stdio.library_root=str(tmp_path/'library');instance,_=app._build_fastmcp_server(config)
    calls=[]
    def call(command,**params):
        calls.append(command)
        return support if command=='get_optics_capabilities' else dict(document='Fixture',objects=[])
    client=SimpleNamespace(call=call,optics_capabilities=lambda:support)
    monkeypatch.setattr(app,'FreeCADBridgeClient',lambda *args:client)
    assert target_commands(client)==supported
    async def run():
        async with Client(instance) as connection:
            names={tool.name for tool in (await connection.list_tools()).tools}
            assert optics.COMMANDS.intersection(names)==supported
            await connection.call_tool('list_optics_objects',{})
            await connection.call_tool('create_optics_element',dict(base_names=['Body'],kind='lens',refraction_index=1.5))
            assert (await connection.call_tool('list_optics_materials',{})).is_error
            before=len([name for name in calls if name=='create_optics_element'])
            assert (await connection.call_tool('create_optics_element',
                dict(base_names=['Body'],kind='lens',material_name='Quartz'))).is_error
            assert len([name for name in calls if name=='create_optics_element'])==before
    asyncio.run(run())


def test_serialized_material_and_solid_inputs_reach_upgraded_target(tmp_path,monkeypatch):
    support=dict(available=True,implementation='classic-OpticsWorkbench',commands=sorted(optics.COMMANDS))
    config=Config();config.stdio.library_root=str(tmp_path/'library');instance,_=app._build_fastmcp_server(config)
    calls=[]
    def call(command,**params):
        calls.append((command,params))
        return support if command=='get_optics_capabilities' else dict(qualified=True)
    bridge=SimpleNamespace(call=call,optics_capabilities=lambda:support)
    monkeypatch.setattr(app,'FreeCADBridgeClient',lambda *args:bridge)
    reference=dict(object_name='Compound',solid_name='Solid2',reference_token='inspected')
    async def run():
        async with Client(instance) as client:
            assert optics.COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
            await client.call_tool('list_optics_materials',dict(wavelength_nm=450.))
            await client.call_tool('get_optics_solid_geometry',dict(object_name='Compound',document_name='Fixture'))
            await client.call_tool('create_optics_element',dict(base_names=['Compound'],kind='lens',
                material_name='Quartz',material_source='Glass requirement',solid_references=[reference]))
            await client.call_tool('set_optics_material',dict(element_name='Lens',refraction_index=1.52,
                specification_source='Revised requirement',solid_references=[reference]))
            before=len(calls)
            assert (await client.call_tool('set_optics_material',dict(element_name='Lens',refraction_index=True,
                specification_source='Invalid numeric input'))).is_error
            assert len(calls)==before
            for key in ('refraction_index','transparency_percent'):
                before=len(calls)
                values=dict(base_names=['Body'],kind='lens',refraction_index=1.5)
                values[key]=True
                assert (await client.call_tool('create_optics_element',values)).is_error
                assert len(calls)==before
    asyncio.run(run())
    create=next(params for command,params in calls if command=='create_optics_element')
    assert create['solid_references']==[reference] and create['material_name']=='Quartz'
    changed=next(params for command,params in calls if command=='set_optics_material')
    assert changed['solid_references']==[reference] and changed['refraction_index']==1.52


def test_constant_only_target_accepts_provenance_and_refuses_named_options(tmp_path,monkeypatch):
    commands=optics.COMMANDS-{'list_optics_materials'}
    support=dict(available=True,implementation='classic-OpticsWorkbench',commands=sorted(commands))
    config=Config();config.stdio.library_root=str(tmp_path/'library');instance,_=app._build_fastmcp_server(config)
    calls=[]
    def call(command,**params):
        calls.append(command)
        return support if command=='get_optics_capabilities' else dict(qualified=True)
    monkeypatch.setattr(app,'FreeCADBridgeClient',lambda *args:SimpleNamespace(call=call,optics_capabilities=lambda:support))
    async def run():
        async with Client(instance) as client:
            names={tool.name for tool in (await client.list_tools()).tools}
            assert 'set_optics_material' in names and 'list_optics_materials' not in names
            await client.call_tool('create_optics_element',dict(base_names=['Body'],kind='lens',
                refraction_index=1.52,material_source='Explicit constant requirement'))
            before=len([name for name in calls if name=='set_optics_material'])
            assert (await client.call_tool('set_optics_material',dict(element_name='Lens',material_name='Quartz',
                specification_source='Named material unavailable'))).is_error
            assert len([name for name in calls if name=='set_optics_material'])==before
    asyncio.run(run())
