"""Measured diameter witnesses and continuation association bounds."""
import math
import pytest
from mcpfreecad.freecad import techdraw_dimension_attachments as attach


def witnesses(scale=2.):
    row=dict(name='Edge1',curve='Circle',center_mm=[3.,4.,0.],radius_mm=10.,parameters=[0.,2*math.pi])
    arrows=[[9.,12.,0.],[-3.,-4.,0.]]
    arc=[[6.,-8.,0.],[26.,-8.,0.],[-14.,-8.,0.],*[([0.,0.,0.])]*3]
    return row,arrows,arc


def test_scaled_native_arc_and_unscaled_y_up_arrows():
    row,arrows,arc=witnesses()
    line=attach.diameter_line(row,arrows,arc,2.,[95.,85.])
    assert line['arrow_points_sheet_mm']==[[113.,109.],[89.,77.]]
    assert line['center_sheet_mm']==[101.,93.]
    point=[119.,117.]
    bound=attach.attachment(line,point)
    assert bound['arrow_index']==0 and bound['extension_mm']==pytest.approx(10.)


@pytest.mark.parametrize('point',[[101.,93.],[113.,109.],[119.,118.],[1200.,1558.],[True,10.],[float('nan'),0.]])
def test_reject_surface_only_off_line_unbounded_or_invalid_points(point):
    line=attach.diameter_line(*witnesses(),2.,[95.,85.])
    with pytest.raises(ValueError):attach.attachment(line,point)


def test_native_measurement_caches_cannot_substitute_zero_or_different_geometry():
    row,arrows,arc=witnesses()
    with pytest.raises(ValueError):attach.diameter_line(row,[[0.,0.,0.],[0.,0.,0.]],arc,2.,[95.,85.])
    arc[0][1]=8.
    with pytest.raises(ValueError):attach.diameter_line(row,arrows,arc,2.,[95.,85.])


def test_nonfinite_or_incomplete_witnesses_refused():
    row,arrows,arc=witnesses()
    with pytest.raises(ValueError):attach.diameter_line(row,arrows,arc[:2],2.,[95.,85.])
    arrows[0][0]=float('inf')
    with pytest.raises(ValueError):attach.diameter_line(row,arrows,arc,2.,[95.,85.])


@pytest.mark.parametrize('text',['⌀20.0','20','Ø%.1f','⌀%.1f x2','⌀%.1f %.1f','⌀%s','⌀%100000f','⌀%.12f'])
def test_fixed_or_ambiguous_size_label_refused(text):
    with pytest.raises(ValueError):attach.validate_format(text)


@pytest.mark.parametrize('text',['⌀%.0f','⌀%.1f','⌀%f'])
def test_exact_measured_diameter_label_accepted(text):
    attach.validate_format(text)


def test_frame_connector_approaches_side_from_outside_without_border_overlap():
    target=dict(connection_points_mm=[[100.,80.],[120.,80.]])
    attach._frame_approach(target,[[95.,80.,0.],[100.,80.,0.]])
    attach._frame_approach(target,[[125.,80.,0.],[120.,80.,0.]])
    for route in ([[100.,60.,0.],[100.,80.,0.]],[[110.,80.,0.],[100.,80.,0.]],[[99.,80.,0.],[100.,80.,0.]]):
        with pytest.raises(ValueError):attach._frame_approach(target,route)


def test_native_owner_presence_and_reparenting_cannot_preserve_snapshot():
    from types import SimpleNamespace
    doc=object();item=SimpleNamespace(Document=doc)
    assert attach.owner_state(item)=={'exposed':False}
    item.Owner=None
    assert attach.owner_state(item)=={'exposed':True,'target':None}
    item.Owner=SimpleNamespace(Name='GroupA',Document=doc)
    first=attach.owner_state(item)
    item.Owner=SimpleNamespace(Name='GroupB',Document=doc)
    assert attach.owner_state(item)!=first
    item.Owner=SimpleNamespace(Name='External',Document=object())
    with pytest.raises(ValueError):attach.owner_state(item)


