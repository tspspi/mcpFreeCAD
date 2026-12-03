"""Leader routing retains semantic feature/target connections and bounded work."""
import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.techdraw_leader_tools import register_techdraw_leader_tools
from mcpfreecad.freecad import techdraw_leaders as leaders,techdraw_specifications as specs


def test_source_outline_arrow_cannot_stand_in_for_derived_axis_size_association(monkeypatch):
    target=SimpleNamespace(MCPSpecificationJson='managed')
    monkeypatch.setattr(specs,'metadata',lambda obj:dict(kind='geometric_tolerance',feature_scope='axis'))
    with pytest.raises(ValueError,match='measured-diameter dimension attachment'):
        leaders._target_binding(target,None,None,None)


def test_leader_routes_use_absolute_sheet_points_and_remain_bounded():
    assert leaders.route([5.,10.,0.],[[15.,20.],[30.,20.]],100.,80.)==[[5.,10.,0.],[15.,20.,0.],[30.,20.,0.]]
    for waypoints in ([],[[5.,10.]],[[101.,1.]],[[1.,float('nan')]],[[True,1.]],[[1.,1.]]*16):
        with pytest.raises(ValueError):leaders.route([5.,10.,0.],waypoints,100.,80.)


def target_frame():
    data=dict(kind='geometric_tolerance',source_face=dict(surface='Plane'),standard_family='din-iso',
        specification_source='Approved test requirement',font_size_mm=3.5,decimal_marker=',',
        layout=dict(box_center_mm=[100.,150.]),characteristic='flatness',feature_scope='surface',
        zone_shape='parallel_planes',tolerance_mm=.02,precision=3,datums=[],nominal_dimensions=[],
        policy=specs.POLICY,view='Top',projected_reference=dict(name='Edge0'))
    _,layout=specs.symbol_svg(data)
    return SimpleNamespace(MCPSpecificationJson=json.dumps(data)),layout


def test_frame_leader_must_reach_a_side_midpoint_of_its_actual_source_feature():
    target,layout=target_frame();view=SimpleNamespace(Name='Top');row=dict(name='Edge0')
    endpoint=layout['leader_attachment_mm']+[0.]
    assert leaders._target_binding(target,view,row,endpoint)['connection_geometry_verified']
    with pytest.raises(ValueError,match='midpoint'):
        leaders._target_binding(target,view,row,[100.,150.,0.])
    with pytest.raises(ValueError,match='selected source feature'):
        leaders._target_binding(target,view,dict(name='Edge1'),endpoint)
    with pytest.raises(ValueError,match='selected source feature'):
        leaders._target_binding(target,SimpleNamespace(Name='OtherView'),row,endpoint)


def state(monkeypatch):
    from mcpfreecad.freecad import techdraw_dimensions as dims,techdraw as sheets
    view=SimpleNamespace(Name='Top',Source=[SimpleNamespace(Name='Part')],Direction=[0.,0.,1.],
        XDirection=[1.,0.,0.],Rotation=0.,Scale=2.,X=50.,Y=70.,ViewObject=SimpleNamespace(Visibility=True))
    row=dict(name='Vertex0',kind='vertex',point_mm=[1.,2.,0.])
    target=SimpleNamespace(Name='Note',X=100.,Y=120.)
    obj=SimpleNamespace(Name='LeaderLine',Label='FeatureLeader',TypeId='TechDraw::DrawLeaderLine',LeaderParent=view,
        X=1.,Y=2.,Rotation=0.,Scale=1.,ScaleType='Custom',Scalable=False,RotatesWithParent=True,
        AutoHorizontal=False,StartSymbol='Filled Arrow',EndSymbol='None',WayPoints=[[0.,0.,0.],[48.,-46.,0.]],MCPLeaderTarget=target,
        ViewObject=SimpleNamespace(Visibility=True,LineWidth=.35,Color=(0.,0.,0.,1.)))
    data=dict(policy=leaders.POLICY,view='Top',reference='Vertex0',geometry=row,view_frame=leaders.view_frame(view),
        native_state=leaders.native_state(obj),anchor_mm=[1.,2.,0.],waypoints_mm=[[52.,74.,0.],[100.,120.,0.]],
        target=dict(name='Note',position_mm=[100.,120.],connection=dict(kind='annotation',connection_geometry_verified=False)))
    obj.MCPLeaderJson=json.dumps(data)
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'reference',lambda *args:deepcopy(row))
    monkeypatch.setattr(sheets,'_existing_view',lambda *args:target)
    return obj,view,row,target


