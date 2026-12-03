"""Thread nominal intent is explicit and independent of measured drill geometry."""
import asyncio
from copy import deepcopy
import json
import math
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.techdraw_thread_tools import register_techdraw_thread_tools
from mcpfreecad.freecad import techdraw_thread_callouts as threads
from mcpfreecad.freecad import techdraw_dimensions as dims,techdraw_hole_callouts as holes


def params(**changes):
    values=dict(designation='M8',pitch_mm=1.25,tolerance_class='6H',thread_kind='internal',
        handedness='right',circle_role='tap_drill',extent='through',entry_face='Face A',
        specification_source='Approved interface requirement R7')
    values.update(changes)
    return values


def circles(diameter=6.8):
    return [dict(name='Edge'+str(i),curve='Circle',center_mm=[x,0.,0.],
        radius_mm=diameter/2,parameters=[0.,2*math.pi]) for i,x in enumerate((-15.,15.))]


def test_nominal_thread_and_measured_drill_remain_distinct():
    spec=threads.specification(params())
    population=threads._population(circles(),spec)
    assert spec['nominal_diameter_mm']==8. and population['diameter_mm']==6.8
    spec.update(population,decimal_marker=',')
    assert threads.text_lines(spec)==['2× M8×1,25-6H','THREAD THRU','ENTRY: Face A']


def test_left_hand_fine_thread_and_external_class_are_explicit():
    spec=threads.specification(params(designation='M12',pitch_mm=1.,tolerance_class='6g',
        thread_kind='external',handedness='left',circle_role='nominal_envelope',
        extent='specified_length',thread_depth_mm=15.,depth_dimension_name='ShaftLength'))
    spec.update(threads._population(circles(12.),spec),decimal_marker='.')
    assert threads.text_lines(spec)==['2× M12×1-6g-LH','THREAD LENGTH 15','START: Face A']


@pytest.mark.parametrize('change',[
    {'designation':'M8x1.25'}, {'designation':'<b>M8</b>'}, {'designation':'M0'},
    {'designation':'UNC 1/4-20'}, {'pitch_mm':None}, {'pitch_mm':True}, {'pitch_mm':float('nan')},
    {'pitch_mm':8.}, {'tolerance_class':'6g'}, {'tolerance_class':'6H;anything'},
    {'tolerance_class':''}, {'thread_kind':'unknown'}, {'handedness':None},
    {'entry_face':''}, {'entry_face':'A\nB'}, {'specification_source':''},
    {'specification_source':'<script>bad</script>'}, {'circle_role':'drill_guess'},
    {'extent':'unspecified'}, {'extent':'through','thread_depth_mm':8.},
    {'extent':'blind','thread_depth_mm':8.}, {'extent':'blind','depth_dimension_name':'Depth'},
    {'extent':'blind','thread_depth_mm':0.,'depth_dimension_name':'Depth'},
    {'thread_kind':'external','tolerance_class':'6g','circle_role':'tap_drill',
     'extent':'specified_length','thread_depth_mm':8.,'depth_dimension_name':'Length'},
])
def test_missing_or_ambiguous_intent_is_refused(change):
    with pytest.raises(ValueError):threads.specification(params(**change))


@pytest.mark.parametrize('defect',['equal_nominal_tap_drill','larger_drill','nominal_mismatch','unequal','arc','duplicate'])
def test_thread_specification_does_not_authorize_wrong_source_population(defect):
    spec=threads.specification(params())
    rows=circles()
    if defect=='equal_nominal_tap_drill':rows=circles(8.)
    if defect=='larger_drill':rows=circles(9.)
    if defect=='nominal_mismatch':spec['circle_role']='nominal_envelope'
    if defect=='unequal':rows[1]['radius_mm']=4.
    if defect=='arc':rows[0]['parameters']=[0.,math.pi]
    if defect=='duplicate':rows[1]['center_mm']=rows[0]['center_mm']
    with pytest.raises(ValueError):threads._population(rows,spec)


