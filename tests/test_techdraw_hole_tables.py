"""Hole tables retain actual geometry and bind their rendered native evidence."""
import asyncio
from copy import deepcopy
import json
import math
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.app.techdraw_hole_table_tools import register_techdraw_hole_table_tools
from mcpfreecad.freecad import techdraw_hole_tables as tables,techdraw_dimensions as dims


def circle(name='Edge0',center=None,radius=4.):
    return dict(name=name,kind='edge',curve='Circle',center_mm=center or [15.,15.,0.],
        radius_mm=radius,parameters=[0.,2*math.pi])


def test_mixed_diameters_and_negative_coordinates_preserve_measurement_precision():
    rows=[circle(center=[-1.123456789123,4.,0.]),circle('Edge1',[60.,-3.,0.],7.)]
    result=tables.measured_rows(rows,['H1','H2'],[5.,5.,0.])
    assert result[0]['x_mm']==-6.123456789123
    assert result[0]['y_mm']==-1.
    assert result[1]['diameter_mm']==14.
    assert result[1]['y_mm']==-8.


@pytest.mark.parametrize('defect',['arc','line','zero_radius','nonfinite','duplicate_name','duplicate_center',
    'duplicate_id','origin_id','markup_id','empty_id','too_long_id','empty','too_many'])
def test_ambiguous_feature_populations_are_refused(defect):
    rows=[circle(),circle('Edge1',[60.,15.,0.],5.)];ids=['H1','H2']
    if defect=='arc':rows[0]['parameters']=[0.,math.pi]
    if defect=='line':rows[0]['curve']='Line'
    if defect=='zero_radius':rows[0]['radius_mm']=0.
    if defect=='nonfinite':rows[0]['center_mm'][0]=float('nan')
    if defect=='duplicate_name':rows[1]['name']='Edge0'
    if defect=='duplicate_center':rows[1]['center_mm']=list(rows[0]['center_mm'])
    if defect=='duplicate_id':ids=['H1','H1']
    if defect=='origin_id':ids[0]='O'
    if defect=='markup_id':ids[0]='<b>H1'
    if defect=='empty_id':ids[0]=''
    if defect=='too_long_id':ids[0]='H12345678'
    if defect=='empty':rows=[];ids=[]
    if defect=='too_many':rows=[circle('Edge'+str(i),[i*10.,0.,0.]) for i in range(65)];ids=['H'+str(i) for i in range(65)]
    with pytest.raises(ValueError):tables.measured_rows(rows,ids,[0.,0.,0.])


def test_origin_is_an_actual_vertex_or_full_circle_center():
    assert tables._point(dict(kind='vertex',point_mm=[1.,2.,0.]))==[1.,2.,0.]
    assert tables._point(circle())==[15.,15.,0.]
    with pytest.raises(ValueError):tables._point(dict(kind='edge',curve='Line'))
    with pytest.raises(ValueError):tables._point(dict(kind='vertex',point_mm=[True,0.,0.]))


def test_native_none_cosmetic_vertex_result_and_actual_cosmetic_are_distinguished(monkeypatch):
    vertex=dict(kind='vertex',name='Vertex0',point_mm=[0.,0.,0.])
    monkeypatch.setattr(dims,'reference',lambda *args:vertex)
    view=SimpleNamespace(getCosmeticVertexBySelection=lambda name:None)
    assert tables._geometry(view,'Vertex0')==vertex
    view.getCosmeticVertexBySelection=lambda name:object()
    with pytest.raises(ValueError,match='Cosmetic'):tables._geometry(view,'Vertex0')
    with pytest.raises(RuntimeError,match='distinguish'):tables._geometry(SimpleNamespace(),'Vertex0')


def test_stale_inspection_token_is_refused(monkeypatch):
    monkeypatch.setattr(tables,'_geometry',lambda *args:circle())
    monkeypatch.setattr(dims,'token',lambda *args:'current')
    with pytest.raises(ValueError,match='inspect'):
        tables._reference(None,None,None,{'name':'Edge0','reference_token':'old'})


def test_rounding_affects_display_only_and_din_decimal_marker_is_explicit():
    data=dict(rows=tables.measured_rows([circle(center=[-0.0001,12.3456,0.])],['H1'],[0.,0.,0.]),
        precision=2,decimal_marker=',')
    assert tables.cells(data)['B4']=='0,00'
    assert tables.cells(data)['C4']=='12,35'
    assert data['rows'][0]['x_mm']==-0.0001