def test_native_route_snapshot_reports_annotation_attachment_as_a_visual_review(monkeypatch):
    obj,view,row,target=state(monkeypatch);findings=[]
    result=leaders.check(None,None,obj,findings.append)
    assert result['target']=='Note' and not result['target_connection_geometry_verified']
    assert result['coordinate_system']=='sheet_mm_bottom_left' and not findings


@pytest.mark.parametrize('change',['leader_hidden','view_hidden','white','transparent','zero_width','nonfinite_width'])
def test_invisible_leader_cannot_preserve_a_printed_association(monkeypatch,change):
    obj,view,row,target=state(monkeypatch)
    if change=='leader_hidden':obj.ViewObject.Visibility=False
    elif change=='view_hidden':view.ViewObject.Visibility=False
    elif change=='white':obj.ViewObject.Color=(1.,1.,1.,1.)
    elif change=='transparent':obj.ViewObject.Color=(0.,0.,0.,0.)
    elif change=='zero_width':obj.ViewObject.LineWidth=0.
    else:obj.ViewObject.LineWidth=float('nan')
    findings=[]
    assert leaders.check(None,None,obj,findings.append) is None
    assert findings[0]['check']=='leader_stale_or_invalid'


def test_native_leader_origin_is_unscaled_and_unrotated_while_deltas_are_printed_distances():
    view=SimpleNamespace(X=90.,Y=145.,Scale=1.5,Rotation=90.)
    point=[23.4,0.,0.];origin=leaders.native_origin(point,view.Rotation)
    assert origin==pytest.approx([0.,-23.4])
    leader=SimpleNamespace(X=origin[0],Y=origin[1],Scalable=False,RotatesWithParent=True,
        WayPoints=[[0.,0.,0.],[0.,49.9,0.]])
    route=leaders.native_route(leader,view)
    assert route[0]==pytest.approx([125.1,145.,0.])
    assert route[1]==pytest.approx([175.,145.,0.])


@pytest.mark.parametrize('change',['source','route','view','target','link'])
def test_source_route_transform_or_target_edits_retire_the_inspected_leader(monkeypatch,change):
    obj,view,row,target=state(monkeypatch)
    if change=='source':row['point_mm'][0]+=1.
    elif change=='route':obj.WayPoints[1][0]+=1.
    elif change=='view':view.Scale=1.
    elif change=='target':target.X+=10.
    else:obj.MCPLeaderTarget=None
    findings=[]
    assert leaders.check(None,None,obj,findings.append) is None
    assert findings[0]['check']=='leader_stale_or_invalid' and findings[0]['severity']=='error'


def test_serialized_mcp_delivers_the_inspected_source_and_actual_page_waypoints():
    server=MCPServer('Leader test');calls=[]
    def checked(ctx,command,**params):calls.append((command,params));return dict(accepted=True)
    register_techdraw_leader_tools(server,checked)
    async def run():
        async with Client(server) as client:
            await client.call_tool('create_techdraw_leader',dict(page_name='Sheet',view_name='Top',
                reference=dict(name='Edge0',reference_token='current'),anchor_mm=[1.,2.],
                waypoints_mm=[[50.,60.],[80.,60.]],target_name='Frame'))
    asyncio.run(run())
    assert calls[0][0]=='create_techdraw_leader' and calls[0][1]['waypoints_mm']==[[50.,60.],[80.,60.]]
