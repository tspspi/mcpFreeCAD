"""Rendered stroke checks preserve geometry and explicit bounded coverage."""
import math
import xml.etree.ElementTree as ET
import pytest
from mcpfreecad.freecad import techdraw_svg_lines as lines
from mcpfreecad.freecad.techdraw_svg_overlap import analyze_svg


def test_relative_and_repeated_path_commands_are_resolved():
    node=ET.fromstring('<path d="m 1,2 3,0 h 2 v 4 l -1,-1"/>')
    strokes,gap=lines.segments(node,dict(stroke='black',fill='none'))
    assert gap is None and strokes==[((1.,2.),(4.,2.)),((4.,2.),(6.,2.)),((6.,2.),(6.,6.)),((6.,6.),(5.,5.))]


@pytest.mark.parametrize('a,b,expected',[((-1,-1),(2,2),True),((-1,2),(2,2),False),((0,0),(0,0),True),((-1,0),(2,0),True)])
def test_clipping_handles_inclined_horizontal_and_zero_length_segments(a,b,expected):
    assert lines.intersects((0,0,1,1),a,b) is expected


def test_actual_nested_svg_stroke_crosses_a_label_regardless_of_dimension_family():
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(10,20)"><text x="0" y="0" font-size="4">R5</text><g transform="rotate(45)"><path stroke="black" fill="none" d="M-10,0 L10,0"/></g></g></svg>'
    report=analyze_svg(svg)
    assert any(f['check']=='svg_text_line_overlap' for f in report['findings'])
    assert report['line_geometry']['segments_checked']==1


def test_legacy_segment_only_callers_keep_an_explicit_curve_coverage_gap():
    node=ET.fromstring('<path d="M0,0 C1,2 3,4 5,6"/>')
    strokes,gap=lines.segments(node,dict(stroke='black',fill='none'))
    assert not strokes and gap=='curved_or_unsupported_path'


def test_filled_arrowheads_are_excluded_from_extension_line_checks():
    node=ET.fromstring('<path d="M0,0 L1,2 L-1,2 Z"/>')
    assert lines.segments(node,dict(stroke='black',fill='black'))==([],None)


def test_rotation_does_not_expand_a_text_rectangle_into_a_false_stroke_collision():
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><g transform="rotate(45)"><text font-size="10" x="0" y="0">LONG</text><path stroke="black" fill="none" d="M-1,4 L30,4"/></g></svg>'
    report=analyze_svg(svg)
    assert not any(f['check']=='svg_text_line_overlap' for f in report['findings'])


def geometry(markup):
    return lines.extract(ET.fromstring(markup),dict(stroke='black',fill='none'))


def quad(box=(0.,0.,1.,1.)):
    x0,y0,x1,y1=box
    return [(x0,y0),(x1,y0),(x0,y1),(x1,y1)]


def curve(markup):
    straight,curves,gap=geometry(markup)
    assert not straight and gap is None and len(curves)==1
    return curves[0]


@pytest.mark.parametrize('markup,hit',[
    ('<path d="M-1,.5 C0,2 1,-1 2,.5"/>',True),
    ('<path d="M-1,2 Q.5,.2 2,2"/>',False),
    ('<path d="M-1,2 Q.5,0 2,2"/>',True),
    ('<circle cx="0" cy="0" r="1"/>',True),
    ('<circle cx="0" cy="0" r="2"/>',False),
    ('<circle cx=".5" cy=".5" r=".1"/>',True),
    ('<ellipse cx=".5" cy=".5" rx="3" ry=".1"/>',True),
    ('<ellipse cx=".5" cy="2" rx="3" ry=".1"/>',False),
])
def test_curve_intersection_distinguishes_crossings_containment_tangency_and_misses(markup,hit):
    assert lines.curve_intersects_quad(curve(markup),quad())==(hit,None)


def test_bezier_near_miss_is_rejected_by_subdivision_even_when_control_hull_overlaps():
    path=curve('<path d="M-1,2 Q.5,.2 2,2"/>')
    budget={'remaining':100,'used':0}
    assert lines.curve_intersects_quad(path,quad(),budget)==(False,None)
    assert budget['used']>1


def test_curve_and_text_share_an_arbitrary_affine_transform_without_expanding_text_bounds():
    matrix=(2.,1.,-.7,.4,100.,20.)
    def transform(point):
        a,b,c,d,e,f=matrix;x,y=point
        return (a*x+c*y+e,b*x+d*y+f)
    text_quad=[transform(point) for point in quad()]
    miss=curve('<circle cx="0" cy="0" r="2"/>')
    hit=curve('<path d="M-1,.5 C0,2 1,-1 2,.5"/>')
    assert lines.curve_intersects_quad(lines.transform_curve(miss,matrix),text_quad)==(False,None)
    assert lines.curve_intersects_quad(lines.transform_curve(hit,matrix),text_quad)==(True,None)


