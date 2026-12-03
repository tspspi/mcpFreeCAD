"""Physical-property intent and per-solid identity are independently validated."""
import asyncio
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest
from mcpfreecad.freecad import cad_materials as mats
from mcpfreecad.app.material_tools import register_material_tools


class Units:
    quantities={
        '1 kg/m^3':(1.e-9,'density'),'7800 kg/m^3':(7.8e-6,'density'),
        '1 MPa':(1000.,'pressure'),'200 GPa':(2.e8,'pressure'),
        '1 ':(1.,'dimensionless'),'0.3':(.3,'dimensionless'),
        '0.5':(.5,'dimensionless'),'-1':(-1.,'dimensionless'),
        '-2 MPa':(-2000.,'pressure'),'nan MPa':(float('nan'),'pressure'),
        '1/K':(1.,'expansion'),'1 1/K':(1.,'expansion'),'-1e-5 1/K':(-1.e-5,'expansion')}
    @classmethod
    def Quantity(cls,text):
        if text not in cls.quantities:raise ValueError('Bad quantity')
        value,unit=cls.quantities[text]
        return SimpleNamespace(Value=value,Unit=unit)


APP=SimpleNamespace(Units=Units)


def test_supplied_units_are_checked_by_the_target_engine_and_values_kept():
    props,numeric=mats.properties({'Density':'7800 kg/m^3','YoungsModulus':'200 GPa','PoissonRatio':'0.3'},APP)
    assert props['Density']=='7800 kg/m^3'
    assert numeric['Density']['value']==7.8e-6
    assert numeric['YoungsModulus']['value']==2.e8


def test_negative_thermal_expansion_is_an_explicit_supported_property():
    props,_=mats.properties({'ThermalExpansionCoefficient':'-1e-5 1/K'},APP)
    assert props['ThermalExpansionCoefficient']=='-1e-5 1/K'


@pytest.mark.parametrize('props',[
    {'Density':'200 GPa'},{'YoungsModulus':'-2 MPa'},{'YoungsModulus':'nan MPa'},
    {'PoissonRatio':'0.5'},{'PoissonRatio':'-1'},{'Density':7800.},
    {'UnknownProperty':'1'},{'Density':'7800\nkg/m^3'},[],False,
])
def test_wrong_dimensions_invalid_constants_and_unparsed_values_are_refused(props):
    with pytest.raises(ValueError):mats.properties(props,APP)


def card(props=None):
    values={'Density':'7800 kg/m^3'} if props is None else props
    obj=SimpleNamespace(Name='Steel',Label='Steel',TypeId='App::MaterialObject',Material=dict(Name='Steel',**values))
    obj.MCPMaterialJson=json.dumps(dict(policy=mats.CARD_POLICY,specification_source='Supplied material data',
        definition_digest=mats._digest(dict(name='Steel',properties=values))))
    return obj


def test_native_card_readback_preserves_provenance_without_inferred_properties():
    data=mats.material_details(card(),APP)
    assert data['definition_current'] and data['properties']=={'Density':'7800 kg/m^3'}
    assert data['specification_source']=='Supplied material data'
    assert not data['visual_appearance_changed'] and not data['solver_assignment_performed']


def test_manual_card_edit_retires_its_validated_definition():
    obj=card();obj.Material['YoungsModulus']='200 GPa'
    data=mats.material_details(obj,APP)
    assert not data['definition_current']
    assert data['properties']['YoungsModulus']=='200 GPa'


class Solid:
    ShapeType='Solid'
    def __init__(self,body,volume=1.):self.body=body;self.Volume=volume
    def cleaned(self):return self
    def exportBrepToString(self):return '\nCASCADE Topology V1\nGeometry '+self.body+'\nTShapes 1\nSo\n\n0111000\n*\n\n+1 0\n'
    def isValid(self):return True
    def isNull(self):return False
    def copy(self,*args):return Solid(self.body,self.Volume)


def source(rows=None):
    solids=[Solid('first'),Solid('second',2.)] if rows is None else rows
    shape=SimpleNamespace(isNull=lambda:False,copy=lambda *args:SimpleNamespace(Placement=None,Solids=solids))
    return SimpleNamespace(Name='Compound',Shape=shape)


SHAPE_APP=SimpleNamespace(Units=Units,Placement=lambda:object())


