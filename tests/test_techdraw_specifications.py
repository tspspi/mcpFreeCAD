"""Semantic frame rules preserve engineering intent and detect stale source links."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
import xml.etree.ElementTree as ET

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.techdraw_specification_tools import register_techdraw_specification_tools
from mcpfreecad.freecad import techdraw_specifications as specs

_REAL_FONT_CAP_HEIGHT=specs._font_cap_height


@pytest.mark.parametrize('kind',['datum','geometric_tolerance'])
@pytest.mark.parametrize('state',['valid','missing','stale','wrong_dimension','duplicate'])
def test_derived_feature_requires_one_current_attachment_to_its_measured_size(monkeypatch,kind,state):
    from mcpfreecad.freecad import techdraw_dimension_attachments as attachments
    target=SimpleNamespace(Name='AxisSpecification')
    objects=[] if state=='missing' else [SimpleNamespace(Name='Extension',MCPDimensionAttachmentJson='record',MCPAttachmentTarget=target)]
    if state=='duplicate':objects.append(SimpleNamespace(Name='SecondExtension',MCPDimensionAttachmentJson='record',MCPAttachmentTarget=target))
    page=SimpleNamespace(getAllViews=lambda:objects)
    def checked(document,page,obj,emit):
        if state=='stale':
            emit(dict(check='dimension_attachment_stale_or_invalid',severity='error'))
            return None
        return dict(name=obj.Name,target=target.Name,dimension='OtherSize' if state=='wrong_dimension' else 'Diameter')
    monkeypatch.setattr(attachments,'check',checked)
    data=dict(kind=kind,datum_type='axis',feature_scope='axis',size_dimension={'name':'Diameter'})
    findings=[]
    result=specs._dimension_attachment_state(None,page,target,data,findings.append)
    assert result['required'] and result['verified']==(state=='valid')
    assert any(item['check']=='derived_feature_size_attachment_missing_or_invalid' for item in findings)==(state!='valid')


def test_planar_surface_specification_does_not_require_a_size_dimension_continuation():
    data=dict(kind='geometric_tolerance',feature_scope='surface')
    findings=[]
    result=specs._dimension_attachment_state(None,None,None,data,findings.append)
    assert not result['required'] and not findings


@pytest.mark.parametrize('state',['valid','missing','stale','wrong_target','no_arrow','unchecked_connection'])
def test_surface_frame_requires_a_current_printed_feature_arrow(monkeypatch,state):
    from mcpfreecad.freecad import techdraw_leaders as leaders
    target=SimpleNamespace(Name='Flatness')
    objects=[] if state=='missing' else [SimpleNamespace(Name='SurfaceLeader',MCPLeaderJson='record',MCPLeaderTarget=target)]
    page=SimpleNamespace(getAllViews=lambda:objects)
    def checked(document,page,obj,emit):
        if state=='stale':return None
        return dict(name=obj.Name,target='Other' if state=='wrong_target' else target.Name,
            target_connection_geometry_verified=state!='unchecked_connection',
            native_state=dict(start_symbol='None' if state=='no_arrow' else 'Filled Arrow'))
    monkeypatch.setattr(leaders,'check',checked)
    findings=[]
    result=specs._surface_attachment_state(None,page,target,
        dict(kind='geometric_tolerance',feature_scope='surface'),findings.append)
    assert result['required'] and result['verified']==(state=='valid')
    assert bool(findings)==(state!='valid')
    assert all(row['severity']=='error' for row in findings)


def test_custom_template_without_mcp_profile_reaches_normal_view_validation(monkeypatch):
    from mcpfreecad.freecad import techdraw as sheets,techdraw_dimensions as dims,techdraw_presets as presets
    page=SimpleNamespace(Name='CustomSheet')
    monkeypatch.setattr(sheets,'_page',lambda *args:page)
    monkeypatch.setattr(dims,'prepare',lambda *args:None)
    monkeypatch.setattr(presets,'profile_details',lambda *args:None)
    def missing_view(*args):raise ValueError('Choose an existing projected view')
    monkeypatch.setattr(dims,'_view',missing_view)
    with pytest.raises(ValueError,match='existing projected view'):
        specs.execute('create_techdraw_geometric_tolerance',{'page_name':'CustomSheet','view_name':'Missing'},
            None,None,SimpleNamespace())


def description(characteristic='flatness',surface='Plane',scope='surface',zone='parallel_planes',datums=None):
    return dict(policy=specs.POLICY,kind='geometric_tolerance',view='Top',source_name='Part',face_name='Face1',
        source_face=dict(surface=surface),projected_reference=dict(name='Edge0'),
        standard_family='din-iso',specification_source='Approved engineering requirement',
        font_size_mm=3.5,decimal_marker=',',layout=dict(box_center_mm=[100.,150.]),
        characteristic=characteristic,feature_scope=scope,zone_shape=zone,tolerance_mm=.02,precision=3,
        datums=datums or [],nominal_dimensions=[])


def datum(kind='plane',identifier='A'):
    return dict(name='Datum'+identifier,identifier=identifier,datum_type=kind,source_name='Part',face_name='Face2')


def identifier(surface='Plane'):
    data=description(surface=surface)
    for key in ('characteristic','feature_scope','zone_shape','tolerance_mm','precision','datums','nominal_dimensions'):
        data.pop(key)
    data.update(kind='datum',identifier='A',datum_type='plane' if surface=='Plane' else 'axis')
    data['layout']['attachment_point_mm']=[60.,130.]
    if surface=='Cylinder':data['size_dimension']=dict(name='HoleDiameter')
    return data


@pytest.mark.parametrize('characteristic,surface,scope,zone,datums',[
    ('flatness','Plane','surface','parallel_planes',[]),
    ('roundness','Cylinder','surface','concentric_circles',[]),
    ('cylindricity','Cylinder','surface','coaxial_cylinders',[]),
    ('straightness','Cylinder','axis','cylindrical',[]),
    ('parallelism','Plane','surface','parallel_planes',[datum()]),
    ('parallelism','Cylinder','axis','cylindrical',[datum('axis')]),
    ('perpendicularity','Plane','surface','parallel_planes',[datum()]),
    ('perpendicularity','Cylinder','axis','cylindrical',[datum()]),
    ('coaxiality','Cylinder','axis','cylindrical',[datum('axis')]),
    ('surface_profile','BSplineSurface','surface','equidistant_surfaces',[]),
    ('circular_runout','Cylinder','surface','concentric_circles',[datum('axis')]),
    ('total_runout','Cylinder','surface','coaxial_cylinders',[datum('axis')]),
])
def test_common_geometrical_specifications_have_constrained_feature_zone_and_datum_semantics(characteristic,surface,scope,zone,datums):
    data=description(characteristic,surface,scope,zone,datums)
    if scope=='axis':data['size_dimension']=dict(name='HoleDiameter')
    specs.validate_description(data)
    svg,layout=specs.symbol_svg(data)
    root=ET.fromstring(svg)
    assert root.tag=='{http://www.w3.org/2000/svg}svg'
    assert layout['width_mm']>0 and layout['height_mm']==7.
    assert layout['leader_attachment_mm'][1]==150.


def test_position_requires_actual_nominal_and_datum_support_for_its_axis():
    data=description('position','Cylinder','axis','cylindrical',[datum()])
    data['size_dimension']=dict(name='HoleDiameter')
    with pytest.raises(ValueError,match='combination'):specs.validate_description(data)
    data['nominal_dimensions']=[dict(name='LocationX',unit='mm')]
    specs.validate_description(data)
    svg,_=specs.symbol_svg(data)
    assert '⌀0,020' in svg


def test_angularity_requires_theoretically_exact_angular_support():
    data=description('angularity',datums=[datum()])
    with pytest.raises(ValueError,match='combination'):specs.validate_description(data)
    data['nominal_dimensions']=[dict(name='Angle',unit='deg')]
    specs.validate_description(data)


@pytest.mark.parametrize('characteristic,surface,scope,zone,datums',[
    ('flatness','Plane','surface','parallel_planes',[datum()]),
    ('roundness','Plane','surface','concentric_circles',[]),
    ('cylindricity','Cylinder','surface','cylindrical',[]),
    ('straightness','Plane','surface','parallel_planes',[]),
    ('parallelism','Cylinder','axis','cylindrical',[datum()]),
    ('perpendicularity','Cylinder','axis','cylindrical',[datum('axis')]),
    ('coaxiality','Cylinder','axis','cylindrical',[datum()]),
    ('circular_runout','Plane','surface','concentric_circles',[datum('axis')]),
    ('total_runout','Cylinder','surface','coaxial_cylinders',[]),
    ('surface_profile','Plane','axis','equidistant_surfaces',[]),
])
def test_incompatible_feature_or_datum_combinations_do_not_render_as_valid_frames(characteristic,surface,scope,zone,datums):
    data=description(characteristic,surface,scope,zone,datums)
    if scope=='axis':data['size_dimension']=dict(name='HoleDiameter')
    with pytest.raises(ValueError):specs.symbol_svg(data)


@pytest.mark.parametrize('value',[-1.,0.,float('nan'),float('inf'),True,.0001,.0123456])
def test_tolerance_width_cannot_be_nonpositive_nonfinite_or_silently_rounded(value):
    data=description();data['tolerance_mm']=value
    with pytest.raises(ValueError):specs.validate_description(data)


def test_tolerance_precision_can_be_increased_explicitly_without_changing_the_specification():
    data=description();data.update(tolerance_mm=.0001,precision=4)
    svg,_=specs.symbol_svg(data)
    assert '0,0001' in svg


@pytest.mark.parametrize('value',['I','O','Q','X','A-B','a','A1','AAAA'])
def test_unsupported_ambiguous_or_compound_datum_identifiers_are_refused(value):
    data=identifier();data['identifier']=value
    with pytest.raises(ValueError):specs.symbol_svg(data)


def test_datum_svg_contains_the_identifier_box_connection_and_triangle_at_the_supplied_feature_point():
    data=identifier();before=deepcopy(data)
    svg,layout=specs.symbol_svg(data)
    root=ET.fromstring(svg)
    assert root.find('.//{http://www.w3.org/2000/svg}polygon') is not None
    assert root.find('.//{http://www.w3.org/2000/svg}rect') is not None
    assert root.find('.//{http://www.w3.org/2000/svg}text').text=='A'
    assert layout['leader_attachment_mm']==[60.,130.]
    assert data==before


def test_cylindrical_datum_requires_a_size_dimension_and_datums_cannot_mix_feature_types():
    data=identifier('Cylinder');data.pop('size_dimension')
    with pytest.raises(ValueError,match='size-dimension'):specs.symbol_svg(data)
    data=identifier();data['datum_type']='axis'
    with pytest.raises(ValueError,match='disagrees'):specs.symbol_svg(data)


@pytest.mark.parametrize('field',['modifiers','material_condition','datum_targets','projected_zone','all_around','composite'])
def test_unsupported_modifiers_cannot_silently_disappear_from_the_frame(field):
    data=description();data[field]='requested'
    with pytest.raises(ValueError,match='unsupported'):specs.symbol_svg(data)


def native_state(monkeypatch):
    from mcpfreecad.freecad import techdraw_dimensions as dims
    from mcpfreecad.freecad import brep_identity
    monkeypatch.setattr(brep_identity,'canonical_brep',lambda text:text)
    class Plane:pass
    face=SimpleNamespace(ShapeType='Face',isNull=lambda:False,Surface=Plane(),exportBrepToString=lambda:'unchanged BRep face')
    face.cleaned=lambda:face
    source=SimpleNamespace(Name='Part',Shape=SimpleNamespace(getElement=lambda name:face))
    view=SimpleNamespace(Name='Top',Source=[source],X=50.,Y=70.,Scale=1.,Rotation=0.,Direction=(0.,0.,1.),XDirection=(1.,0.,0.),
        ViewObject=SimpleNamespace(Visibility=True))
    row=dict(name='Edge0',kind='edge',curve='Line',length_mm=10.,vertices_mm=[[0.,0.,0.],[10.,0.,0.]])
    data=description();data.update(source_face=specs.face_signature(face),view_pose=specs._view_pose(view),projected_reference=row)
    data.update(font_family='Fixture font',font_em_mm=5.,lettering_basis='native_font_cap_height')
    monkeypatch.setattr(specs,'_font_cap_height',lambda family,pixels:pixels*.7)
    svg,layout=specs.symbol_svg(data)
    obj=SimpleNamespace(Name='Flatness',TypeId='TechDraw::DrawViewSymbol',MCPSpecificationJson=json.dumps(data),
        Symbol=svg,EditableTexts=[],Scale=specs.NATIVE_SYMBOL_SCALE,ScaleType='Custom',Rotation=0.,X=layout['symbol_center_mm'][0],Y=layout['symbol_center_mm'][1],
        MCPSourceFeature=(source,['Face1']),MCPProjectionView=view,MCPSizeDimension=None,MCPDatums=[],MCPNominalDimensions=[],
        ViewObject=SimpleNamespace(Visibility=True))
    snapshot=SimpleNamespace(ShapeType='Face',isNull=lambda:False,Surface=Plane(),exportBrepToString=lambda:'unchanged BRep face')
    snapshot.cleaned=lambda:snapshot
    obj.MCPSourceFaceSnapshot=snapshot
    from mcpfreecad.freecad import techdraw_leaders as leaders
    leader=SimpleNamespace(Name='FlatnessLeader',MCPLeaderJson='fixture',MCPLeaderTarget=obj)
    monkeypatch.setattr(leaders,'check',lambda *args:dict(name=leader.Name,target=obj.Name,
        target_connection_geometry_verified=True,native_state=dict(start_symbol='Filled Arrow')))
    objects={'Part':source,'Top':view,'Flatness':obj}
    document=SimpleNamespace(getObject=lambda name:objects.get(name))
    page=SimpleNamespace(getAllViews=lambda:[view,obj,leader])
    monkeypatch.setattr(dims,'reference',lambda v,name:deepcopy(row))
    monkeypatch.setattr(dims,'_view',lambda doc,p,name:view)
    return document,page,obj,view,face


def test_native_symbol_semantics_and_source_are_rechecked_without_claiming_attachment_approval(monkeypatch):
    document,page,obj,view,face=native_state(monkeypatch)
    findings=[];result=specs.check(document,page,obj,findings.append)
    assert result['source_links_verified']
    assert not result['feature_outline_correspondence_verified']
    assert findings[0]['check']=='geometrical_specification_attachment_review'
    assert result['lettering']['current_font_metrics_verified']


@pytest.mark.parametrize('which',['symbol','source_view'])
def test_hidden_specification_or_source_view_is_invalid_even_when_geometry_is_unchanged(monkeypatch,which):
    document,page,obj,view,face=native_state(monkeypatch)
    (obj if which=='symbol' else view).ViewObject.Visibility=False
    findings=[]
    assert specs.check(document,page,obj,findings.append) is None
    assert findings[0]['check']=='geometrical_specification_stale_or_invalid'
    assert 'visible' in findings[0]['reason']


@pytest.mark.parametrize('cap',[3250.,3750.,float('nan'),0.])
def test_current_target_font_metrics_cannot_preserve_a_stale_physical_height_claim(monkeypatch,cap):
    document,page,obj,view,face=native_state(monkeypatch)
    monkeypatch.setattr(specs,'_font_cap_height',lambda family,pixels:cap)
    findings=[]
    assert specs.check(document,page,obj,findings.append) is None
    assert findings[0]['check']=='geometrical_specification_stale_or_invalid'


@pytest.mark.parametrize('families,resolved,message',[
    (['Other font'],'Other font','unavailable'),
    (['Fixture font'],'Other font','substituted'),
])
def test_reopening_on_a_target_with_missing_or_substituted_lettering_retires_the_symbol(monkeypatch,families,resolved,message):
    import sys
    document,page,obj,view,face=native_state(monkeypatch)
    # Reinstall the real resolver beneath the semantic/native-state test doubles.
    monkeypatch.setattr(specs,'_font_cap_height',_REAL_FONT_CAP_HEIGHT)
    class Font:
        PreferNoHinting=0
        def __init__(self,family):pass
        def setPixelSize(self,pixels):pass
        def setHintingPreference(self,preference):pass
    qt=SimpleNamespace(QFont=Font,QFontDatabase=lambda:SimpleNamespace(families=lambda:families),
        QFontInfo=lambda font:SimpleNamespace(family=lambda:resolved),
        QFontMetricsF=lambda font:SimpleNamespace(capHeight=lambda:3500.))
    monkeypatch.setitem(sys.modules,'PySide',SimpleNamespace(QtGui=qt))
    findings=[]
    assert specs.check(document,page,obj,findings.append) is None
    assert message in findings[0]['reason']


def test_native_page_membership_uses_object_names_when_freecad_returns_distinct_wrappers(monkeypatch):
    document,page,obj,view,face=native_state(monkeypatch)
    leader=page.getAllViews()[-1]
    page.getAllViews=lambda:[SimpleNamespace(Name='Top'),SimpleNamespace(Name='Flatness'),leader]
    findings=[]
    assert specs.check(document,page,obj,findings.append)['source_links_verified']
    assert not any(item['severity']=='error' for item in findings)


@pytest.mark.parametrize('change',['source','content','source_link','view_position','symbol_scale','datum_links'])
def test_changed_source_links_and_rendered_semantics_are_stale_errors(monkeypatch,change):
    document,page,obj,view,face=native_state(monkeypatch)
    if change=='source':face.exportBrepToString=lambda:'changed BRep face'
    elif change=='content':obj.Symbol=obj.Symbol.replace('0,020','0,200')
    elif change=='source_link':obj.MCPSourceFeature=(obj.MCPSourceFeature[0],['Face2'])
    elif change=='view_position':view.X+=10.
    elif change=='symbol_scale':obj.Scale=2.
    else:obj.MCPDatums=[SimpleNamespace(Name='WrongDatum')]
    findings=[]
    assert specs.check(document,page,obj,findings.append) is None
    assert findings[0]['check']=='geometrical_specification_stale_or_invalid' and findings[0]['severity']=='error'


def test_tolerance_symbol_cannot_be_used_as_its_own_datum_dependency(monkeypatch):
    document,page,obj,view,face=native_state(monkeypatch)
    with pytest.raises(ValueError,match='actual typed datum'):
        specs._datum_refs(document,page,['Flatness'])


@pytest.mark.parametrize('characteristic,scope,source_axis,datum_axis,expected,match',[
    ('parallelism','surface',(0.,0.,1.),(0.,0.,1.),0.,True),
    ('parallelism','axis',(1.,0.,0.),(0.,0.,1.),0.,False),
    ('perpendicularity','surface',(1.,0.,0.),(0.,0.,1.),90.,True),
    ('perpendicularity','axis',(0.,0.,1.),(0.,0.,1.),0.,True),
    ('perpendicularity','axis',(1.,0.,0.),(0.,0.,1.),0.,False),
])
def test_native_plane_or_axis_normals_validate_the_stated_nominal_orientation(characteristic,scope,source_axis,datum_axis,expected,match):
    data=description(characteristic,scope=scope,datums=[datum()])
    data['datums'][0]['face_name']='Face2'
    faces={'Face1':SimpleNamespace(Surface=SimpleNamespace(Axis=source_axis)),
        'Face2':SimpleNamespace(Surface=SimpleNamespace(Axis=datum_axis))}
    doc=SimpleNamespace(getObject=lambda name:SimpleNamespace(Shape=SimpleNamespace(getElement=lambda name:faces[name])))
    relation=specs.nominal_relation(doc,data)
    assert relation['assessed'] and relation['matches'] is match
    assert relation['expected_nominal_angle_deg']==expected and not relation['physical_deviation_measured']


def test_serialized_mcp_preserves_semantic_specification_parameters():
    server=MCPServer('Specification test');calls=[]
    def checked(ctx,command,**params):
        calls.append((command,params));return dict(accepted=True)
    register_techdraw_specification_tools(server,checked)
    reference=dict(name='Edge0',reference_token='current-inspection')
    async def run():
        async with Client(server) as client:
            assert specs.COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
            await client.call_tool('create_techdraw_datum',dict(page_name='Sheet',view_name='Top',source_name='Part',
                face_name='Face1',reference=reference,datum_identifier='A',specification_source='Approved mounting face',anchor_mm=[1.,2.]))
            await client.call_tool('create_techdraw_geometric_tolerance',dict(page_name='Sheet',view_name='Top',source_name='Part',
                face_name='Face2',reference=reference,characteristic='perpendicularity',tolerance_mm=.02,zone_shape='parallel_planes',
                specification_source='Approved orientation requirement',datum_names=['DatumA']))
            refusal = await client.call_tool('create_techdraw_geometric_tolerance',dict(page_name='Sheet',view_name='Top',source_name='Part',
                face_name='Face2',reference=reference,characteristic='flatness',tolerance_mm=True,zone_shape='parallel_planes',
                specification_source='Invalid boolean width'))
            assert refusal.is_error
            assert len(calls)==2
    asyncio.run(run())
    assert calls[0][1]['reference']==reference and calls[0][1]['anchor_mm']==[1.,2.]
    assert calls[1][1]['datum_names']==['DatumA'] and calls[1][1]['nominal_dimension_names']==[]


@pytest.mark.parametrize('original',[None,True,False])
def test_programmatic_placement_temporarily_disables_snapping_and_restores_exact_preference_state(original):
    values={} if original is None else dict(SnapViews=original)
    group=SimpleNamespace(GetContents=lambda:[('Bool',key,value) for key,value in values.items()],
        GetBool=lambda key,default:values.get(key,default),SetBool=lambda key,value:values.__setitem__(key,value),
        RemBool=lambda key:values.pop(key,None))
    App=SimpleNamespace(ParamGet=lambda path:group)
    before=dict(values)
    with pytest.raises(RuntimeError):
        with specs._explicit_placement(App):
            assert values['SnapViews'] is False
            raise RuntimeError('Simulated native placement error')
    assert values==before