@pytest.mark.parametrize('large,sweep',[(0,0),(0,1),(1,0),(1,1)])
def test_endpoint_arcs_preserve_endpoints_and_requested_sweep(large,sweep):
    arc=curve(f'<path d="M1,2 A8,5 30 {large},{sweep} 4,3"/>')
    def at(angle):
        u,v=arc['axes'];center=arc['center']
        return tuple(center[i]+u[i]*math.cos(angle)+v[i]*math.sin(angle) for i in (0,1))
    assert at(arc['start_angle'])==pytest.approx((1.,2.))
    assert at(arc['start_angle']+arc['sweep_angle'])==pytest.approx((4.,3.))
    assert (arc['sweep_angle']>0)==bool(sweep)
    assert (abs(arc['sweep_angle'])>math.pi)==bool(large)


def test_arc_sweep_selects_the_correct_half_of_the_circle():
    positive=curve('<path d="M-2,0 A2,2 0 0,1 2,0"/>')
    negative=curve('<path d="M-2,0 A2,2 0 0,0 2,0"/>')
    top=quad((-.2,-2.2,.2,-1.8))
    assert lines.curve_intersects_quad(positive,top)==(True,None)
    assert lines.curve_intersects_quad(negative,top)==(False,None)


def test_svg_arc_radii_correction_compact_flags_and_degenerate_cases():
    corrected=curve('<path d="M-2,0 A1,1 0 0,1 2,0"/>')
    assert math.hypot(*corrected['axes'][0])==pytest.approx(2.)
    compact=curve('<path d="M0,0 A5,5 0 0110,0"/>')
    assert compact['sweep_angle']==pytest.approx(math.pi)
    straight,curves,gap=geometry('<path d="M0,0 A0,5 0 0,1 10,0 A5,5 0 0,1 10,0"/>')
    assert straight==[((0.,0.),(10.,0.))] and not curves and gap is None


def test_smooth_and_relative_bezier_commands_reflect_the_correct_preceding_control():
    straight,curves,gap=geometry('<path d="m1,2 c1,0 2,1 3,1 s2,-1 3,0 q1,2 2,0 t2,0"/>')
    assert not straight and gap is None
    assert curves[0]['points']==((1.,2.),(2.,2.),(3.,3.),(4.,3.))
    assert curves[1]['points']==((4.,3.),(5.,3.),(6.,2.),(7.,3.))
    assert curves[2]['points']==((7.,3.),(8.,5.),(9.,3.))
    assert curves[3]['points']==((9.,3.),(10.,1.),(11.,3.))


def test_smooth_bezier_control_resets_after_a_line_and_each_subpath():
    straight,curves,gap=geometry('<path d="M0,0 Q1,2 2,0 L3,0 T4,0 M5,0 S6,1 7,0"/>')
    assert gap is None
    assert curves[1]['points'][1]==(3.,0.)
    assert curves[2]['points'][1]==(5.,0.)


def test_rounded_rectangle_preserves_straight_sides_and_exact_corner_arcs():
    straight,curves,gap=geometry('<rect x="0" y="0" width="10" height="5" rx="1"/>')
    assert len(straight)==len(curves)==4 and gap is None
    assert lines.curve_intersects_quad(curves[0],quad((9.7,.1,10.1,.5)))==(True,None)
    assert lines.curve_intersects_quad(curves[0],quad((9.95,-.1,10.1,.1)))==(False,None)


@pytest.mark.parametrize('markup',[
    '<line x1="nan"/>', '<circle r="inf"/>', '<ellipse rx="-1" ry="2"/>',
    '<path d="M0,0 C1,2 3,4 5,1e309"/>', '<path d="M0,0 A1,2 0 2,1 3,4"/>',
    '<path d="M0,0 Q1,2 3"/>', '<path d="M0,0 C1,2 3,4 5,6 L"/>',
    '<path d="C1,2 3,4 5,6"/>', '<polyline points="0,0 1,nan"/>',
])
def test_invalid_or_nonfinite_strokes_cannot_receive_complete_coverage(markup):
    straight,curves,gap=geometry(markup)
    assert not straight and not curves and gap=='invalid_line_geometry'


def test_primitive_and_path_token_work_is_bounded(monkeypatch):
    monkeypatch.setattr(lines,'MAX_SEGMENTS',2)
    assert geometry('<path d="M0,0 Q1,2 2,0 Q3,2 4,0 Q5,2 6,0"/>')[2]=='line_segment_limit'
    assert geometry('<path d="M0,0 Z Z Z"/>')[2]=='line_segment_limit'
    monkeypatch.setattr(lines,'MAX_PATH_TOKENS',4)
    assert geometry('<path d="M0,0 Q1,2 2,0"/>')[2]=='line_segment_limit'


