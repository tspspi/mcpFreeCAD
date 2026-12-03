"""Bounded review of dimension specification and presentation semantics.

Checks operate on inspected drawing readback. Reference identity establishes
only that two specifications address the same projected selection. It cannot
establish equivalence between views or detect every closed dimension chain.
Standards guidance is paraphrased; no normative text or figures are embedded.
"""
import math
import re


MAX_DIMENSIONS = 256
SUPPORTED_TYPES = ('Distance', 'DistanceX', 'DistanceY', 'Radius', 'Diameter', 'Angle', 'Angle3Pt')
DIMENSION_ROLES = ('controlling', 'auxiliary', 'theoretically_exact')
_MEASURE_FORMAT = re.compile(r'%(?:[-+ #0]*)(?:\d+)?(?:\.\d+)?[fFeEgG]')


def _auxiliary_format(spec):
    if not isinstance(spec, str):
        return False
    formats = list(_MEASURE_FORMAT.finditer(spec))
    if len(formats) != 1:
        return False
    before, after = spec[:formats[0].start()], spec[formats[0].end():]
    # ISO 129-1 also illustrates R(8): the property indicator can remain
    # outside the parentheses identifying the information-only value.
    return before.count('(') - before.count(')') == 1 and ')' in after


def _role(dimension):
    explicit = dimension.get('dimension_role')
    if explicit is not None:
        return explicit if explicit in DIMENSION_ROLES else None
    if dimension.get('theoretical_exact'):
        return 'theoretically_exact'
    if _auxiliary_format(dimension.get('format_spec')):
        return 'auxiliary'
    return 'controlling'


def _reference_identity(dimension, edge_index):
    refs = dimension.get('references')
    if not isinstance(refs, list) or not 1 <= len(refs) <= 3:
        return None
    selected = []
    for ref in refs:
        if not isinstance(ref, dict):
            return None
        view, names = ref.get('view'), ref.get('names')
        if (not isinstance(view, str) or not view or len(view) > 256 or
                not isinstance(names, list) or not 1 <= len(names) <= 3):
            return None
        for name in names:
            if not isinstance(name, str) or re.fullmatch(r'(?:Edge|Vertex)[0-9]{1,7}', name) is None:
                return None
            selected.append((view, name))
    if len(selected) > 3 or len(set(selected)) != len(selected):
        return None
    kind = dimension['type']
    if kind == 'Angle3Pt':
        if len(selected) != 3:
            return None
        # Reversing the rays preserves the angle, changing its middle vertex does not.
        selected = [min(selected[0], selected[2]), selected[1], max(selected[0], selected[2])]
    else:
        selected.sort()
    if kind in ('Radius', 'Diameter'):
        if len(selected) != 1:
            return None
        kind = 'circular_size'
    elif kind in ('Distance', 'DistanceX', 'DistanceY'):
        if len(selected) not in (1, 2):
            return None
        if len(selected) == 1:
            edge = edge_index.get(selected[0], {})
            points = edge.get('vertices_mm') or []
            if edge.get('curve') == 'Line' and len(points) == 2:
                try:
                    dx, dy = (abs(points[1][i] - points[0][i]) for i in (0, 1))
                    if all(math.isfinite(value) for value in (dx, dy)):
                        if dx > 1e-6 and dy <= 1e-6 and kind in ('Distance', 'DistanceX'):
                            kind = 'DistanceX'
                        elif dy > 1e-6 and dx <= 1e-6 and kind in ('Distance', 'DistanceY'):
                            kind = 'DistanceY'
                except (TypeError, IndexError):
                    pass
    elif kind == 'Angle' and len(selected) != 2:
        return None
    return (kind, bool(dimension.get('inverted')), tuple(selected))