def test_precision_cannot_hide_a_diameter_or_collapse_distinct_hole_locations():
    data=dict(rows=tables.measured_rows([circle(radius=.001)],['H1'],[0.,0.,0.]),precision=2,decimal_marker=',')
    with pytest.raises(ValueError,match='diameter'):tables._display_checked(data)
    rows=[circle(center=[1.,1.,0.]),circle('Edge1',[1.001,1.001,0.])]
    data['rows']=tables.measured_rows(rows,['H1','H2'],[0.,0.,0.])
    with pytest.raises(ValueError,match='distinguish'):tables._display_checked(data)
    data['precision']=3
    assert tables._display_checked(data)['B5']=='1,001'


def test_fractional_measurement_restore_tolerance_is_explicit_and_bounded():
    row=circle(center=[40.+12.*math.cos(math.pi/7.),25.+12.*math.sin(math.pi/7.),0.])
    original=tables.measured_rows([row],['H1'],[0.,0.,0.])
    restored=deepcopy(original);restored[0]['x_mm']+=1.e-10
    restored[0]['geometry']['center_mm'][0]+=1.e-10
    assert tables._rows_match(restored,original)
    assert tables.MEASUREMENT_SNAPSHOT_TOLERANCE_MM<=math.nextafter(10**-6/1000,math.inf)
    restored[0]['x_mm']+=1.e-7
    assert not tables._rows_match(restored,original)
    restored=deepcopy(original);restored[0]['identifier']='H2'
    assert not tables._rows_match(restored,original)
    restored=deepcopy(original);restored[0]['geometry']['parameters'][1]-=.1
    assert not tables._rows_match(restored,original)


def bound_table(monkeypatch):
    view=SimpleNamespace(Name='Top',X=100.,Y=150.,Scale=1.)
    origin=dict(name='Vertex0',kind='vertex',point_mm=[0.,0.,0.])
    row=circle();values=tables.measured_rows([row],['H1'],[0.,0.,0.])
    state=dict(x=100.,y=150.,scale=1.,scale_type='Custom',rotation=0.)
    def obj(**kw):
        return SimpleNamespace(X=100.,Y=150.,Scale=1.,ScaleType='Custom',Rotation=0.,**kw)
    glyph=obj(Name='Origin',Symbol=tables._origin_svg())
    label=obj(Name='Label',Text=['H1'],TextSize=3.5,MCPHoleSourceView=view)
    leader=SimpleNamespace(Name='Leader',LeaderParent=view,MCPHoleLabel=label)
    data=dict(policy=tables.POLICY,view='Top',frame={'x':1},rows=values,origin=origin,
        coordinate_axes='view_x_right_y_up',precision=2,decimal_marker=',',origin_description='Corner',
        specification_source='Interface drawing',spreadsheet='Data',native_state=state,
        font='osifont',font_size_mm=3.5,text_size=13.23,svg_sha256=tables._svg_hash('<svg/>'),
        origin_glyph_state=state,labels=[dict(identifier='H1',label='Label',state=state,
            leader='Leader',leader_state={'native':'state'})])
    contents={k:"'"+v for k,v in tables.cells(data).items()}
    sheet=SimpleNamespace(Name='Data',getContents=lambda addr:contents.get(addr,''))
    table=obj(Name='Table',TypeId='TechDraw::DrawViewSpreadsheet',MCPHoleSourceView=view,
        Source=sheet,MCPHoleSpreadsheet=sheet,CellStart='A1',CellEnd='D4',Font='osifont',TextSize=13.23,
        Symbol='<svg/>',MCPHoleOriginGlyph=glyph,MCPHoleLabels=[label],MCPHoleLeaders=[leader])
    table.MCPHoleTableJson=json.dumps(data)
    data.update(table_lettering=dict(font_family='osifont',font_size_mm=3.5,font_em_mm=3.5),
        origin_lettering=dict(font_family='osifont',font_size_mm=3.5,font_em_mm=3.5))
    data.update(appearance=tables._appearance(table),origin_appearance=tables._appearance(glyph))
    data['labels'][0].update(appearance=tables._appearance(label),leader_appearance=tables._appearance(leader))
    table.MCPHoleTableJson=json.dumps(data)
    page=SimpleNamespace(getAllViews=lambda:[table,view,glyph,label])
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'reference',lambda v,name:deepcopy(origin if name=='Vertex0' else row))
    monkeypatch.setattr(tables,'_geometry',lambda v,name:deepcopy(origin if name=='Vertex0' else row))
    monkeypatch.setattr(tables.leaders,'view_frame',lambda v:{'x':1})
    monkeypatch.setattr(tables.leaders,'native_state',lambda v:{'native':'state'})
    monkeypatch.setattr(tables.leaders,'native_route',lambda *args:[[119.,165.,0.],[105.25,150.,0.]])
    from mcpfreecad.freecad import techdraw_specifications
    monkeypatch.setattr(techdraw_specifications,'_current_lettering',lambda data:{'current_font_metrics_verified':True})
    return table,page,contents,row,origin


