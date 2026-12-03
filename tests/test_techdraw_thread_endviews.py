"""Explicit thread-end intent and paper-legibility rules."""
import pytest
from mcpfreecad.freecad import techdraw_thread_endviews as ends


def spec(kind='internal'):
    return dict(thread_kind=kind,circle_role='tap_drill' if kind=='internal' else 'nominal_envelope',
        diameter_mm=6.8 if kind=='internal' else 12.,nominal_diameter_mm=8. if kind=='internal' else 12.)


def test_approved_internal_and_external_ends():
    assert ends.layout(spec(),6.8,8.,2.,.5,.25)['paper_radial_gap_mm']==pytest.approx(1.2)
    assert ends.layout(spec('external'),12.,10.,1.,.5,.25)['paper_radial_gap_mm']==1.


@pytest.mark.parametrize('crest,root,scale,thick,thin',[
    (6.8,8.,1.,.5,.25),(6.9,8.,2.,.5,.25),(6.8,7.9,2.,.5,.25),
    (6.8,6.,2.,.5,.25),(True,8.,2.,.5,.25),(6.8,8.,2.,.5,.5),
    (6.8,8.,float('nan'),.5,.25),(6.8,8.,2.,.5,.1)])
def test_reject_ambiguous_or_illegible_endviews(crest,root,scale,thick,thin):
    with pytest.raises(ValueError):ends.layout(spec(),crest,root,scale,thick,thin)


def test_external_root_must_be_inside_crest():
    with pytest.raises(ValueError):ends.layout(spec('external'),12.,13.,2.,.5,.25)


def test_arc_identity_survives_new_tag_and_rejects_missing_or_reformatted(monkeypatch):
    from types import SimpleNamespace
    import math
    row=dict(name='Edge2',curve='Circle',center_mm=[0.,0.,0.],radius_mm=4.,
        parameters=[math.pi/2,2*math.pi],vertices_mm=[[0.,4.,0.],[4.,0.,0.]])
    style=dict(style=1,weight=.25,color=(0.,0.,0.,0.),visible=True)
    view=SimpleNamespace(getCosmeticEdgeBySelection=lambda name:SimpleNamespace(Tag='restored-new-tag',Format=style))
    population=dict(members=[dict(name='Edge0',center_mm=[0.,0.,0.])])
    record=dict(root_diameter_mm=8.,thin_width_mm=.25)
    monkeypatch.setattr(ends,'_edges',lambda view:[row])
    monkeypatch.setattr(ends,'_line_numbers',lambda view:{'restored-new-tag':1})
    assert ends._arcs(view,population,record)==['Edge2']
    style['visible']=False
    with pytest.raises(ValueError):ends._arcs(view,population,record)
    style['visible']=True;style['color']=(1.,1.,1.,0.)
    with pytest.raises(ValueError):ends._arcs(view,population,record)
    style['color']=(0.,0.,0.,0.);row['parameters']=[0.,2*math.pi]
    with pytest.raises(ValueError):ends._arcs(view,population,record)
    monkeypatch.setattr(ends,'_edges',lambda view:[])
    with pytest.raises(ValueError):ends._arcs(view,population,record)


def test_concentric_chamfer_or_extra_arc_refused(monkeypatch):
    population=dict(members=[dict(name='Edge0',center_mm=[0.,0.,0.])])
    rows=[dict(name='Edge0',curve='Circle',center_mm=[0.,0.,0.]),
          dict(name='Edge1',curve='Circle',center_mm=[0.,0.,0.])]
    monkeypatch.setattr(ends,'_edges',lambda view:rows)
    with pytest.raises(ValueError):ends._contours(None,population)
    ends._contours(None,population,['Edge1'])


@pytest.mark.parametrize('original',[None,2,4])
@pytest.mark.parametrize('fail',[False,True])
def test_native_style_override_restores_exact_preference_even_on_error(original,fail):
    from types import SimpleNamespace
    values={} if original is None else {'CenterLineStyle':original}
    prefs=SimpleNamespace(GetContents=lambda:[('Integer',name,value) for name,value in values.items()],
        SetInt=lambda name,value:values.__setitem__(name,value),RemInt=lambda name:values.pop(name,None))
    app=SimpleNamespace(ParamGet=lambda path:prefs)
    try:
        with ends._continuous_style(app):
            assert values['CenterLineStyle']==1
            if fail:raise RuntimeError('Native arc failed')
    except RuntimeError:
        assert fail
    assert values==({} if original is None else {'CenterLineStyle':original})


def test_persistent_iso_line_number_overrides_legacy_style(monkeypatch):
    from types import SimpleNamespace
    view=SimpleNamespace(CosmeticEdges=[SimpleNamespace(Tag='native')],Content='''
    <Properties><Property name="CosmeticEdges"><CosmeticEdgeList>
    <CosmeticEdge><Style value="1"/><LineNumber value="2"/></CosmeticEdge>
    </CosmeticEdgeList></Property></Properties>''')
    assert ends._line_numbers(view)=={'native':2}
    view.Content=view.Content.replace('<LineNumber value="2"/>','')
    with pytest.raises(ValueError):ends._line_numbers(view)


def test_rotated_and_hidden_thread_ends_rejected():
    from types import SimpleNamespace
    view=SimpleNamespace(TypeId='TechDraw::DrawViewPart',GeomFormats=[],Rotation=90.)
    with pytest.raises(ValueError,match='unrotated'):ends._visible(view)
    view.Rotation=0.;view.HardHidden=True
    with pytest.raises(ValueError,match='hidden'):ends._visible(view)


@pytest.mark.parametrize('kind,value',[('Integer',-2147483648),('String','2'),('Boolean',True),('Integer',7)])
def test_unsupported_existing_preference_untouched(kind,value):
    from types import SimpleNamespace
    prefs=SimpleNamespace(GetContents=lambda:[(kind,'CenterLineStyle',value)],
        SetInt=lambda *args:pytest.fail('Invalid existing preference must never be mutated'),
        RemInt=lambda *args:pytest.fail('Invalid existing preference must never be removed'))
    with pytest.raises(ValueError,match='unsupported'):
        with ends._continuous_style(SimpleNamespace(ParamGet=lambda path:prefs)):
            pytest.fail('Invalid preference must refuse before yielding')
