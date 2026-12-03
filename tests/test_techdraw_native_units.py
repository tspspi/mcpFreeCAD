"""A raw-mm measurement must not silently become an unlabelled inch number."""
from types import SimpleNamespace

import pytest

from mcpfreecad.freecad import techdraw_native_units as units


class NativeUnits:
    def __init__(self,schema=0):
        self.schema=schema
        self.calls=[]

    def getSchema(self):return self.schema
    def listSchemas(self):return tuple('Schema '+str(i) for i in range(10))

    def Quantity(self,text):
        self.calls.append(('Quantity',text))
        return SimpleNamespace(Value={'1 mm':1.,'1 cm':10.,'1 m':1000.,'1 in':25.4,'1 ft':304.8,'1 deg':1.,'1 rad':57.29577951308232}[text],
            Unit='angle' if text in ('1 deg','1 rad') else 'length')

    def schemaTranslate(self,quantity,schema):
        self.calls.append(('schemaTranslate',schema))
        if schema==5:return ("1'",25.4,'in')
        reported={0:'mm',1:'mm',2:'"',3:'in',4:'cm',6:'mm',7:'ft',8:'mm',9:'m'}[schema]
        factor={0:1.,1:1.,2:25.4,3:25.4,4:10.,6:1.,7:304.8,8:1.,9:1000.}[schema]
        return ('1.00 '+reported,factor,reported)

    def setSchema(self,*args):raise AssertionError('The probe must not change units')


def native(schema=0,version=('1','0','2')):
    return SimpleNamespace(Units=NativeUnits(schema),Version=lambda:version,
        ParamGet=lambda *args:pytest.fail('No preference access is needed'))


@pytest.mark.parametrize('schema',[0,1,6,8])
def test_source_verified_native_mm_context_keeps_raw_units_and_global_state(schema):
    App=native(schema)
    context=units.display_unit_context(App)
    assert context['schema_id']==schema
    assert context['raw_length_unit']=='mm' and context['raw_angle_unit']=='deg'
    assert context['native_length_base_unit']=='mm'
    assert context['native_length_factor_to_mm']==1.
    assert context['mm_compatible'] and context['degree_compatible']
    assert context['length_presentation_verified'] and context['angle_presentation_verified']
    assert units.require_presentation(context,'mm') is context
    assert App.Units.schema==schema
    assert ('schemaTranslate',schema) in App.Units.calls


@pytest.mark.parametrize('schema,base,factor',[(2,'in',25.4),(3,'in',25.4),(4,'cm',10.),
    (5,'ft',304.8),(7,'ft',304.8),(9,'m',1000.)])
def test_known_non_mm_rendering_refuses_mm_creation_without_rewriting_measurements(schema,base,factor):
    App=native(schema)
    context=units.display_unit_context(App)
    assert context['native_length_base_unit']==base
    assert context['native_length_factor_to_mm']==factor
    assert context['raw_length_unit']=='mm' and context['length_presentation_verified']
    assert context['mm_compatible'] is False
    with pytest.raises(ValueError,match='conflicts'):units.require_presentation(context,'mm')
    assert App.Units.schema==schema


def test_mixed_feet_inches_calibration_is_not_mistaken_for_a_single_basic_unit():
    context=units.display_unit_context(native(5))
    assert context['native_length_base_unit']=='ft'
    assert context['native_length_mode']=='multi_value'
    assert context['mm_compatible'] is False
    assert context['degree_compatible'] is True
    civil=units.display_unit_context(native(7))
    assert civil['native_angle_mode']=='multi_value'
    with pytest.raises(ValueError,match='conflicts'):units.require_presentation(civil,'deg')


@pytest.mark.parametrize('version',[('1','1','0'),('9','9','9'),(True,0,2)])
def test_unknown_native_versions_do_not_inherit_a_schema_guess(version):
    context=units.display_unit_context(native(version=version))
    assert context['mm_compatible'] is None
    assert not context['length_presentation_verified']
    with pytest.raises(ValueError,match='unverified'):units.require_presentation(context,'mm')


@pytest.mark.parametrize('schema',[True,'0',128])
def test_unknown_schema_identity_is_explicit(schema):
    context=units.display_unit_context(native(schema))
    assert context['mm_compatible'] is None
    assert context['reason']


def test_schema_translation_mismatch_cannot_claim_mm():
    App=native()
    App.Units.schemaTranslate=lambda *args:('1.00 mm',25.4,'mm')
    context=units.display_unit_context(App)
    assert context['mm_compatible'] is None
    assert not context['length_presentation_verified']
    assert 'calibration' in context['reason']


