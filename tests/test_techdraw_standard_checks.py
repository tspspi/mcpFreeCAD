"""Specification mistakes observed in agent drawings need explicit review findings."""
from copy import deepcopy

import pytest

from mcpfreecad.freecad.techdraw_standard_checks import check_standard_rules


def drawing(*views, family='din-iso'):
    return dict(views=list(views), drawing_profile=dict(standard_family=family))


def dimension(name='Width', kind='DistanceX', references=None, **extra):
    return dict(name=name, type=kind, measure_type='Projected', value=20., value_unit='mm',
        format_spec='%.2f', dimension_role='controlling', theoretical_exact=False,
        upper_tolerance=.1, lower_tolerance=-.1, references=references or [dict(view='Top', names=['Edge0'])], **extra)


def review(dimensions, page=None, **kwargs):
    findings = []
    coverage = check_standard_rules(page or drawing(dict(name='Top')), dimensions, findings.append, **kwargs)
    return findings, coverage


def hits(dimensions, check, **kwargs):
    return [finding for finding in review(dimensions, **kwargs)[0] if finding['check'] == check]


def test_repeated_controlling_dimension_is_detected_even_when_references_reverse():
    first = dimension(references=[dict(view='Top', names=['Vertex0']), dict(view='Top', names=['Vertex1'])])
    repeat = deepcopy(first)
    repeat.update(name='WidthAgain', references=[dict(view='Top', names=['Vertex1', 'Vertex0'])])
    findings = hits([first, repeat], 'duplicate_controlling_dimension')
    assert findings[0]['dimensions'] == ['Width', 'WidthAgain']


def test_equal_values_on_different_features_or_views_do_not_prove_a_duplicate():
    first = dimension()
    other_edge = dimension('Other', references=[dict(view='Top', names=['Edge1'])])
    other_view = dimension('SideWidth', references=[dict(view='Side', names=['Edge0'])])
    assert not hits([first, other_edge, other_view], 'duplicate_controlling_dimension')


def test_radius_and_diameter_are_duplicate_size_specifications_of_the_same_circle():
    radius = dimension('R', 'Radius')
    diameter = dimension('D', 'Diameter')
    radius.update(format_spec='R%.2f', value=10.)
    diameter.update(format_spec='⌀%.2f', value=20.)
    assert hits([radius, diameter], 'duplicate_controlling_dimension')


def test_aligned_distance_and_horizontal_dimension_share_a_governing_size():
    linear = dimension(kind='Distance')
    horizontal = dimension('WidthAgain')
    edges = dict(Top=[dict(name='Edge0', curve='Line', vertices_mm=[[0., 0.], [20., 0.]])])
    assert hits([linear, horizontal], 'duplicate_controlling_dimension', view_geometry=edges)
    edges['Top'][0]['vertices_mm'] = [[0., 0.], [20., 10.]]
    assert not hits([linear, horizontal], 'duplicate_controlling_dimension', view_geometry=edges)


def test_angle_middle_vertex_is_preserved_when_identifying_repetitions():
    angle = dimension('Angle', 'Angle3Pt', references=[dict(view='Top', names=['Vertex0', 'Vertex1', 'Vertex2'])])
    different_corner = deepcopy(angle)
    different_corner.update(name='OtherCorner', references=[dict(view='Top', names=['Vertex1', 'Vertex0', 'Vertex2'])])
    same_corner = deepcopy(angle)
    same_corner.update(name='Reversed', references=[dict(view='Top', names=['Vertex2', 'Vertex1', 'Vertex0'])])
    assert not hits([angle, different_corner], 'duplicate_controlling_dimension')
    assert hits([angle, same_corner], 'duplicate_controlling_dimension')


def test_auxiliary_repetition_preserves_measurement_without_a_second_controlling_size():
    governing = dimension()
    information = deepcopy(governing)
    information.update(name='Information', dimension_role='auxiliary', format_spec='(%.2f)',
        lower_tolerance=0., upper_tolerance=0.)
    findings, coverage = review([governing, information])
    assert not findings
    assert coverage['dimensions_checked'] == ['Width', 'Information']
    assert coverage['reference_identity_checked'] == ['Width']


