"""Read-only native dimension presentation units, separate from raw geometry.

Reviewed FreeCAD 0.21.2 and 1.0.0/1/2 formatters convert raw length through
UnitsApi::getBasicLengthUnit before applying FormatSpec. Its numeric a/e/f/g/w
conversions provide no raw-mm escape. The native schema table below follows
UnitsSchema.h, UnitsSchemaImperial1.h, UnitsSchemaCentimeters.h and
UnitsSchemaMeterDecimal.h from that release. No global preference is changed.
"""
import math
import re

MAX_NATIVE_TEXT=4096
_NATIVE_FORMAT=re.compile(r'%[+-]?(?P<width>[0-9]*)(?:\.(?P<precision>[0-9]*))?[aAeEfFgGwW]')
# schema: native basic length unit, mixed length notation, mixed angle notation
_SCHEMAS={0:('mm',False,False),1:('mm',False,False),2:('in',False,False),
    3:('in',False,False),4:('cm',False,False),5:('ft',True,False),
    6:('mm',False,False),7:('ft',False,True),8:('mm',False,False),9:('m',False,False)}
_FACTORS={'mm':1.,'cm':10.,'m':1000.,'in':25.4,'ft':304.8}
_REVIEWED_LAYOUTS={(0,21,2):{key:value for key,value in _SCHEMAS.items() if key<9},
    (1,0,0):_SCHEMAS,(1,0,1):_SCHEMAS,(1,0,2):_SCHEMAS}


def _number(value):
    if type(value) not in (int,float) or not math.isfinite(value) or value<=0:
        raise ValueError('Native unit conversion factor is unavailable')
    return float(value)


def _unit(value):
    if type(value) is not str or len(value)>64:
        raise ValueError('Native unit identifier is unavailable')
    value={'"':'in',"'":'ft'}.get(value.strip(),value.strip())
    # SI prefixes are case sensitive. An unknown spelling is not silently mm.
    if value not in _FACTORS:raise ValueError('Native unit identifier is unsupported')
    return value


def _version(App):
    try:
        parts=App.Version()[:3]
        if len(parts)!=3 or any(type(part) not in (int,str) for part in parts):return None
        return tuple(int(part) for part in parts)
    except (AttributeError,TypeError,ValueError,RuntimeError):return None


def _flag(units,name,fallback):
    method=getattr(units,name,None)
    if not callable(method):return fallback
    result=method()
    if type(result) is not bool:raise ValueError('Native unit notation mode is unavailable')
    return result


def _quantity_factor(units,unit):
    factor=_number(units.Quantity('1 '+unit).Value)
    if not math.isclose(factor,_FACTORS[unit],rel_tol=1.e-12,abs_tol=0.):
        raise ValueError('Native base-unit calibration disagrees with raw millimetres')
    return factor


def display_unit_context(App):
    """Return verified facts or explicit unknowns without creating a document.

    A direct native basic-unit API is preferred when present. The fallback is
    restricted to the source-reviewed schema layouts and independently
    cross-checked through pure schemaTranslate calls. Adaptive preferred units
    are not mistaken for the formatter's fixed basic unit. Mixed notation is
    outside this adapter's simple mm/degree presentation contract.
    """
    version=_version(App)
    result=dict(raw_length_unit='mm',raw_angle_unit='deg',schema_id=None,
        native_length_base_unit=None,native_length_factor_to_mm=None,
        native_length_mode='unknown',native_angle_mode='unknown',
        length_presentation_verified=False,angle_presentation_verified=False,
        mm_compatible=None,degree_compatible=None,verification_source='unavailable',
        formatter_length_policy='preferred_unit_per_value' if version==(1,1,0) else
            'fixed_basic_unit' if version in _REVIEWED_LAYOUTS else 'unverified',
        source_version=None if version is None else list(version))
    try:
        units=App.Units;schema=units.getSchema()
        if type(schema) is not int or not 0<=schema<=127:
            raise ValueError('Native unit schema is unavailable')
        result['schema_id']=schema
        layout=_REVIEWED_LAYOUTS.get(version)
        known=None if layout is None else layout.get(schema)
        direct=getattr(units,'getBasicLengthUnit',None)
        if callable(direct):
            base=_unit(direct())
            factor=_quantity_factor(units,base)
            source='native_basic_length_unit_api'
            multi_length=_flag(units,'isMultiUnitLength',None if known is None else known[1])
            multi_angle=_flag(units,'isMultiUnitAngle',None if known is None else known[2])
        else:
            if known is None:raise ValueError('Native schema version has no verified basic-unit mapping')
            if len(units.listSchemas())!=len(layout):
                raise ValueError('Native schema inventory differs from the verified source')
            base,multi_length,multi_angle=known
            factor=_quantity_factor(units,base)
            translated=units.schemaTranslate(units.Quantity('1 '+base),schema)
            if type(translated) not in (tuple,list) or len(translated)!=3:
                raise ValueError('Native schema calibration is unavailable')
            text,translated_factor,reported_unit=translated
            if type(text) is not str or len(text)>256:
                raise ValueError('Native schema calibration text exceeds its limit')
            reported_unit=_unit(reported_unit);translated_factor=_number(translated_factor)
            expected_reported=_quantity_factor(units,reported_unit)
            if not math.isclose(translated_factor,expected_reported,rel_tol=1.e-12,abs_tol=0.):
                raise ValueError('Native schema calibration factor disagrees with its unit')
            if multi_length:
                if reported_unit not in ('in','ft'):
                    raise ValueError('Native mixed-length calibration is inconsistent')
            elif reported_unit!=base or not math.isclose(translated_factor,factor,rel_tol=1.e-12,abs_tol=0.):
                raise ValueError('Native schema calibration disagrees with its basic unit')
            source='source_verified_schema_with_runtime_calibration'
        if units.getSchema()!=schema:raise ValueError('Native unit schema changed during inspection')
        result.update(native_length_base_unit=base,native_length_factor_to_mm=factor,
            native_length_mode='unknown' if multi_length is None else 'multi_value' if multi_length else 'single_value',
            native_angle_mode='unknown' if multi_angle is None else 'multi_value' if multi_angle else 'degrees',
            verification_source=source)
        # A non-mm base is a verified incompatibility even if a future API does
        # not expose its mixed-notation flag. A mm base needs that flag as well.
        if result['formatter_length_policy']=='fixed_basic_unit':
            result['mm_compatible']=False if base!='mm' else None if multi_length is None else not multi_length
        else:
            result['reason']='Native formatter unit behavior requires per-value verification'
        result['length_presentation_verified']=result['mm_compatible'] is not None
        # Only the reviewed formatter establishes raw degree presentation when
        # no independent native angle-unit API is exposed.
        if layout is not None and multi_angle is not None:
            result['degree_compatible']=not multi_angle
            result['angle_presentation_verified']=True
    except (AttributeError,TypeError,ValueError,RuntimeError,ReferenceError,OverflowError) as error:
        result['reason']=str(error)[:256]
    return result