def test_changed_schema_during_probe_has_no_stale_success():
    App=native();calls=[]
    def current():
        calls.append(True)
        return 0 if len(calls)==1 else 3
    App.Units.getSchema=current
    context=units.display_unit_context(App)
    assert context['mm_compatible'] is None
    assert 'changed' in context['reason']


def test_direct_native_unit_api_is_preferred_without_using_the_fallback_table():
    App=native()
    App.Units.getBasicLengthUnit=lambda:'mm'
    App.Units.isMultiUnitLength=lambda:False
    App.Units.isMultiUnitAngle=lambda:False
    App.Units.schemaTranslate=lambda *args:pytest.fail('No fallback calibration is needed')
    context=units.display_unit_context(App)
    assert context['verification_source']=='native_basic_length_unit_api'
    assert context['mm_compatible'] is True
    assert context['degree_compatible'] is True


def test_direct_mm_base_without_known_notation_mode_remains_unverified():
    App=native(version=('1','1','0'));App.Units.getBasicLengthUnit=lambda:'mm'
    context=units.display_unit_context(App)
    assert context['native_length_base_unit']=='mm'
    assert context['mm_compatible'] is None


@pytest.mark.parametrize('version,count',[(('0','21','2'),9),(('1','0','0'),10),(('1','0','1'),10)])
def test_source_reviewed_compatible_releases_are_calibrated_with_their_own_inventory(version,count):
    App=native(version=version);App.Units.listSchemas=lambda:tuple(str(i) for i in range(count))
    context=units.display_unit_context(App)
    assert context['mm_compatible'] and context['degree_compatible']
    assert context['formatter_length_policy']=='fixed_basic_unit'


def test_future_value_dependent_formatter_cannot_claim_universal_mm_from_a_basic_unit():
    App=native(version=('1','1','0'))
    App.Units.getBasicLengthUnit=lambda:'mm';App.Units.isMultiUnitLength=lambda:False
    App.Units.isMultiUnitAngle=lambda:False
    context=units.display_unit_context(App)
    assert context['native_length_base_unit']=='mm'
    assert context['formatter_length_policy']=='preferred_unit_per_value'
    assert context['mm_compatible'] is None
    with pytest.raises(ValueError,match='unverified'):units.require_presentation(context,'mm')


def test_legacy_creation_can_keep_unknown_versions_without_claiming_verified_units():
    context=units.display_unit_context(native(version=('1','1','0')))
    assert units.require_presentation(context,'mm',allow_unverified=True) is context
    assert context['mm_compatible'] is None and not context['length_presentation_verified']
    conflict=units.display_unit_context(native(3))
    with pytest.raises(ValueError,match='conflicts'):units.require_presentation(conflict,'mm',allow_unverified=True)


def test_native_unit_names_are_case_sensitive():
    App=native();App.Units.schemaTranslate=lambda *args:('1.00 Mm',1.,'Mm')
    context=units.display_unit_context(App)
    assert context['mm_compatible'] is None


def test_raw_unit_creation_contract_does_not_infer_inches_from_style_or_unknown_profile():
    context=units.display_unit_context(native())
    assert units.require_presentation(context,'mm')
    assert units.require_presentation(context,'deg')
    with pytest.raises(ValueError,match='supports mm'):units.require_presentation(context,'in')


def test_native_gettext_is_bounded_and_does_not_certify_the_final_render():
    dimension=SimpleNamespace(FormatSpec='⌀%.1f',getText=lambda:'⌀20,0 mm')
    read=units.native_dimension_text(dimension)
    assert read['available'] and read['text']=='⌀20,0 mm'
    assert not read['rendered_label_verified']


@pytest.mark.parametrize('text',[b'20.0','x'*(units.MAX_NATIVE_TEXT+1),None])
def test_unusable_native_formatted_value_is_not_silently_an_empty_mm_label(text):
    read=units.native_dimension_text(SimpleNamespace(getText=lambda:text))
    assert not read['available'] and read['text'] is None and read['reason']


def test_oversized_format_stops_before_native_text_evaluation():
    dimension=SimpleNamespace(FormatSpec='x'*(units.MAX_NATIVE_TEXT+1),
        getText=lambda:pytest.fail('Oversized format reached native formatting'))
    assert not units.native_dimension_text(dimension)['available']