@pytest.mark.parametrize('role,spec,exact,expected', [
    ('auxiliary', '%.2f', False, 'auxiliary_dimension_parentheses_missing'),
    ('theoretically_exact', '%.2f', False, 'dimension_role_frame_mismatch'),
    ('controlling', '%.2f', True, 'dimension_role_frame_mismatch'),
    ('decoration', '%.2f', False, 'unknown_dimension_role'),
])
def test_imported_role_and_presentation_inconsistencies_are_reported(role, spec, exact, expected):
    dim = dimension()
    dim.update(dimension_role=role, format_spec=spec, theoretical_exact=exact,
        lower_tolerance=0., upper_tolerance=0.)
    assert hits([dim], expected)


@pytest.mark.parametrize('role', ['auxiliary', 'theoretically_exact'])
def test_individual_limits_cannot_be_hidden_by_an_information_only_or_basic_role(role):
    dim = dimension()
    dim.update(dimension_role=role, theoretical_exact=role == 'theoretically_exact')
    expected_severity = 'error' if role == 'theoretically_exact' else 'warning'
    assert hits([dim], 'dimension_role_with_individual_limits')[0]['severity'] == expected_severity


def test_native_exact_flag_and_legacy_parentheses_are_recognized_without_custom_metadata():
    dim = dimension()
    dim.pop('dimension_role')
    dim.update(theoretical_exact=True, lower_tolerance=0., upper_tolerance=0.)
    assert not review([dim])[0]
    dim.update(theoretical_exact=False, format_spec='(%.2f)')
    assert not review([dim])[0]


def test_iso_auxiliary_radius_may_leave_its_property_indicator_outside_parentheses():
    dim = dimension(kind='Radius')
    dim.update(dimension_role='auxiliary', format_spec='R(%.2f)', lower_tolerance=0., upper_tolerance=0.)
    assert not review([dim])[0]
    dim.pop('dimension_role')
    assert not review([dim])[0]


def test_controlling_metadata_does_not_hide_information_only_parentheses():
    dim = dimension()
    dim.update(format_spec='(%.2f)')
    assert hits([dim], 'dimension_role_parentheses_mismatch')


@pytest.mark.parametrize('lower,upper,expected', [
    (float('nan'), .1, 'invalid_dimension_limits'),
    (-.1, float('inf'), 'invalid_dimension_limits'),
    (.2, .1, 'reversed_dimension_limits'),
])
def test_numeric_deviation_failures_are_reported_even_for_imported_dimensions(lower, upper, expected):
    dim = dimension()
    dim.update(lower_tolerance=lower, upper_tolerance=upper)
    assert hits([dim], expected)[0]['severity'] == 'error'


def test_angular_type_with_linear_unit_is_an_explicit_failure():
    dim = dimension(kind='Angle')
    assert hits([dim], 'dimension_value_unit_mismatch')[0]['expected_unit'] == 'deg'


def native_units(*, mm=True, degrees=True, verified=True):
    return dict(mm_compatible=mm, degree_compatible=degrees,
        length_presentation_verified=verified, angle_presentation_verified=verified)


def test_raw_mm_does_not_certify_printed_mm_or_declare_imported_presentation_intent():
    dim = dimension(native_unit_context=native_units(mm=False))
    findings, coverage = review([dim])
    assert not [row for row in findings if row['severity'] == 'error']
    assert coverage['native_unit_review'][0]['status'] == 'review_required'
    assert not coverage['native_unit_review_complete']
    assert not coverage['scoped_checks_complete']
    assert hits([dim], 'native_dimension_presentation_requires_review')


@pytest.mark.parametrize('intent', ['sheet', 'dimension'])
def test_verified_native_inches_conflict_with_explicit_mm_intent(intent):
    dim = dimension(native_unit_context=native_units(mm=False))
    page = drawing(dict(name='Top'))
    if intent == 'sheet':
        page['drawing_profile']['linear_unit'] = 'mm'
    else:
        dim['requested_presentation_unit'] = 'mm'
    findings, coverage = review([dim], page)
    assert next(row for row in findings if row['check'] == 'native_dimension_presentation_unit_mismatch')['severity'] == 'error'
    assert coverage['native_unit_review'][0]['status'] == 'conflict'
    assert not coverage['scoped_checks_complete']