def require_presentation(context,raw_unit,*,allow_unverified=False):
    """Creation gate; getters can still report incompatible/imported drawings.

    This tests the adapter's requested raw-unit presentation, independently of
    ISO/ASME style or an absent custom-template profile. It does not declare an
    imported unknown-profile sheet's intended units, or rewrite its dimensions.
    A legacy creation path may explicitly allow an unverified context, retaining
    all unknown flags. Strict GPS associations should use the default. Verified
    conflicts are refused in both modes; allowing legacy creation is not a unit
    presentation certificate.
    """
    key={'mm':'mm_compatible','deg':'degree_compatible'}.get(raw_unit)
    if key is None:raise ValueError('This dimension adapter supports mm and degree presentation')
    if type(allow_unverified) is not bool:raise ValueError('Legacy unit compatibility mode must be explicit')
    if context.get(key) is False:
        raise ValueError('Native dimension presentation conflicts with the requested '+raw_unit+
            ' units; this target has no adapter-supported per-object unit override')
    if context.get(key) is not True and not allow_unverified:
        raise ValueError('Native dimension '+raw_unit+' presentation is unverified; inspect target capabilities before creation')
    return context


def value_unit_context(App,quantity,raw_unit):
    """Verify the actual quantity's units where rendering is value dependent.

    FreeCAD 1.1.0 uses Quantity.getUserString's factor/unit for distances;
    Quantity.getUserPreferred exposes that same tuple. Normal scalar preferred
    notation can therefore be verified per value without guessing that an SI
    schema always prints mm. Mixed notation remains unverified. For angles a
    simple degree tuple is safe in either native formatting branch; other angle
    notation needs a separate renderer review. This does not certify precision.
    """
    result=display_unit_context(App)
    result.update(value_specific=True,raw_value_unit=raw_unit,raw_value=None,
        native_value_display_unit=None,native_value_factor_to_raw_unit=None)
    try:
        if raw_unit not in ('mm','deg'):raise ValueError('Expected a raw mm or degree quantity')
        units=App.Units;before=units.getSchema()
        value=quantity.Value
        if type(value) not in (int,float) or not math.isfinite(value):
            raise ValueError('Measured quantity value must be finite')
        expected=units.Quantity('1 '+raw_unit)
        if quantity.Unit!=expected.Unit:
            raise ValueError('Measured quantity dimension differs from its raw unit')
        result['raw_value']=float(value)
        if before!=result['schema_id'] or units.getSchema()!=before:
            raise ValueError('Native unit schema changed during quantity inspection')
        if tuple(result.get('source_version') or ()) in _REVIEWED_LAYOUTS:
            if raw_unit=='mm' and result['native_length_mode']=='single_value':
                result.update(native_value_display_unit=result['native_length_base_unit'],
                    native_value_factor_to_raw_unit=result['native_length_factor_to_mm'])
            elif raw_unit=='deg' and result['degree_compatible'] is True:
                result.update(native_value_display_unit='deg',native_value_factor_to_raw_unit=1.)
            return result
        if tuple(result.get('source_version') or ())!=(1,1,0):
            raise ValueError('Target formatter has no source-verified per-value unit path')
        preferred=quantity.getUserPreferred()
        if type(preferred) not in (tuple,list) or len(preferred)!=3:
            raise ValueError('Native preferred quantity tuple is unavailable')
        text,factor,unit=preferred
        if type(text) is not str or len(text)>MAX_NATIVE_TEXT or type(unit) is not str or not 0<len(unit)<=64:
            raise ValueError('Native preferred quantity notation exceeds its limit')
        factor=_number(factor);unit=unit.strip()
        canonical={'"':'in',"'":'ft','°':'deg'}.get(unit,unit)
        reported=units.Quantity('1 '+canonical)
        if reported.Unit!=expected.Unit or not math.isclose(_number(reported.Value),factor,rel_tol=1.e-12,abs_tol=0.):
            raise ValueError('Preferred unit factor disagrees with the quantity dimension')
        # A single scalar plus its reported unit is a bounded normal case.
        # Grouped numbers, DMS, compound feet/inches or arbitrary custom strings
        # must not be reinterpreted by a decimal-only adapter.
        number=r'[-+]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][-+]?\d+)?'
        if re.fullmatch(number+r'\s*'+re.escape(unit),text.strip()) is None:
            raise ValueError('Mixed or unsupported native preferred notation needs renderer review')
        if units.getSchema()!=before:raise ValueError('Native unit schema changed during quantity inspection')
        result.update(native_value_display_unit=canonical,native_value_factor_to_raw_unit=factor,
            verification_source='source_verified_native_quantity_preferred_value')
        if raw_unit=='mm':
            result.update(native_length_mode='value_specific',length_presentation_verified=True,
                mm_compatible=canonical=='mm' and math.isclose(factor,1.,rel_tol=1.e-12,abs_tol=0.))
        elif canonical=='deg' and math.isclose(factor,1.,rel_tol=1.e-12,abs_tol=0.):
            result.update(native_angle_mode='value_specific_degrees',angle_presentation_verified=True,degree_compatible=True)
        else:
            raise ValueError('Preferred angular units need explicit native renderer verification')
        result.pop('reason',None)
    except (AttributeError,TypeError,ValueError,RuntimeError,ReferenceError,OverflowError) as error:
        # A bad actual quantity cannot inherit a positive global-context claim.
        if raw_unit=='mm':result.update(mm_compatible=None,length_presentation_verified=False)
        elif raw_unit=='deg':result.update(degree_compatible=None,angle_presentation_verified=False)
        result['reason']=str(error)[:256]
    return result