def test_selection_fingerprints_each_solid_without_mutating_owner():
    obj=source();rows,total=mats._selection(obj,['Solid2'],SHAPE_APP)
    assert total==2 and rows[0]['name']=='Solid2' and rows[0]['volume_mm3']==2.
    assert rows[0]['geometry_sha256']==hashlib.sha256(mats.canonical_brep(Solid('second').exportBrepToString()).encode()).hexdigest()
    assert not hasattr(obj.Shape,'Placement')


def test_total_fingerprint_budget_refuses_large_combined_selections(monkeypatch):
    monkeypatch.setattr(mats,'MAX_SELECTION_BREP',len(Solid('first').exportBrepToString())+8)
    with pytest.raises(ValueError,match='total material fingerprint budget'):
        mats._selection(source(),['Solid1','Solid2'],SHAPE_APP)


@pytest.mark.parametrize('names',[[],['Solid0'],['Face1'],['Solid3'],['Solid1','Solid1'],['Solid01'],True])
def test_invalid_or_duplicate_solid_selections_are_refused(names):
    with pytest.raises(ValueError):mats._selection(source(),names,SHAPE_APP)


def setup_assignment():
    owner=source();material=card();rows,_=mats._selection(owner,['Solid1'],SHAPE_APP)
    data=dict(policy=mats.ASSIGNMENT_POLICY,source=owner.Name,solids=rows,material=material.Name,
        material_digest=mats.material_details(material,APP)['definition_digest'])
    assignment=SimpleNamespace(Name='Assignment',Label='Assigned steel',References=[(owner,['Solid1'])],Material=material,
        MCPMaterialAssignmentJson=json.dumps(data))
    objects={obj.Name:obj for obj in [owner,material,assignment]}
    doc=SimpleNamespace(Name='Fixture',Objects=list(objects.values()),getObject=objects.get)
    return doc,owner,material,assignment


def test_unchanged_solid_assignment_retains_native_card_and_source_links():
    doc,owner,material,obj=setup_assignment()
    result=mats.assignment_details(doc,obj,SHAPE_APP)
    assert result['valid'] and result['geometry_current']
    assert result['material']['name']=='Steel'
    assert not result['material_changed_since_assignment']


@pytest.mark.parametrize('defect',['geometry','native_reference','native_material','manual_card'])
def test_changed_geometry_or_native_links_cannot_qualify_an_assignment(defect):
    doc,owner,material,obj=setup_assignment()
    if defect=='geometry':owner.Shape.copy=lambda *args:SimpleNamespace(Placement=None,Solids=[Solid('changed'),Solid('second')])
    if defect=='native_reference':obj.References=[(owner,['Solid2'])]
    if defect=='native_material':obj.Material=None
    if defect=='manual_card':material.Material['YoungsModulus']='200 GPa'
    result=mats.assignment_details(doc,obj,SHAPE_APP)
    assert not result['valid'] and result['findings'][0]['severity']=='error'


def test_validated_material_updates_remain_linked_and_retire_old_property_evidence():
    doc,owner,material,obj=setup_assignment()
    material.Material['YoungsModulus']='200 GPa'
    material.MCPMaterialJson=json.dumps(dict(policy=mats.CARD_POLICY,specification_source='Revised supplied data',
        definition_digest=mats._digest(dict(name='Steel',properties={'Density':'7800 kg/m^3','YoungsModulus':'200 GPa'}))))
    result=mats.assignment_details(doc,obj,SHAPE_APP)
    assert result['valid'] and result['material_changed_since_assignment']
    assert result['material']['properties']['YoungsModulus']=='200 GPa'


def test_native_paired_snapshot_survives_writer_quantization_without_rounding_source():
    doc,owner,material,obj=setup_assignment()
    data=json.loads(obj.MCPMaterialAssignmentJson)
    data['snapshot_policy']=mats.SNAPSHOT_POLICY
    data['solids'][0]['geometry_sha256']='a'*64  # Historical pre-serialization representation.
    obj.MCPMaterialAssignmentJson=json.dumps(data)
    obj.MCPSolidSnapshots=[Solid('first')]
    result=mats.assignment_details(doc,obj,SHAPE_APP)
    assert result['valid'] and result['binding_mode']=='native_paired_solid_snapshots'
    assert result['original_geometry_provenance'][0]['geometry_sha256']=='a'*64
    assert result['solids'][0]['geometry_sha256']!='a'*64