def test_unknown_native_units_remain_unverified_even_with_positive_compatibility_flag():
    dim = dimension(native_unit_context=native_units(verified=False), requested_presentation_unit='mm')
    assert hits([dim], 'native_dimension_presentation_unverified')
    assert not review([dim])[1]['native_unit_review_complete']


def test_legacy_payload_without_native_unit_fields_has_explicit_incomplete_coverage():
    findings, coverage = review([dimension()])
    assert not findings
    assert coverage['native_unit_review'] == [dict(dimension='Width', status='unverified', reason='native_unit_context_unavailable')]
    assert not coverage['native_unit_review_complete']


def test_value_specific_units_can_verify_while_global_page_context_is_unknown():
    page = drawing(dict(name='Top'))
    page['native_dimension_unit_context'] = native_units(mm=None, verified=False)
    dim = dimension(native_unit_context=native_units())
    findings, coverage = review([dim], page)
    assert not findings
    assert coverage['native_unit_review_complete']
    assert coverage['scoped_checks_complete']


def test_imported_sexagesimal_angle_is_reviewable_without_universal_standards_error():
    dim = dimension(kind='Angle', native_unit_context=native_units(degrees=False))
    dim['value_unit'] = 'deg'
    assert not [row for row in review([dim])[0] if row['severity'] == 'error']
    dim['requested_presentation_unit'] = 'deg'
    assert hits([dim], 'native_dimension_presentation_unit_mismatch')


def test_invalid_presentation_intent_is_a_failure_independent_of_native_unit_readback():
    assert hits([dimension(requested_presentation_unit='deg')], 'dimension_presentation_intent_mismatch')


@pytest.mark.parametrize('kind,spec,expected', [
    ('Diameter', '⌀%.2f', False), ('Diameter', '(⌀%.2f)', False),
    ('Diameter', '⌀(%.2f)', False), ('Radius', 'R(%.2f)', False),
    ('Diameter', '4× ⌀%.2f', False), ('Radius', 'R%.2f', False),
    ('Radius', 'R %.2f', True), ('Diameter', '%.2f⌀', True),
    ('Diameter', '⌀ %.2f', True),
])
def test_iso_property_indicator_stays_attached_to_the_measured_value(kind, spec, expected):
    dim = dimension(kind=kind)
    dim['format_spec'] = spec
    assert bool(hits([dim], 'iso_property_indicator_position')) is expected
    assert not hits([dim], 'iso_property_indicator_position', page=drawing(dict(name='Top'), family='asme'))


def test_repeated_hole_count_uses_a_multiplication_sign_in_iso_presentation():
    dim = dimension(kind='Diameter')
    dim['format_spec'] = '4x ⌀%.2f'
    assert hits([dim], 'iso_repetition_multiplication_symbol')
    dim['format_spec'] = '4× ⌀%.2f'
    assert not hits([dim], 'iso_repetition_multiplication_symbol')


def test_pictorial_projected_value_requires_true_feature_review_even_when_numeric_check_passes():
    dim = dimension()
    page = drawing(dict(name='Top', projection_kind='axonometric', view_preset='isometric'))
    assert hits([dim], 'projected_pictorial_dimension', page=page)
    dim['measure_type'] = 'True'
    assert not hits([dim], 'projected_pictorial_dimension', page=page)


def test_missing_references_and_unsupported_types_stay_visible_in_coverage():
    dim = dimension()
    dim['references'] = []
    unsupported = dimension('Area', 'Area')
    _, coverage = review([dim, unsupported])
    assert coverage['reference_identity_skipped'] == [dict(dimension='Width', reason='projected_reference_identity_unresolved')]
    assert coverage['dimensions_skipped'] == [dict(dimension='Area', reason='unsupported_dimension_type')]
    assert not coverage['scoped_checks_complete']
    assert not coverage['standard_conformance_certified']
    assert not coverage['cross_view_equivalence_assessed']


def test_review_does_not_mutate_drawing_state_and_rejects_unbounded_work():
    dimensions = [dimension()]
    before = deepcopy(dimensions)
    review(dimensions)
    assert dimensions == before
    with pytest.raises(ValueError, match='256'):
        review([dimension(str(index)) for index in range(257)])