def _bounded_format(value):
    """Bound native printf work before evaluating an imported numeric label.

    The reviewed formatter extracts a numeric conversion and passes it to
    QString::asprintf. Its special w conversion also reaches that formatter.
    Reject unrecognized percent syntax and large widths/precisions without
    calling native formatting or converting unbounded decimal integers.
    """
    if type(value) is not str or len(value)>MAX_NATIVE_TEXT:
        raise ValueError('Native dimension format exceeds the readback limit')
    position=0
    while True:
        position=value.find('%',position)
        if position<0:return
        conversion=_NATIVE_FORMAT.match(value,position)
        if conversion is None:
            raise ValueError('Native dimension percent format is outside the bounded numeric subset')
        for digits in (conversion['width'],conversion['precision']):
            digits=(digits or '').lstrip('0')
            if len(digits)>4 or digits and int(digits)>MAX_NATIVE_TEXT:
                raise ValueError('Native dimension field width/precision exceeds the readback limit')
        position=conversion.end()


def native_dimension_text(dimension):
    """Bounded native formatted-value readback, not a render/unit certificate.

    getText can differ from final GUI composition for mixed notation/tolerances.
    Inspect actual exported labels as well. Raw getRawValue remains mm/degrees.
    """
    try:
        for field in ('FormatSpec','FormatSpecOverTolerance','FormatSpecUnderTolerance'):
            _bounded_format(getattr(dimension,field,''))
        method=getattr(dimension,'getText',None)
        if not callable(method):raise ValueError('Native formatted-value API is unavailable')
        text=method()
        if type(text) is not str or len(text)>MAX_NATIVE_TEXT:
            raise ValueError('Native formatted value exceeds the readback limit')
        return dict(available=True,text=text,source='native_getText',rendered_label_verified=False)
    except (AttributeError,TypeError,ValueError,RuntimeError,ReferenceError,OverflowError) as error:
        return dict(available=False,text=None,source='native_getText',reason=str(error)[:256],rendered_label_verified=False)


def presentation_signature(context):
    """Stable unit facts for managed snapshots; omit localized diagnostic text."""
    return {name:context.get(name) for name in ('schema_id','native_length_base_unit',
        'native_length_factor_to_mm','native_length_mode','native_angle_mode',
        'length_presentation_verified','angle_presentation_verified','mm_compatible',
        'degree_compatible','verification_source','source_version','formatter_length_policy',
        'value_specific','raw_value_unit','raw_value','native_value_display_unit','native_value_factor_to_raw_unit')}