@pytest.mark.parametrize('defect',['geometry','snapshot_count','unknown_policy'])
def test_native_snapshot_geometry_and_population_remain_checked(defect):
    doc,owner,material,obj=setup_assignment()
    data=json.loads(obj.MCPMaterialAssignmentJson);data['snapshot_policy']=mats.SNAPSHOT_POLICY
    obj.MCPSolidSnapshots=[Solid('first')]
    if defect=='geometry':obj.MCPSolidSnapshots=[Solid('different geometry')]
    if defect=='snapshot_count':obj.MCPSolidSnapshots=[]
    if defect=='unknown_policy':data['snapshot_policy']='unsupported'
    obj.MCPMaterialAssignmentJson=json.dumps(data)
    assert not mats.assignment_details(doc,obj,SHAPE_APP)['valid']


def test_readback_reports_unassigned_solids_and_global_assignment_conflicts():
    doc,owner,material,obj=setup_assignment()
    result=mats.execute('get_cad_material_assignments',dict(source_name='Compound'),SHAPE_APP,None,doc)
    assert result['valid'] and result['unassigned_solids']==['Solid2']
    other=SimpleNamespace(**vars(obj));other.Name='SecondAssignment';doc.Objects.append(other)
    result=mats.execute('get_cad_material_assignments',dict(source_name='Compound'),SHAPE_APP,None,doc)
    assert not result['valid']
    assert result['conflicts']==[dict(source='Compound',solid='Solid1',assignments=['Assignment','SecondAssignment'])]


def test_detached_native_source_link_still_appears_in_scoped_invalid_readback():
    doc,owner,material,obj=setup_assignment();obj.References=[]
    result=mats.execute('get_cad_material_assignments',dict(source_name='Compound'),SHAPE_APP,None,doc)
    assert len(result['assignments'])==1 and not result['valid']


def test_erased_assignment_metadata_cannot_silently_disappear_from_review():
    doc,owner,material,obj=setup_assignment();obj.MCPMaterialAssignmentJson=''
    result=mats.execute('get_cad_material_assignments',dict(source_name='Compound'),SHAPE_APP,None,doc)
    assert len(result['assignments'])==1 and not result['valid']


def test_actual_mcp_serialization_keeps_per_solid_selection_and_quantity_strings():
    server=MCPServer('Material fixture');calls=[]
    def checked(ctx,command,**params):
        calls.append((command,params));return dict(accepted=True)
    register_material_tools(server,checked)
    async def run():
        async with Client(server) as client:
            assert mats.COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
            await client.call_tool('create_cad_material',dict(name='Steel',properties={'Density':'7800 kg/m^3'},specification_source='Supplied card'))
            await client.call_tool('assign_cad_material',dict(material_name='Material',source_name='Compound',solid_names=['Solid2']))
    asyncio.run(run())
    assert calls[0][1]['properties']=={'Density':'7800 kg/m^3'}
    assert calls[1][1]['solid_names']==['Solid2'] and not calls[1][1]['replace_existing']


def test_fingerprint_ignores_only_transient_topology_flags_and_keeps_geometry():
    original=Solid('1111111').exportBrepToString()
    checked=original.replace('0111000\n*','0101000\n*')
    assert mats.canonical_brep(original)==mats.canonical_brep(checked)
    assert 'Geometry 1111111' in mats.canonical_brep(original)
    closed=original.replace('0111000\n*','0111100\n*')
    assert mats.canonical_brep(original)!=mats.canonical_brep(closed)


def test_exact_signed_zero_normalization_preserves_nonzero_and_legacy_geometry_text():
    original=Solid('-0 -0.000e-999 -1e-999 -0.0001 0').exportBrepToString()
    normalized=mats.canonical_brep(original)
    assert 'Geometry 0 0 -1e-999 -0.0001 0' in normalized
    assert 'Geometry -0 -0.000e-999 -1e-999 -0.0001 0' in mats.canonical_brep(original,normalize_signed_zero=False)


@pytest.mark.parametrize('bad',[
    'CASCADE Topology V4\nTShapes 1\nSo\n0111000\n*\n',
    'CASCADE Topology V1\nTShapes 2\nSo\n0111000\n*\n',
    'CASCADE Topology V1\nTShapes 1\nSo\n0111000\nunsupported references\n',
])
def test_unknown_or_ambiguous_brep_flags_fail_closed(bad):
    with pytest.raises(ValueError):mats.canonical_brep(bad)