@pytest.mark.parametrize('field',['FormatSpec','FormatSpecOverTolerance','FormatSpecUnderTolerance'])
@pytest.mark.parametrize('spec',['%999999999f','%.999999999f','%'+('9'*1000)+'w',
    '%*w','%.*f','%s','%n','%1..4f','%%999999999f','%4097f'])
def test_imported_unbounded_or_unsupported_printf_formats_never_reach_native_formatting(field,spec):
    dimension=SimpleNamespace(getText=lambda:pytest.fail('Unsafe format reached native formatting'))
    setattr(dimension,field,spec)
    read=units.native_dimension_text(dimension)
    assert not read['available'] and read['text'] is None
    assert 'format' in read['reason'] or 'width/precision' in read['reason']


@pytest.mark.parametrize('spec',['%.0f','%+.2f','⌀%.1f','(%08.3f)','%g','%w','%12.6W','plain label'])
def test_bounded_native_numeric_formats_remain_readable(spec):
    read=units.native_dimension_text(SimpleNamespace(FormatSpec=spec,getText=lambda:'20.00'))
    assert read['available'] and read['text']=='20.00'


def test_unavailable_native_text_is_explicit():
    assert not units.native_dimension_text(SimpleNamespace())['available']


def test_snapshot_signature_omits_localized_or_diagnostic_content():
    context=units.display_unit_context(native());context['reason']='Localized diagnostic'
    signature=units.presentation_signature(context)
    assert 'reason' not in signature and signature['mm_compatible']


def test_actual_quantity_fixed_formatter_does_not_follow_adaptive_user_preferred_metres():
    quantity=SimpleNamespace(Value=20000.,Unit='length',getUserPreferred=lambda:('20.00 m',1000.,'m'))
    context=units.value_unit_context(native(),quantity,'mm')
    assert context['raw_value']==20000. and context['mm_compatible']
    assert context['formatter_length_policy']=='fixed_basic_unit'


@pytest.mark.parametrize('value,text,factor,unit,compatible',[
    (20.,'20.00 mm',1.,'mm',True),(20.,'20,00 mm',1.,'mm',True),
    (20000.,'20.00 m',1000.,'m',False),(25.4,'1.00 in',25.4,'in',False),
    (0.,'0.00 mm',1.,'mm',True),(-20.,'-20.00 mm',1.,'mm',True),
])
def test_actual_quantity_preferred_formatter_uses_its_value_specific_factor(value,text,factor,unit,compatible):
    App=native(version=('1','1','0'))
    quantity=SimpleNamespace(Value=value,Unit='length',getUserPreferred=lambda:(text,factor,unit))
    context=units.value_unit_context(App,quantity,'mm')
    assert context['raw_value']==value
    assert context['mm_compatible']==compatible
    assert context['length_presentation_verified']
    assert context['native_value_display_unit']==unit
    if compatible:assert units.require_presentation(context,'mm')
    else:
        with pytest.raises(ValueError,match='conflicts'):units.require_presentation(context,'mm')
    assert App.Units.schema==0


def test_preferred_degree_quantity_is_supported_without_unit_scheme_changes():
    quantity=SimpleNamespace(Value=90.,Unit='angle',getUserPreferred=lambda:('90.00°',1.,'°'))
    context=units.value_unit_context(native(version=('1','1','0')),quantity,'deg')
    assert context['degree_compatible'] and context['raw_value_unit']=='deg'


@pytest.mark.parametrize('text,factor,unit',[("1'",25.4,'in'),('20 mm',1000.,'mm'),
    ('20.0 mm',float('inf'),'mm'),('20.0 mm',0.,'mm'),('1,000.00 mm',1.,'mm')])
def test_unknown_or_inconsistent_quantity_presentation_cannot_claim_mm(text,factor,unit):
    quantity=SimpleNamespace(Value=20.,Unit='length',getUserPreferred=lambda:(text,factor,unit))
    context=units.value_unit_context(native(version=('1','1','0')),quantity,'mm')
    assert context['mm_compatible'] is None
    assert not context['length_presentation_verified']
    with pytest.raises(ValueError,match='unverified'):units.require_presentation(context,'mm')


def test_dimensionally_wrong_actual_quantity_cannot_inherit_global_mm_success():
    context=units.value_unit_context(native(),SimpleNamespace(Value=20.,Unit='angle'),'mm')
    assert context['mm_compatible'] is None and not context['length_presentation_verified']