def test_subdivision_limit_is_an_explicit_possibility_and_never_a_false_clean_miss(monkeypatch):
    path=curve('<path d="M-1,2 Q.5,.2 2,2"/>')
    monkeypatch.setattr(lines,'MAX_CURVE_DEPTH',0)
    assert lines.curve_intersects_quad(path,quad())==(None,'curve_subdivision_depth_limit')
    findings=[];gaps=set()
    report=lines.check([('Label',(0.,0.,1.,1.))],[],gaps,findings.append,curves=[path])
    assert findings[0]['check']=='svg_text_curve_possible_overlap'
    assert not findings[0]['intersection_established']
    assert not report['coverage_complete'] and report['possible_curve_overlaps']==1


def test_shared_curve_work_budget_refuses_additional_pairs_explicitly(monkeypatch):
    paths=[curve('<circle r="2"/>'),curve('<circle r="3"/>')]
    monkeypatch.setattr(lines,'MAX_CURVE_NODES',1)
    findings=[]
    report=lines.check([('Label',(0.,0.,1.,1.))],[],set(),findings.append,curves=paths)
    assert report['curve_work_nodes']==1 and 'curve_work_limit' in report['coverage_gaps']
    assert findings[0]['check']=='svg_text_curve_possible_overlap'


def test_degenerate_text_transform_remains_an_explicit_unresolved_case():
    path=curve('<circle r="2"/>')
    assert lines.curve_intersects_quad(path,[(0.,0.)]*4)==(None,'curve_or_text_transform_unresolved')


def test_large_coordinate_cancellation_is_reported_instead_of_claiming_a_clean_curve_miss():
    path=curve('<circle cx="1000000000000" cy=".5" r="1000000000000"/>')
    assert lines.curve_intersects_quad(path,quad())==(None,'curve_numeric_range_unresolved')
    far=curve('<circle cx="1000000000000" cy="1000000000000" r="1"/>')
    assert lines.curve_intersects_quad(far,quad())==(False,None)


def test_exhaustion_exactly_at_one_text_box_still_marks_unchecked_boxes(monkeypatch):
    monkeypatch.setattr(lines,'MAX_TESTS',1)
    report=lines.check([('A',(0.,0.,1.,1.)),('B',(2.,2.,3.,3.))],
        [((10.,10.),(11.,11.))],set(),lambda finding:None)
    assert report['text_line_tests']==1
    assert 'text_line_test_limit' in report['coverage_gaps'] and not report['coverage_complete']


def test_closed_curved_silhouette_is_checked_even_when_its_interior_is_filled():
    node=ET.fromstring('<path d="M0,0 C0,2 2,2 2,0 Z"/>')
    straight,curves,gap=lines.extract(node,dict(stroke='black',fill='grey'))
    assert len(straight)==len(curves)==1 and gap is None


def test_full_extraction_does_not_misclassify_a_filled_stroked_contour_as_an_arrowhead():
    node=ET.fromstring('<path d="M0,0 L20,0 L20,10 L0,10 Z"/>')
    straight,curves,gap=lines.extract(node,dict(stroke='black',fill='grey'))
    assert len(straight)==4 and not curves and gap is None
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><text x="5" y="0" font-size="2">label</text><path stroke="black" fill="grey" d="M0,0 L20,0 L20,10 L0,10 Z"/></svg>'
    assert any(f['check']=='svg_text_line_overlap' for f in analyze_svg(svg)['findings'])


def test_svg_integration_checks_curves_in_the_composed_text_frame():
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(100,30) rotate(35) skewX(20) scale(2,.7)"><text x="0" y="0" font-size="1">AB</text><circle cx=".5" cy="-.2" r=".1" stroke="black" fill="none"/></g></svg>'
    report=analyze_svg(svg)
    assert any(f['check']=='svg_text_curve_overlap' for f in report['findings'])
    assert report['line_geometry']['curves_checked']==1
    assert report['line_geometry']['text_curve_tests']==1
    assert report['line_geometry']['coverage_complete']


def test_svg_circle_enclosing_a_label_without_crossing_its_box_is_a_clean_miss():
    svg=b'<svg xmlns="http://www.w3.org/2000/svg"><g transform="rotate(40) skewY(10)"><text font-size="1">AB</text><circle cx="0" cy="0" r="3" stroke="black"/></g></svg>'
    report=analyze_svg(svg)
    assert report['line_geometry']['curves_checked']==1
    assert report['line_geometry']['coverage_complete']
    assert not any('curve' in f['check'] for f in report['findings'])
