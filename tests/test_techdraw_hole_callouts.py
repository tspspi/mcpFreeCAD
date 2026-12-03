"""Hole callouts retain measured size, selected population and depth evidence."""
import asyncio
import json
import math
from types import SimpleNamespace

from mcp import Client
import pytest
from mcpfreecad.app import server as app
from mcpfreecad.config.schema import Config
from mcpfreecad.freecad import techdraw_hole_callouts as holes
from mcpfreecad.freecad import techdraw_dimensions as dims


def circles():
    return [dict(name='Edge'+str(i),curve='Circle',center_mm=[x,0.,0.],
        radius_mm=3.,parameters=[0.,2*math.pi]) for i,x in enumerate((-15.,15.))]


def test_quantity_counts_distinct_inspected_centres_and_uses_measured_diameter():
    result=holes.analyze(circles())
    assert result['quantity']==2 and result['diameter_mm']==6.
    assert [r['center_mm'][0] for r in result['members']]==[-15.,15.]


@pytest.mark.parametrize('defect',['duplicate_name','duplicate_centre','arc','ellipse','unequal','nan','empty','overflow','bad_span'])
def test_geometry_cannot_supply_a_false_population_or_nominal_size(defect):
    rows=circles()
    if defect=='duplicate_name':rows[1]['name']=rows[0]['name']
    if defect=='duplicate_centre':rows[1]['center_mm']=rows[0]['center_mm']
    if defect=='arc':rows[1]['parameters']=[0.,math.pi]
    if defect=='ellipse':rows[1]['curve']='Ellipse'
    if defect=='unequal':rows[1]['radius_mm']=4.
    if defect=='nan':rows[1]['center_mm'][0]=float('nan')
    if defect=='empty':rows=[]
    if defect=='overflow':rows=rows*33
    if defect=='bad_span':rows[1]['parameters']=[0.,float('inf')]
    with pytest.raises(ValueError):holes.analyze(rows)


def test_blind_depth_uses_the_measured_binding_and_iso_decimal_marker():
    data=dict(quantity=4,termination='blind',depth_mm=6.25,decimal_marker=',')
    assert holes.format_spec(data,2)=='4× ⌀%.2f ↧6,25'
    assert '%f' not in holes.format_spec(data,2)


def bound_callout(monkeypatch,termination='unspecified'):
    rows=circles(); population=holes.analyze(rows)
    record=dict(policy=holes.POLICY,view='Top',termination=termination,specification_source='Design requirement',
        precision=1,decimal_marker=',',**population)
    dimension=SimpleNamespace(Name='Holes')
    dimension.MCPHoleCalloutJson=json.dumps(record)
    view=SimpleNamespace(Name='Top')
    details=dict(type='Diameter',arbitrary=False,dimension_role='controlling',value=6.,
        references=[dict(view='Top',names=['Edge0'])],format_spec=holes.format_spec(record,1))
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'reference',lambda v,name:next(row for row in rows if row['name']==name))
    monkeypatch.setattr(dims,'dimension_details',lambda d:details)
    return rows,record,dimension,details


@pytest.mark.parametrize('defect',['moved_unmeasured_member','wrong_count_text','wrong_value','arbitrary','rebound_reference','role'])
def test_same_primary_diameter_cannot_hide_stale_quantity_or_semantics(monkeypatch,defect):
    rows,record,obj,details=bound_callout(monkeypatch)
    if defect=='moved_unmeasured_member':rows[1]['center_mm'][0]+=2.
    if defect=='wrong_count_text':details['format_spec']='3× ⌀%.1f'
    if defect=='wrong_value':details['value']=8.
    if defect=='arbitrary':details['arbitrary']=True
    if defect=='rebound_reference':details['references'][0]['names']=['Edge1']
    if defect=='role':details['dimension_role']='auxiliary'
    findings=[]
    assert holes.check(None,None,obj,findings.append) is None
    assert findings[0]['check']=='hole_callout_stale_or_invalid' and findings[0]['severity']=='error'


def test_through_design_intent_is_retained_and_requires_engineering_review(monkeypatch):
    _,_,obj,_=bound_callout(monkeypatch,'through')
    findings=[]
    result=holes.check(None,None,obj,findings.append)
    assert result['quantity']==2 and not result['termination_geometry_verified']
    assert not result['source_feature_completeness_certified']
    assert result['specification_source']=='Design requirement'
    assert findings[0]['check']=='hole_termination_design_review'


@pytest.mark.parametrize('change',['changed_value','changed_reference','valid'])
def test_blind_depth_cannot_keep_a_stale_literal_after_its_measurement_changes(monkeypatch,change):
    _,record,obj,details=bound_callout(monkeypatch)
    record.update(termination='blind',depth_dimension='Depth',depth_mm=6.,depth_references=[dict(view='Section',names=['Edge3'])])
    obj.MCPHoleCalloutJson=json.dumps(record)
    details['format_spec']=holes.format_spec(record,1)
    measured=dict(value=5. if change=='changed_value' else 6.,references=[dict(view='Section',names=['Edge4' if change=='changed_reference' else 'Edge3'])])
    monkeypatch.setattr(holes,'_axial_depth',lambda *args:(object(),measured))
    findings=[]
    result=holes.check(None,None,obj,findings.append)
    assert (result is not None)==(change=='valid')
    if change!='valid':assert findings[0]['severity']=='error'