def bound_callout(monkeypatch,blind=False):
    rows=circles()
    part=SimpleNamespace(Name='Body')
    view=SimpleNamespace(Name='Top',Source=[part],Direction=[0.,0.,1.],XDirection=[1.,0.,0.],Rotation=0.)
    def no_cosmetic(name):raise ValueError('Not cosmetic')
    view.getCosmeticEdgeBySelection=no_cosmetic
    options=params(extent='blind',thread_depth_mm=8.,depth_dimension_name='Depth') if blind else params()
    data=threads.specification(options)
    data.update(threads._population(rows,data),policy=threads.POLICY,view='Top',
        frame=threads._frame(view),decimal_marker=',')
    note=SimpleNamespace(Name='Thread',MCPThreadSourceView=view)
    depth_object=object()
    depth=dict(value=12.,references=[dict(view='Section',names=['Edge8'])])
    if blind:
        data.update(available_depth_mm=12.,depth_references=deepcopy(depth['references']))
        note.MCPThreadDepthDimension=depth_object
    note.Text=threads.text_lines(data)
    note.MCPThreadCalloutJson=json.dumps(data)
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'reference',lambda v,name:next(row for row in rows if row['name']==name))
    monkeypatch.setattr(threads,'_available_depth',lambda *args:(depth_object,depth))
    return rows,view,note,data,depth


def test_readback_reports_intent_and_keeps_modeling_limits_visible(monkeypatch):
    _,_,note,_,_=bound_callout(monkeypatch)
    findings=[]
    result=threads.check(None,None,note,findings.append)
    assert result['nominal_diameter_mm']==8. and result['diameter_mm']==6.8
    assert result['quantity']==2 and result['specification_source']=='Approved interface requirement R7'
    assert not result['thread_geometry_verified']
    assert not result['conventional_thread_representation_created']
    assert not result['thread_series_and_tolerance_tables_checked']
    assert findings[0]['check']=='thread_specification_design_review'


@pytest.mark.parametrize('defect',['circle_changed','count_changed','text_changed','source_link','projection','source_part','metadata_nominal'])
def test_stale_geometry_counts_links_or_text_cannot_remain_valid(monkeypatch,defect):
    rows,view,note,data,_=bound_callout(monkeypatch)
    if defect=='circle_changed':rows[1]['center_mm'][0]+=1.
    if defect=='count_changed':data['quantity']=3;note.MCPThreadCalloutJson=json.dumps(data)
    if defect=='text_changed':note.Text[0]='2× M10×1,5-6H'
    if defect=='source_link':note.MCPThreadSourceView=None
    if defect=='projection':view.Rotation=90.
    if defect=='source_part':view.Source=[SimpleNamespace(Name='OtherPart')]
    if defect=='metadata_nominal':data['nominal_diameter_mm']=10.;note.MCPThreadCalloutJson=json.dumps(data)
    findings=[]
    assert threads.check(None,None,note,findings.append) is None
    assert findings[0]['severity']=='error'


@pytest.mark.parametrize('defect',['value','refs','depth_too_long','link','valid'])
def test_blind_thread_retains_available_depth_binding(monkeypatch,defect):
    _,_,note,data,depth=bound_callout(monkeypatch,True)
    if defect=='value':depth['value']=10.
    if defect=='refs':depth['references'][0]['names']=['Edge9']
    if defect=='depth_too_long':data['thread_depth_mm']=14.;note.Text=threads.text_lines(data);note.MCPThreadCalloutJson=json.dumps(data)
    if defect=='link':note.MCPThreadDepthDimension=None
    findings=[]
    result=threads.check(None,None,note,findings.append)
    assert (result is not None)==(defect=='valid')
    if result is not None:
        assert result['thread_depth_mm']==8. and result['available_depth_mm']==12.


def test_cosmetic_circle_cannot_back_a_thread(monkeypatch):
    _,view,note,_,_=bound_callout(monkeypatch)
    view.getCosmeticEdgeBySelection=lambda name:object()
    findings=[]
    assert threads.check(None,None,note,findings.append) is None
    assert findings[0]['severity']=='error'


@pytest.mark.parametrize('raw',['{}','[]','x'*(threads.MAX_METADATA+1)])
def test_unbounded_or_unknown_metadata_is_refused(raw):
    with pytest.raises(ValueError):threads.metadata(SimpleNamespace(MCPThreadCalloutJson=raw))


def depth_frame(monkeypatch,kind='DistanceY',direction=(0.,-1.,0.),x_direction=(1.,0.,0.),rotation=0.):
    part=SimpleNamespace(Name='Body')
    top=SimpleNamespace(Source=[part],Direction=[0.,0.,1.])
    section=SimpleNamespace(Name='Section',Source=[part],Direction=list(direction),XDirection=list(x_direction),Rotation=rotation)
    obj=SimpleNamespace(References2D=[(section,['Edge8'])])
    details=dict(type=kind,dimension_role='controlling',measure_type='Projected',value=12.)
    monkeypatch.setattr(holes,'_depth',lambda *args:(obj,details))
    monkeypatch.setattr(dims,'_verify_dimension_geometry',lambda *args:None)
    monkeypatch.setattr(dims,'reference',lambda *args:dict(curve='Line',vertices_mm=[[0.,0.,0.],[0.,12.,0.]]))
    return top,obj,details


