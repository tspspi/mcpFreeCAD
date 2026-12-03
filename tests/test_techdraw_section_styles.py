"""Native section state, bounded controls and explicit render coverage."""
import asyncio
import json
from types import SimpleNamespace

from mcp import Client
from mcp.server.mcpserver import MCPServer
import pytest

from mcpfreecad.freecad import techdraw_section_styles as styles,techdraw_conformance
from mcpfreecad.app.techdraw_tools import register_techdraw_tools


@pytest.fixture
def native(tmp_path):
    root=tmp_path/'Mod'/'TechDraw';(root/'Patterns').mkdir(parents=True);(root/'PAT').mkdir()
    svg=root/'Patterns'/'simple.svg';svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>')
    pat=root/'PAT'/'FCPAT.pat';pat.write_text('*Diagonal4, diagonal lines\n45,0,0,0,4\n')
    provider=SimpleNamespace(CutSurfaceColor=(.8,.8,.8,1.),CutSurfaceTransparency=0,
        HatchColor=(0.,1.,0.,0.),GeomHatchColor=(0.,1.,0.,0.),WeightPattern=.1,HatchCutSurface=False)
    view=SimpleNamespace(TypeId='TechDraw::DrawViewSection',CutSurfaceDisplay='SvgHatch',
        HatchScale=1.,HatchRotation=0.,HatchOffset=(0.,0.,0.),NameGeomPattern='Diagonal4',
        FileHatchPattern=str(svg),FileGeomPattern=str(pat),SvgIncluded=str(svg),PatIncluded=str(pat),ViewObject=provider)
    return SimpleNamespace(getResourceDir=lambda:str(tmp_path)),view


def test_active_mode_resource_is_independent_of_obsolete_boolean(native):
    app,view=native
    state=styles.read(view)
    assert state['native_hatch_configured'] and state['native_legacy_hatch_flag'] is False
    assert state['legacy_hatch_flag_obsolete'] and not state['rendered_hatch_verified']
    assert str(app.getResourceDir()) not in json.dumps(state)
    coverage,findings=styles.review(dict(name='Cut',section_hatching=state))
    assert coverage['native_state_checked'] and not coverage['rendered_hatch_verified']
    assert any(row['check']=='section_hatch_visibility_review' for row in findings)


def test_apply_requested_pattern_color_and_scale_read_back(native):
    app,view=native
    requested=styles.options(dict(cut_surface_display='pat_hatch',hatch_pattern='Diagonal4',
        hatch_scale=2.,hatch_rotation_deg=30.,hatch_line_width_mm=.18))
    styles.apply(view,requested,app)
    state=styles.read(view)
    assert state['cut_surface_display']=='pat_hatch' and state['hatch_pattern']=='Diagonal4'
    assert state['hatch_scale']==2. and state['hatch_rotation_deg']==30.
    assert state['hatch_line_width_mm']==.18 and state['hatch_color']==[0.,0.,0.,1.]
    coverage,findings=styles.review(dict(name='Cut',section_hatching=state))
    assert coverage['native_hatch_configured']
    assert {row['check'] for row in findings}=={'section_hatch_render_review'}


def test_color_and_hidden_cut_conventions_require_review_without_certification(native):
    app,view=native
    for mode in ('hide','color'):
        styles.apply(view,dict(cut_surface_display=mode),app)
        state=styles.read(view)
        _,findings=styles.review(dict(name='Cut',section_hatching=state))
        assert findings[0]['check']=='section_cut_convention_review'
        assert findings[0]['severity']=='warning'


def test_missing_embedded_pattern_is_unresolved_despite_readable_source(native):
    _,view=native;view.SvgIncluded=''
    state=styles.read(view)
    assert not state['native_hatch_configured']
    _,findings=styles.review(dict(name='Cut',section_hatching=state))
    assert findings[0]['check']=='section_hatch_resource_unresolved'


@pytest.mark.parametrize('field,value',[('HatchColor',(float('nan'),0.,0.,1.)),
    ('CutSurfaceColor',(float('nan'),0.,0.,1.)),('WeightPattern',float('inf'))])