@pytest.mark.parametrize('defect',['none','cell','extra_cell','geometry','origin','label_text','label_position',
    'label_link','leader_link','leader_count','table_scale','svg','glyph','source_link','range',
    'table_owner','glyph_owner','label_owner','leader_hidden','label_hidden','font_substitution'])
def test_validator_rechecks_geometry_cells_and_native_identification(monkeypatch,defect):
    table,page,contents,row,origin=bound_table(monkeypatch)
    if defect=='cell':contents['B4']="'99.00"
    if defect=='extra_cell':contents['B1']="'unexpected"
    if defect=='geometry':row['radius_mm']=5.
    if defect=='origin':origin['point_mm'][0]=1.
    if defect=='label_text':table.MCPHoleLabels[0].Text=['H9']
    if defect=='label_position':table.MCPHoleLabels[0].X=101.
    if defect=='label_link':table.MCPHoleLabels[0].MCPHoleSourceView=None
    if defect=='leader_link':table.MCPHoleLeaders[0].MCPHoleLabel=None
    if defect=='leader_count':table.MCPHoleLeaders=[]
    if defect=='table_scale':table.Scale=2.
    if defect=='svg':table.Symbol='<svg>changed</svg>'
    if defect=='glyph':table.MCPHoleOriginGlyph.Symbol='<svg/>'
    if defect=='source_link':table.MCPHoleSpreadsheet=None
    if defect=='range':table.CellEnd='D3'
    if defect=='table_owner':table.Owner=object()
    if defect=='glyph_owner':table.MCPHoleOriginGlyph.Owner=object()
    if defect=='label_owner':table.MCPHoleLabels[0].Owner=object()
    if defect=='leader_hidden':table.MCPHoleLeaders[0].Visibility=False
    if defect=='label_hidden':table.MCPHoleLabels[0].Visibility=False
    if defect=='font_substitution':
        from mcpfreecad.freecad import techdraw_specifications
        def changed_metrics(data):raise ValueError('Current font cap height differs')
        monkeypatch.setattr(techdraw_specifications,'_current_lettering',changed_metrics)
    findings=[];result=tables.check(None,page,table,findings.append)
    assert (result is not None)==(defect=='none')
    assert (not findings)==(defect=='none')


@pytest.mark.parametrize('defect',['bool_offset','bool_font','extra_hole_field','missing_origin','wrong_axes'])
def test_mcp_types_refuse_ambiguous_input_before_bridge(defect):
    server=MCPServer('hole-tables');calls=[]
    register_techdraw_hole_table_tools(server,lambda ctx,command,**kw:calls.append((command,kw)) or {'ok':True})
    args=dict(page_name='Sheet',view_name='Top',holes=[dict(reference={'name':'Edge0','reference_token':'token'},
        identifier='H1',label_offset_mm=[15.,15.])],origin_reference={'name':'Vertex0','reference_token':'origin'},
        coordinate_axes='view_x_right_y_up',origin_description='Corner',specification_source='Interface requirement')
    if defect=='bool_offset':args['holes'][0]['label_offset_mm'][0]=True
    if defect=='bool_font':args['font_size_mm']=True
    if defect=='extra_hole_field':args['holes'][0]['guess_thread']=True
    if defect=='missing_origin':args.pop('origin_reference')
    if defect=='wrong_axes':args['coordinate_axes']='guess'
    async def run():
        async with Client(server) as client:
            result=await client.call_tool('create_techdraw_hole_table',args)
            assert result.is_error
    asyncio.run(run());assert not calls