@pytest.mark.parametrize('kind,normal,valid',[
    ('DistanceY',[0.,-1.,0.],True),
    ('DistanceX',[0.,-1.,0.],False),
    ('DistanceY',[0.,0.,1.],False),
])
def test_blind_depth_must_follow_full_bore_axis_even_when_value_and_references_match(monkeypatch,kind,normal,valid):
    _,record,obj,details=bound_callout(monkeypatch)
    part=SimpleNamespace(Name='Body')
    top=SimpleNamespace(Name='Top',Source=[part],Direction=[0.,0.,1.])
    side=SimpleNamespace(Name='Section',Source=[part],Direction=normal,XDirection=[1.,0.,0.],Rotation=0.)
    references=[dict(view='Section',names=['Edge8'])]
    record.update(termination='blind',depth_dimension='Depth',depth_mm=6.,depth_references=references)
    obj.MCPHoleCalloutJson=json.dumps(record)
    details['format_spec']=holes.format_spec(record,1)
    measured=dict(type=kind,dimension_role='controlling',measure_type='Projected',value=6.,references=references)
    depth=SimpleNamespace(References2D=[(side,['Edge8'])])
    monkeypatch.setattr(dims,'_view',lambda *args:top)
    monkeypatch.setattr(holes,'_depth',lambda *args:(depth,measured))
    monkeypatch.setattr(dims,'_verify_dimension_geometry',lambda *args:None)
    findings=[]
    result=holes.check(None,None,obj,findings.append)
    assert (result is not None)==valid
    if valid:
        assert result['depth_axis_verified'] and not result['termination_geometry_verified']
    else:
        assert findings[0]['check']=='hole_callout_stale_or_invalid'


def test_unbounded_or_unsupported_metadata_is_refused():
    for raw in ('x'*(holes.MAX_METADATA+1),'[]','{}'):
        with pytest.raises(ValueError):holes.metadata(SimpleNamespace(MCPHoleCalloutJson=raw))


def test_actual_mcp_serialization_exposes_callout_inputs_and_readback(tmp_path,monkeypatch):
    config=Config();config.stdio.library_root=str(tmp_path/'library')
    server,_=app._build_fastmcp_server(config)
    calls=[]
    def call(command,**params):
        calls.append((command,params))
        return dict(callout=dict(quantity=2,diameter_mm=6.,termination_geometry_verified=False))
    monkeypatch.setattr(app,'FreeCADBridgeClient',lambda *args:SimpleNamespace(call=call))
    async def run():
        async with Client(server) as client:
            names={tool.name for tool in (await client.list_tools()).tools}
            assert holes.COMMANDS <= names
            response=await client.call_tool('create_techdraw_hole_callout',dict(page_name='Sheet',view_name='Top',references=[dict(name='Edge0',reference_token='abc')],termination='through',specification_source='Approved design',allow_unverified_presentation=True))
            assert response.structured_content['callout']['quantity']==2
            await client.call_tool('get_techdraw_hole_callout',dict(page_name='Sheet',dimension_name='Holes'))
    asyncio.run(run())
    create=next(params for command,params in calls if command=='create_techdraw_hole_callout')
    assert create['termination']=='through' and create['specification_source']=='Approved design'
    assert create['allow_unverified_presentation'] is True


@pytest.mark.parametrize('role',['auxiliary','theoretically_exact'])
def test_noncontrolling_dimensions_refuse_individual_limits_before_any_edit(role):
    with pytest.raises(ValueError,match='tolerances'):dims._role(role,.1,-.1)


def test_existing_auxiliary_radius_format_is_recognized_from_native_document():
    obj=SimpleNamespace(FormatSpec='R(%.2f)',TheoreticalExact=False)
    assert dims._dimension_role(obj)=='auxiliary'


@pytest.mark.parametrize('region',[
    [-1,0,10,10],[0,-1,10,10],[0,0,0,10],[410,0,20,10],
    [0,290,10,10],[0,0,float('nan'),10],[0,0,True,10],[0,0,10],
])
def test_detail_preview_refuses_unbounded_or_outside_sheet_regions(region):
    from mcpfreecad.freecad.techdraw import preview_region
    with pytest.raises(ValueError):preview_region(region,420.,297.)


def test_detail_preview_keeps_the_sheet_coordinate_contract():
    from mcpfreecad.freecad.techdraw import preview_region
    assert preview_region([100,50,80,40],420.,297.)==[100.,50.,80.,40.]
    assert preview_region(None,420.,297.) is None