def test_hidden_white_or_suppressed_size_cannot_establish_printed_association():
    from types import SimpleNamespace
    view=SimpleNamespace(Visibility=True,Color=(.13,.14,.16,0.),RenderingExtent='Normal')
    dim=SimpleNamespace(ViewObject=view,Visibility=True)
    initial=attach.dimension_display(dim)
    view.Color=(.2,.2,.2,0.)
    assert attach.dimension_display(dim)!=initial
    view.Visibility=False
    with pytest.raises(ValueError):attach.dimension_display(dim)
    view.Visibility=True;view.Color=(1.,1.,1.,0.)
    with pytest.raises(ValueError):attach.dimension_display(dim)
    view.Color=(0.,0.,0.,0.);view.RenderingExtent='None'
    with pytest.raises(ValueError):attach.dimension_display(dim)


@pytest.mark.parametrize('compatible', [False, None])
def test_attachment_refuses_incompatible_or_unknown_printed_diameter_units(monkeypatch, compatible):
    from mcpfreecad.freecad import techdraw_dimensions as dims
    monkeypatch.setattr(dims,'dimension_details',lambda dimension:dict(
        native_unit_context=dict(mm_compatible=compatible)))
    with pytest.raises(ValueError,match='presentation'):
        attach.inspect(None,None,object())


@pytest.mark.parametrize('formatted',[dict(available=False),dict(available=True,text=''),dict(available=True,text=' ')])
def test_attachment_requires_actual_native_formatted_value_readback(monkeypatch,formatted):
    from mcpfreecad.freecad import techdraw_dimensions as dims
    monkeypatch.setattr(dims,'dimension_details',lambda dimension:dict(
        native_unit_context=dict(mm_compatible=True,length_presentation_verified=True),native_formatted_value=formatted))
    with pytest.raises(ValueError,match='formatted-value'):
        attach.inspect(None,None,object())


def test_fresh_attachment_tokens_are_document_and_page_scoped_but_persistent_witnesses_are_not(monkeypatch):
    from types import SimpleNamespace
    from mcpfreecad.freecad import techdraw_dimensions as dims
    row,arrows,arc=witnesses();row['kind']='edge'
    def no_cosmetic(name):raise ValueError('Source edge')
    view=SimpleNamespace(Name='Top',TypeId='TechDraw::DrawViewPart',Rotation=0.,Scale=2.,X=95.,Y=85.,
        Source=[SimpleNamespace(Name='Part')],Direction=[0.,0.,1.],XDirection=[1.,0.,0.],
        ViewObject=SimpleNamespace(Visibility=True),getCosmeticEdgeBySelection=no_cosmetic)
    dimension=SimpleNamespace(Name='Diameter',Rotation=0.,X=30.,Y=25.,References2D=[(view,['Edge1'])],
        getArrowPositions=lambda:arrows,getArcPoints=lambda:arc,ViewObject=SimpleNamespace(
            Visibility=True,Color=(0.,0.,0.),RenderingExtent='Normal',LineWidth=.35,
            Arrowsize=3.,Font='Test font',FlipArrowheads=False))
    details=dict(name='Diameter',type='Diameter',format_spec='⌀%.1f',measure_type='Projected',
        dimension_role='controlling',arbitrary=False,theoretical_exact=False,arbitrary_tolerances=False,
        style='ISO Oriented',value=20.,value_unit='mm',references=[dict(view='Top',names=['Edge1'])],
        font_size_mm=3.5,inverted=False,upper_tolerance=0.,lower_tolerance=0.,
        native_unit_context=dict(mm_compatible=True,length_presentation_verified=True),
        native_formatted_value=dict(available=True,text='20.0'))
    monkeypatch.setattr(dims,'dimension_details',lambda obj:details)
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'reference',lambda *args:row)
    first=attach.inspect(SimpleNamespace(Name='DrawingA'),SimpleNamespace(Name='Sheet'),dimension)[1]
    other_doc=attach.inspect(SimpleNamespace(Name='DrawingB'),SimpleNamespace(Name='Sheet'),dimension)[1]
    other_page=attach.inspect(SimpleNamespace(Name='DrawingA'),SimpleNamespace(Name='OtherSheet'),dimension)[1]
    assert first['snapshot']==other_doc['snapshot']==other_page['snapshot']
    assert len({item['reference_token'] for item in (first,other_doc,other_page)})==3