def test_available_depth_axis_is_verified_in_a_true_side_view(monkeypatch):
    view,obj,_=depth_frame(monkeypatch)
    assert threads._available_depth(None,None,view,'Depth')[0] is obj


@pytest.mark.parametrize('kind,direction,rotation',[
    ('DistanceX',(0.,-1.,0.),0.),('DistanceY',(0.,0.,1.),0.),
    ('DistanceY',(0.,-1.,0.),90.),('Distance',(0.,0.,1.),0.),
])
def test_available_depth_refuses_wrong_axis_or_foreshortened_view(monkeypatch,kind,direction,rotation):
    view,_,_=depth_frame(monkeypatch,kind=kind,direction=direction,rotation=rotation)
    with pytest.raises(ValueError):threads._available_depth(None,None,view,'Depth')


def test_rotated_side_view_can_use_its_correct_horizontal_axis(monkeypatch):
    view,obj,_=depth_frame(monkeypatch,kind='DistanceX',rotation=90.)
    assert threads._available_depth(None,None,view,'Depth')[0] is obj


def test_aligned_distance_uses_actual_linear_witnesses(monkeypatch):
    view,obj,_=depth_frame(monkeypatch,kind='Distance')
    assert threads._available_depth(None,None,view,'Depth')[0] is obj
    monkeypatch.setattr(dims,'reference',lambda *args:dict(curve='Line',vertices_mm=[[0.,0.,0.],[12.,0.,0.]]))
    with pytest.raises(ValueError):threads._available_depth(None,None,view,'Depth')


def test_depth_from_another_part_is_refused(monkeypatch):
    view,obj,_=depth_frame(monkeypatch)
    obj.References2D[0][0].Source=[SimpleNamespace(Name='OtherPart')]
    with pytest.raises(ValueError,match='same source part'):threads._available_depth(None,None,view,'Depth')


def test_stale_inspection_is_refused_before_any_document_edit(monkeypatch):
    from mcpfreecad.freecad import techdraw as sheets
    doc=SimpleNamespace(openTransaction=lambda *args:pytest.fail('Edit began before reference validation'))
    monkeypatch.setattr(sheets,'_page',lambda *args:object())
    monkeypatch.setattr(dims,'prepare',lambda *args:None)
    monkeypatch.setattr(dims,'_view',lambda *args:SimpleNamespace())
    def stale(*args):raise ValueError('Projected geometry changed')
    monkeypatch.setattr(dims,'_references',stale)
    with pytest.raises(ValueError,match='Projected geometry changed'):
        threads.execute('create_techdraw_thread_callout',dict(params(),page_name='Sheet',view_name='Top',
            references=[dict(name='Edge0',reference_token='old')]),None,None,doc)


def test_serialized_mcp_retains_explicit_thread_intent():
    server=MCPServer('thread-callout-fixture');calls=[]
    def call(ctx,command,**kwargs):
        calls.append((command,kwargs))
        return dict(valid=True,callout=dict(nominal_diameter_mm=8.,diameter_mm=6.8))
    register_techdraw_thread_tools(server,call)
    async def run():
        async with Client(server) as client:
            assert threads.COMMANDS<={tool.name for tool in (await client.list_tools()).tools}
            result=await client.call_tool('create_techdraw_thread_callout',dict(params(),
                page_name='Sheet',view_name='Top',references=[dict(name='Edge0',reference_token='abc')]))
            assert result.structured_content['callout']['nominal_diameter_mm']==8.
            before=len(calls)
            refusal = await client.call_tool('create_techdraw_thread_callout',dict(params(pitch_mm=True),
                page_name='Sheet',view_name='Top',references=[dict(name='Edge0',reference_token='abc')]))
            assert refusal.is_error
            assert len(calls)==before
            await client.call_tool('get_techdraw_thread_callout',dict(page_name='Sheet',annotation_name='Thread'))
    asyncio.run(run())
    assert calls[0][1]['pitch_mm']==1.25 and calls[0][1]['tolerance_class']=='6H'
    assert calls[0][1]['entry_face']=='Face A' and calls[0][1]['thread_depth_mm'] is None