def _native_unit_review(page, dimension, expected_unit, finding):
    """Compare printed-unit evidence with explicit intent, never raw units alone."""
    name = dimension['name']
    context = dimension.get('native_unit_context')
    requested = dimension.get('requested_presentation_unit')
    if requested is not None and requested != expected_unit:
        finding('dimension_presentation_intent_mismatch', dimension,
            'The declared presentation unit disagrees with the dimension type. Reconcile its unit intent.', 'error')
    declared = requested == expected_unit or (expected_unit == 'mm' and
        (page.get('drawing_profile') or {}).get('linear_unit') == 'mm')
    if not isinstance(context, dict):
        return dict(dimension=name, status='unverified', reason='native_unit_context_unavailable')
    compatible_key, verified_key = ('degree_compatible', 'angle_presentation_verified') if expected_unit == 'deg' else (
        'mm_compatible', 'length_presentation_verified')
    compatible, verified = context.get(compatible_key), context.get(verified_key)
    if verified is True and compatible is True:
        return dict(dimension=name, status='verified', presentation_unit=expected_unit)
    if verified is True and compatible is False:
        if declared:
            finding('native_dimension_presentation_unit_mismatch', dimension,
                'Native printed units conflict with the declared dimension or sheet units. Resolve the target presentation and inspect the export.',
                'error', requested_unit=expected_unit)
            return dict(dimension=name, status='conflict', requested_unit=expected_unit)
        finding('native_dimension_presentation_requires_review', dimension,
            'Native presentation differs from the adapter\'s simple mm/degree convention. Review the sheet\'s declared units and actual printed notation; internal geometry units do not establish presentation intent.')
        return dict(dimension=name, status='review_required', reason='presentation_intent_undeclared')
    finding('native_dimension_presentation_unverified', dimension,
        'Native printed units could not be verified. Inspect the target formatter and exported value before delivery.',
        requested_unit=expected_unit if declared else None)
    return dict(dimension=name, status='unverified', reason='native_formatter_unverified')