def test_nonfinite_native_appearance_returns_safe_unknown(native,field,value):
    _,view=native
    if field=='WeightPattern':view.CutSurfaceDisplay='PatHatch'
    setattr(view.ViewObject,field,value)
    state=styles.read(view)
    assert not state['available']
    json.dumps(state,allow_nan=False)


@pytest.mark.parametrize('params',[dict(hatch_scale=True),dict(hatch_scale=.01),
    dict(hatch_rotation_deg=361.),dict(hatch_rotation_deg=float('inf')),dict(hatch_line_width_mm=0.),dict(hatch_color=[True,0.,0.]),
    dict(cut_surface_display=[]),dict(hatch_pattern='../simple')])
def test_invalid_controls_refused(params):
    with pytest.raises(ValueError):styles.options(params)


def test_unsupported_target_and_svg_width_refused(native):
    app,view=native
    with pytest.raises(ValueError):styles.apply(view,dict(hatch_line_width_mm=.18),app)
    view.TypeId='TechDraw::DrawViewPart'
    with pytest.raises(ValueError):styles.apply(view,dict(cut_surface_display='color'),app)


def test_native_clamping_cannot_silently_change_requested_style(native):
    app,view=native
    class Clamp(SimpleNamespace):
        def __setattr__(self,key,value):
            super().__setattr__(key,.25 if key=='WeightPattern' else value)
    view.ViewObject=Clamp(**vars(view.ViewObject))
    with pytest.raises(ValueError,match='clamped or substituted'):
        styles.apply(view,dict(cut_surface_display='pat_hatch',hatch_line_width_mm=.18),app)


def test_missing_resource_catalog_is_bounded_and_path_free(tmp_path):
    data=styles.catalog(SimpleNamespace(getResourceDir=lambda:str(tmp_path/'missing')))
    assert data['svg_patterns']==[] and data['pat_patterns']==[]
    assert str(tmp_path) not in json.dumps(data)


def test_page_checker_exposes_section_render_coverage(native):
    _,view=native
    page=dict(scale=1.,views=[dict(name='Cut',type='TechDraw::DrawViewSection',
        x_mm=100.,y_mm=100.,scale=1.,section_symbol='A',section_hatching=styles.read(view))],template={})
    report=techdraw_conformance.check_page(page,[])
    assert report['section_hatching_coverage']['Cut']['native_state_checked']
    assert not report['section_hatching_coverage']['Cut']['rendered_hatch_verified']
    assert not report['conformance_certified']


@pytest.mark.parametrize('command',['create_techdraw_section_view','update_techdraw_view'])
def test_serialized_hatch_controls_forwarded(command):
    calls=[];server=MCPServer('section style')
    register_techdraw_tools(server,lambda ctx,command_name,**params:calls.append((command_name,params)) or dict(ok=True))
    params=dict(page_name='Sheet',cut_surface_display='pat_hatch',hatch_pattern='Diagonal4',
        hatch_scale=1.,hatch_rotation_deg=0.,hatch_line_width_mm=.18,hatch_color=[0.,0.,0.])
    params.update(dict(base_view_name='Top',section_normal=[0.,1.,0.],section_origin=[0.,0.,0.])
        if command=='create_techdraw_section_view' else dict(view_name='Cut'))
    async def run():
        async with Client(server) as client:await client.call_tool(command,params)
    asyncio.run(run())
    assert calls[0][0]==command
    assert all(calls[0][1][key]==value for key,value in params.items())


@pytest.mark.parametrize('field,value',[('hatch_scale',True),('hatch_rotation_deg',361.),
    ('hatch_line_width_mm',0.),('hatch_color',[True,0.,0.])])
def test_serialized_hatch_scalars_reject_boolean_and_invalid_input(field,value):
    calls=[];server=MCPServer('section strict input')
    register_techdraw_tools(server,lambda *args,**kwargs:calls.append((args,kwargs)))
    async def run():
        async with Client(server) as client:
            refusal = await client.call_tool('update_techdraw_view',dict(page_name='Sheet',view_name='Cut',**{field:value}))
            assert refusal.is_error
    asyncio.run(run());assert not calls