def check_standard_rules(page, dimensions, emit, view_geometry=None, view_vertices=None):
    """Emit bounded actionable review findings and return precise check coverage.

Role/limit consistency and repeated projected reference identities are checked
for all profiles. ISO property-indicator placement is checked only for an
explicit ``din-iso`` profile. ``view_vertices`` is reserved for later geometric
coverage and is never treated as proof of feature/location completeness.
"""
    if len(dimensions) > MAX_DIMENSIONS:
        raise ValueError('Standard review supports at most 256 dimensions per page')
    views = {view['name']: view for view in page.get('views', [])}
    edge_index = {(view, row['name']): row for view, rows in (view_geometry or {}).items() for row in rows}
    iso = (page.get('drawing_profile') or {}).get('standard_family') == 'din-iso'
    checked, skipped, identity_checked, identity_skipped = [], [], [], []
    native_unit_review = []
    groups = {}

    def finding(check, dimension, message, severity='warning', **extra):
        emit(dict(check=check, severity=severity, dimension=dimension['name'], message=message, **extra))

    for dimension in dimensions:
        name, kind = dimension['name'], dimension.get('type')
        if kind not in SUPPORTED_TYPES:
            skipped.append(dict(dimension=name, reason='unsupported_dimension_type'))
            continue
        checked.append(name)
        role = _role(dimension)
        if role is None:
            finding('unknown_dimension_role', dimension,
                'Dimension role is unrecognized. Establish controlling, auxiliary or theoretically exact intent.', 'error')
        native_exact = dimension.get('theoretical_exact')
        if native_exact is not None and role is not None and bool(native_exact) != (role == 'theoretically_exact'):
            finding('dimension_role_frame_mismatch', dimension,
                'The declared dimension role disagrees with the native theoretical-exact frame. Reconcile intent and presentation.', 'error')
        spec = dimension.get('format_spec')
        if role == 'auxiliary' and isinstance(spec, str) and not _auxiliary_format(spec):
            finding('auxiliary_dimension_parentheses_missing', dimension,
                'An auxiliary dimension must be identified by parentheses around its value. Correct the format and inspect the export.')
        if role == 'controlling' and _auxiliary_format(spec):
            finding('dimension_role_parentheses_mismatch', dimension,
                'A controlling dimension uses information-only parentheses. Reconcile its declared purpose and actual presentation.')
        limits = [dimension.get(key) for key in ('lower_tolerance', 'upper_tolerance')]
        if all(value is not None for value in limits):
            if not all(type(value) in (int, float) and math.isfinite(value) for value in limits):
                finding('invalid_dimension_limits', dimension,
                    'Individual limit deviations must be finite numeric values.', 'error')
            elif limits[0] > limits[1]:
                finding('reversed_dimension_limits', dimension,
                    'The lower limit deviation exceeds the upper deviation. Correct the specification.', 'error')
            elif role in ('auxiliary', 'theoretically_exact') and any(limits):
                finding('dimension_role_with_individual_limits', dimension,
                    'An auxiliary or theoretically exact dimension carries individual limit deviations. Resolve its specification role before delivery.',
                    'error' if role == 'theoretically_exact' else 'warning')
        unit = dimension.get('value_unit')
        expected_unit = 'deg' if kind in ('Angle', 'Angle3Pt') else 'mm'
        native_unit_review.append(_native_unit_review(page, dimension, expected_unit, finding))
        if unit is not None and unit != expected_unit:
            finding('dimension_value_unit_mismatch', dimension,
                'Dimension type and measurement unit disagree. Repair or refresh the measured dimension.', 'error', expected_unit=expected_unit)

        if iso and isinstance(spec, str):
            formats = list(_MEASURE_FORMAT.finditer(spec))
            if len(formats) != 1:
                finding('dimension_numeric_format_unverified', dimension,
                    'The format does not expose exactly one supported measured numeric conversion. Inspect its actual exported value and symbols.')
            else:
                indicator = {'Radius': ('R',), 'Diameter': ('⌀', 'Ø')}.get(kind)
                prefix = spec[:formats[0].start()]
                if prefix.endswith('('):
                    prefix = prefix[:-1]
                if indicator and not prefix.endswith(indicator):
                    finding('iso_property_indicator_position', dimension,
                        'The radius/diameter property indicator must immediately precede its dimensional value. Correct spacing/order and inspect the glyph.')
            if re.match(r'^\(?\s*\d+\s*[xX]\s*(?:⌀|Ø|R)', spec):
                finding('iso_repetition_multiplication_symbol', dimension,
                    'A repeated-feature count uses a letter x. Use the multiplication sign × and verify that the count describes the inspected features.')

        if dimension.get('measure_type', 'Projected') == 'Projected':
            parent_names = {ref.get('view') for ref in (dimension.get('references') or []) if isinstance(ref, dict)}
            pictorial = sorted(parent for parent in parent_names if parent in views and (
                views[parent].get('projection_kind') == 'axonometric' or views[parent].get('view_preset') == 'isometric'))
            if pictorial:
                finding('projected_pictorial_dimension', dimension,
                    'This measurement uses a foreshortened pictorial projection. Verify the true source-space feature and use a suitable orthographic/section view for its manufacturing dimension.', views=pictorial)

        if role == 'auxiliary' or dimension.get('arbitrary'):
            continue
        key = _reference_identity(dimension, edge_index) if role is not None else None
        if key is None:
            identity_skipped.append(dict(dimension=name, reason='projected_reference_identity_unresolved'))
        else:
            identity_checked.append(name)
            groups.setdefault(key, []).append(name)

    for names in groups.values():
        if len(names) > 1:
            emit(dict(check='duplicate_controlling_dimension', severity='warning', dimensions=names,
                message='Multiple controlling/theoretically exact dimensions specify the same projected feature and measurement. Keep one governing specification; identify an intentional information-only repetition as auxiliary after engineering review.'))
    native_units_complete = all(row['status'] == 'verified' for row in native_unit_review) and not skipped
    return dict(policy='techdraw-standard-review-v1', dimensions_checked=checked,
        dimensions_skipped=skipped, reference_identity_checked=identity_checked,
        reference_identity_skipped=identity_skipped,
        scoped_checks_complete=not skipped and not identity_skipped and native_units_complete,
        iso_property_indicator_check_performed=iso,
        native_unit_review=native_unit_review,
        native_unit_review_complete=native_units_complete,
        cross_view_equivalence_assessed=False, closed_dimension_chains_assessed=False,
        feature_completeness_assessed=False, standard_conformance_certified=False)
