"""Source-linked datum identifiers and a bounded ISO geometrical-specification set.

Native symbols store original SVG in the document. Semantic properties bind the
source face, inspected projected selection, ordered datum objects and supporting
measurements. These are engineering specifications, not measured deviations or
an automatic conformance/inspection certificate.
"""
import hashlib
import html
import json
import math
import re
from contextlib import contextmanager

POLICY = 'techdraw-geometrical-specification-v1'
MAX_METADATA = 65536
MAX_BREP_BYTES = 4*1024*1024
MAX_SYMBOLS = 256
SVG_PIXELS_PER_MM = 10000.
NATIVE_SYMBOL_SCALE = 3.78/SVG_PIXELS_PER_MM
TEXT_UNITS_PER_MM = 1000.
COMMANDS = frozenset({'create_techdraw_datum', 'create_techdraw_geometric_tolerance', 'get_techdraw_specification'})
CHARACTERISTICS = ('straightness', 'flatness', 'roundness', 'cylindricity',
    'parallelism', 'perpendicularity', 'angularity', 'position', 'coaxiality',
    'surface_profile', 'circular_runout', 'total_runout')
_ICONS = {
    'straightness': '<path d="M2 5H8"/>',
    'flatness': '<path d="M2 7L4 3H8L6 7Z"/>',
    'roundness': '<circle cx="5" cy="5" r="3"/>',
    'cylindricity': '<circle cx="5" cy="5" r="2"/><path d="M1 8L4 2M6 8L9 2"/>',
    'parallelism': '<path d="M2 8L5 2M5 8L8 2"/>',
    'perpendicularity': '<path d="M2 8H8M5 8V2"/>',
    'angularity': '<path d="M8 8H2L6 2"/>',
    'position': '<circle cx="5" cy="5" r="2.5"/><path d="M1 5H9M5 1V9"/>',
    'coaxiality': '<circle cx="5" cy="5" r="3"/><circle cx="5" cy="5" r="1.5"/>',
    'surface_profile': '<path d="M2 7A3 3 0 0 1 8 7Z"/>',
    'circular_runout': '<path d="M2 8L8 2M4.5 2H8V5.5"/>',
    'total_runout': '<path d="M1 8L6 3M3 3H6V6M4 8L9 3M6 3H9V6"/>',
}


@contextmanager
def _explicit_placement(App):
    # Native QGIView snaps programmatic positions too. Disable that preference
    # only while placing/updating this annotation, then restore its exact state.
    group=App.ParamGet('User parameter:BaseApp/Preferences/Mod/TechDraw/General')
    present=any(item[1]=='SnapViews' for item in (group.GetContents() or []))
    previous=group.GetBool('SnapViews',True)
    group.SetBool('SnapViews',False)
    try:yield
    finally:
        if present:group.SetBool('SnapViews',previous)
        else:group.RemBool('SnapViews')


def _point(values, name):
    if (type(values) not in (list, tuple) or len(values) != 2 or
            any(type(value) not in (int,float) or not math.isfinite(value) for value in values)):
        raise ValueError(name+' requires two finite millimetre coordinates')
    return [float(value) for value in values]


def _text(value, name, maximum=1024):
    if type(value) is not str or not value.strip() or len(value)>maximum:
        raise ValueError(name+' must contain a nonempty bounded string')
    return value


def _identifier(value):
    if type(value) is not str or re.fullmatch(r'[A-HJ-NPR-WYZ]{1,3}',value) is None:
        raise ValueError('Use 1..3 unambiguous capital datum letters; I, O, Q and X are outside this supported convention')
    return value


def _number(value, name, positive=False):
    if type(value) not in (int,float) or not math.isfinite(value) or (positive and value<=0):
        raise ValueError('Invalid '+name)
    return float(value)


def _symbols(page):
    values=list(page.getAllViews())
    if len(values)>MAX_SYMBOLS:
        raise ValueError('Specification review supports at most 256 page objects')
    return [value for value in values if getattr(value,'MCPSpecificationJson','')]


def metadata(symbol):
    raw=getattr(symbol,'MCPSpecificationJson','')
    if not raw:return None
    if type(raw) is not str or len(raw)>MAX_METADATA:
        raise ValueError('Specification metadata exceeds its limit')
    data=json.loads(raw)
    if (type(data) is not dict or data.get('policy')!=POLICY or
            data.get('kind') not in ('datum','geometric_tolerance')):
        raise ValueError('Unsupported geometrical specification metadata')
    return data


def face_signature(face):
    from .brep_identity import canonical_brep,POLICY as fingerprint_policy
    if face.isNull() or face.ShapeType!='Face':
        raise ValueError('Choose an actual source face')
    # Projection/GUI rendering may attach triangulation to the same exact face.
    # Hash a cleaned copy so display caches cannot retire an unchanged datum.
    brep=face.cleaned().exportBrepToString()
    if type(brep) is not str or not 0<len(brep)<=MAX_BREP_BYTES:
        raise ValueError('Source-face BRep exceeds its bounded specification contract')
    surface=face.Surface
    result=dict(surface=type(surface).__name__,fingerprint_policy=fingerprint_policy,
        brep_sha256=hashlib.sha256(canonical_brep(brep).encode()).hexdigest())
    if result['surface']=='Cylinder':
        result['radius_mm']=float(surface.Radius)
    return result


def _face(document, view, source_name, face_name):
    if (type(face_name) is not str or re.fullmatch(r'Face[1-9][0-9]{0,6}',face_name) is None or
            type(source_name) is not str):
        raise ValueError('Select a named source object and FaceN subelement')
    source=document.getObject(source_name)
    if source is None or not any(obj.Name==source_name for obj in view.Source) or not hasattr(source,'Shape'):
        raise ValueError('The source face must belong to a source of this projected view')
    face=source.Shape.getElement(face_name)
    return source,face,face_signature(face)


def _projected(document,page,view,value):
    from . import techdraw_dimensions as dims
    if type(value) is not dict or set(value)!={'name','reference_token'}:
        raise ValueError('Pass an inspected projected edge name and reference_token')
    row=dims.reference(view,value['name'])
    if row['kind']!='edge':
        raise ValueError('A source-feature indication needs a projected outline edge')
    if value['reference_token']!=dims.token(document,page,view,row):
        raise ValueError('Projected geometry changed; inspect it again')
    try:view.getCosmeticEdgeBySelection(row['name'])
    except ValueError:pass
    else:raise ValueError('A cosmetic edge cannot identify a source feature')
    return row


def _view_pose(view):
    return dict(x_mm=float(view.X),y_mm=float(view.Y),scale=float(view.Scale),
        direction=list(view.Direction),x_direction=list(view.XDirection),rotation_deg=float(view.Rotation))


def _size_dimension(document,page,view,reference_name,name,signature):
    from . import techdraw_dimensions as dims
    if type(name) is not str:
        raise ValueError('A derived axis/cylindrical datum requires its measured diameter dimension')
    obj=dims._dimension(document,page,name)
    data=dims.dimension_details(obj)
    if (data['type']!='Diameter' or data['arbitrary'] or
            data['references']!=[dict(view=view.Name,names=[reference_name])] or
            not math.isclose(data['value'],2*signature.get('radius_mm',-1),abs_tol=1e-6,rel_tol=1e-8)):
        raise ValueError('The size dimension must measure the selected cylinder diameter in this view')
    return obj,dict(name=obj.Name,value_mm=data['value'],references=data['references'])


def _nominal_dimensions(document,page,names,source_name=None):
    from . import techdraw_dimensions as dims
    if type(names) is not list or len(names)>16 or any(type(name) is not str for name in names) or len(set(names))!=len(names):
        raise ValueError('Choose at most 16 distinct theoretically exact dimensions')
    result=[]
    for name in names:
        obj=dims._dimension(document,page,name)
        data=dims.dimension_details(obj)
        if (data['dimension_role']!='theoretically_exact' or data['arbitrary'] or
                data['upper_tolerance'] or data['lower_tolerance']):
            raise ValueError('Nominal location/orientation support must use measured theoretically exact dimensions')
        if source_name is not None and not any(source.Name==source_name
                for ref in obj.References2D for source in getattr(ref[0],'Source',[])):
            raise ValueError('The nominal dimensions must describe the specified source part')
        result.append(dict(name=name,value=data['value'],unit=data['value_unit'],references=data['references']))
    return result


def validate_description(data):
    """Validate the supported semantic combinations, independently of FreeCAD."""
    if data['kind'] not in ('datum','geometric_tolerance'):
        raise ValueError('Unsupported specification kind')
    unsupported=('modifiers','material_condition','common_datums','datum_targets','projected_zone',
        'composite','all_around','all_over','tolerance_zone_offset','datum_modifiers')
    if any(key in data for key in unsupported):
        raise ValueError('This specification uses unsupported modifiers or compound/target semantics')
    _text(data['specification_source'],'Specification source')
    size=_number(data['font_size_mm'],'specification text height',positive=True)
    if not 1<=size<=20:raise ValueError('Specification text height must be 1..20 mm')
    _point(data['layout']['box_center_mm'],'Specification box centre')
    if 'font_em_mm' in data:
        em=_number(data['font_em_mm'],'lettering em size',positive=True)
        if not size/2<=em<=size*4:raise ValueError('Lettering metrics are outside the supported font range')
        _text(data['font_family'],'Lettering font family',256)
    if data['standard_family']!='din-iso' or data['decimal_marker'] not in (',','.'):
        raise ValueError('Unsupported specification family or numeric presentation')
    if data['kind']=='datum':
        _identifier(data['identifier'])
        _point(data['layout']['attachment_point_mm'],'Datum attachment point')
        if data['source_face']['surface'] not in ('Plane','Cylinder'):
            raise ValueError('This datum tool supports complete planar or cylindrical source faces')
        expected='plane' if data['source_face']['surface']=='Plane' else 'axis'
        if data['datum_type']!=expected:raise ValueError('Datum type disagrees with its source surface')
        if data['source_face']['surface']=='Cylinder' and not data.get('size_dimension'):
            raise ValueError('A cylindrical datum requires its size-dimension association')
        return
    characteristic=data['characteristic'];scope=data['feature_scope'];zone=data['zone_shape']
    if characteristic not in CHARACTERISTICS or scope not in ('surface','axis'):
        raise ValueError('Choose a supported geometrical characteristic and surface/axis scope')
    value=_number(data['tolerance_mm'],'tolerance-zone width',positive=True)
    precision=data['precision']
    if type(precision) is not int or not 0<=precision<=6 or value>1e6:
        raise ValueError('Tolerance width precision must be 0..6 and width at most 1000000 mm')
    rendered=format(value,'.'+str(precision)+'f')
    if not math.isclose(float(rendered),value,rel_tol=1e-12,abs_tol=1e-12) or float(rendered)<=0:
        raise ValueError('Precision must retain the specified nonzero tolerance width')
    surface=data['source_face']['surface'];datums=data['datums']
    if type(datums) is not list or len(datums)>3 or len({datum['name'] for datum in datums})!=len(datums):
        raise ValueError('Use at most three distinct ordered datum references')
    kinds=[datum['datum_type'] for datum in datums]
    if any(kind not in ('plane','axis') for kind in kinds):raise ValueError('Unsupported datum type')
    for datum in datums:_identifier(datum['identifier'])
    nominal=data['nominal_dimensions']
    if type(nominal) is not list or len(nominal)>16:
        raise ValueError('Nominal-dimension support exceeds its limit')
    if scope=='axis' and (surface!='Cylinder' or not data.get('size_dimension')):
        raise ValueError('Derived-axis scope requires a cylinder and an associated measured diameter')
    valid=False
    if characteristic=='flatness':
        valid=scope=='surface' and surface=='Plane' and zone=='parallel_planes' and not datums
    elif characteristic=='roundness':
        valid=scope=='surface' and surface=='Cylinder' and zone=='concentric_circles' and not datums
    elif characteristic=='cylindricity':
        valid=scope=='surface' and surface=='Cylinder' and zone=='coaxial_cylinders' and not datums
    elif characteristic=='straightness':
        valid=scope=='axis' and zone=='cylindrical' and not datums
    elif characteristic=='parallelism':
        valid=((scope=='surface' and surface=='Plane' and zone=='parallel_planes' and kinds==['plane']) or
            (scope=='axis' and zone=='cylindrical' and kinds==['axis']))
    elif characteristic=='perpendicularity':
        valid=((scope=='surface' and surface=='Plane' and zone=='parallel_planes') or
            (scope=='axis' and zone=='cylindrical')) and kinds==['plane']
    elif characteristic=='angularity':
        valid=(scope=='surface' and surface=='Plane' and zone=='parallel_planes' and kinds==['plane'] and
            any(nominal['unit']=='deg' for nominal in data['nominal_dimensions']))
    elif characteristic=='position':
        valid=scope=='axis' and zone=='cylindrical' and bool(datums) and bool(data['nominal_dimensions'])
    elif characteristic=='coaxiality':
        valid=scope=='axis' and zone=='cylindrical' and kinds==['axis']
    elif characteristic=='surface_profile':
        valid=scope=='surface' and zone=='equidistant_surfaces'
    elif characteristic in ('circular_runout','total_runout'):
        valid=(scope=='surface' and surface=='Cylinder' and kinds==['axis'] and
            zone==('concentric_circles' if characteristic=='circular_runout' else 'coaxial_cylinders'))
    if not valid:
        raise ValueError('This characteristic/feature/zone/datum combination is outside the supported ISO subset')


def _svg_start(width,height):
    if not 0<width<=2000 or not 0<height<=2000:
        raise ValueError('Specification symbol dimensions exceed the bounded sheet span')
    # QSvgRenderer can use a different physical-unit DPI from TechDraw's native
    # symbol renderer. Explicit pixel viewports and a matching native scale keep
    # mm geometry independent of that DPI; rounding is at most 0.00005 mm.
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{round(width*SVG_PIXELS_PER_MM)}" height="{round(height*SVG_PIXELS_PER_MM)}" '
        f'viewBox="0 0 {width:.9g} {height:.9g}">')


def _lettering(size):
    from PySide import QtGui
    font=QtGui.QFont('osifont');font.setPixelSize(10000)
    font.setHintingPreference(QtGui.QFont.PreferNoHinting)
    cap=float(QtGui.QFontMetricsF(font).capHeight())
    if not math.isfinite(cap) or cap<=0:raise ValueError('Native lettering cap-height metrics are unavailable')
    return dict(font_family=QtGui.QFontInfo(font).family(),font_em_mm=size*10000/cap,
        lettering_basis='native_font_cap_height')


def _font_cap_height(family,pixels):
    """Measure the actual SVG font on this target with bounded pixel size."""
    try:
        from PySide import QtGui
        families=QtGui.QFontDatabase().families()
        if len(families)>16384:
            raise ValueError('Current lettering font inventory exceeds the review limit')
        if not any(str(value).casefold()==family.casefold() for value in families):
            raise ValueError('Stored lettering font is unavailable on this target')
        font=QtGui.QFont(family);font.setPixelSize(pixels)
        font.setHintingPreference(QtGui.QFont.PreferNoHinting)
        if str(QtGui.QFontInfo(font).family()).casefold()!=family.casefold():
            raise ValueError('Stored lettering font was substituted on this target')
        cap=float(QtGui.QFontMetricsF(font).capHeight())
    except (ImportError,AttributeError,RuntimeError) as error:
        raise ValueError('Current native lettering metrics are unavailable') from error
    if not math.isfinite(cap) or cap<=0:
        raise ValueError('Current native lettering cap-height metrics are invalid')
    return cap


def _current_lettering(data):
    if data.get('lettering_basis')!='native_font_cap_height':
        raise ValueError('Stored lettering lacks a physical cap-height definition')
    family=_text(data.get('font_family'),'Lettering font family',256)
    em=_number(data.get('font_em_mm'),'lettering em size',positive=True)
    pixels=round(em*TEXT_UNITS_PER_MM)
    if not 1<=pixels<=80000:
        raise ValueError('Current lettering metric size exceeds the review limit')
    cap=_font_cap_height(family,pixels)/TEXT_UNITS_PER_MM
    if not math.isclose(cap,data['font_size_mm'],rel_tol=0.,abs_tol=.002):
        raise ValueError('Current font cap height differs from the specified lettering height')
    return dict(font_family=family,cap_height_mm=cap,current_font_metrics_verified=True)


def _svg_text(text,x,y,data):
    # QSvgRenderer rounds small raw pixel font sizes. Use finer local units so
    # the measured physical cap height survives that rounding and SVG export.
    family=html.escape(data.get('font_family','osifont,sans-serif'),quote=True)
    em=data.get('font_em_mm',data['font_size_mm'])
    return (f'<g transform="scale({1/TEXT_UNITS_PER_MM:.9g})"><text x="{x*TEXT_UNITS_PER_MM:.9g}" '
        f'y="{y*TEXT_UNITS_PER_MM:.9g}" font-family="{family}" font-size="{round(em*TEXT_UNITS_PER_MM)}" '
        f'text-anchor="middle" stroke="none" fill="black">{html.escape(text)}</text></g>')


def _frame_svg(data):
    height=2*data['font_size_mm'];size=data['font_size_mm']
    value=format(data['tolerance_mm'],'.'+str(data['precision'])+'f')
    if data['decimal_marker']==',':value=value.replace('.',',')
    value=('⌀' if data['zone_shape']=='cylindrical' else '')+value
    labels=[value]+[datum['identifier'] for datum in data['datums']]
    widths=[height]+[max(height,len(label)*size*.75+size) for label in labels]
    width=sum(widths);x=widths[0]
    content=[_svg_start(width,height),f'<g fill="none" stroke="black" stroke-width="0.35"><rect x="0" y="0" width="{width:.9g}" height="{height:.9g}"/>',
        f'<g transform="scale({height/10:.9g})" stroke-width="{3.5/height:.9g}">{_ICONS[data["characteristic"]]}</g>']
    for label,cell_width in zip(labels,widths[1:]):
        content.append(f'<path d="M{x:.9g} 0V{height:.9g}"/>')
        content.append(_svg_text(label,x+cell_width/2,height/2+size*.5,data))
        x+=cell_width
    content.append('</g></svg>')
    center=data['layout']['box_center_mm']
    return ''.join(content),dict(width_mm=width,height_mm=height,symbol_center_mm=center,
        leader_attachment_mm=[center[0]-width/2,center[1]])


def _datum_svg(data):
    size=data['font_size_mm'];height=2*size;width=max(height,len(data['identifier'])*size*.85+size)
    center=data['layout']['box_center_mm'];tip=data['layout']['attachment_point_mm']
    dx,dy=tip[0]-center[0],tip[1]-center[1]
    if abs(dx)/(width/2)>=abs(dy)/(height/2):
        attach=[center[0]+math.copysign(width/2,dx),center[1]]
    else:attach=[center[0],center[1]+math.copysign(height/2,dy)]
    distance=math.dist(attach,tip)
    if distance<5.:
        raise ValueError('Place the datum identifier at least 5 mm beyond its attachment point')
    u=[(attach[i]-tip[i])/distance for i in (0,1)]
    base=[tip[i]+u[i]*3. for i in (0,1)];normal=[-u[1]*1.75,u[0]*1.75]
    triangle=[tip,[base[i]+normal[i] for i in (0,1)],[base[i]-normal[i] for i in (0,1)]]
    bounds=[(center[0]-width/2,center[1]-height/2),(center[0]+width/2,center[1]+height/2),*triangle]
    low=[min(point[i] for point in bounds)-.3 for i in (0,1)]
    high=[max(point[i] for point in bounds)+.3 for i in (0,1)]
    w,h=high[0]-low[0],high[1]-low[1]
    def point(p):return f'{p[0]-low[0]:.9g},{high[1]-p[1]:.9g}'
    svg=(_svg_start(w,h)+f'<g stroke="black" stroke-width="0.35"><path d="M{point(attach)}L{point(base)}" fill="none"/>'+
        '<polygon points="'+' '.join(point(p) for p in triangle)+'" fill="black"/>'+
        f'<rect x="{center[0]-width/2-low[0]:.9g}" y="{high[1]-center[1]-height/2:.9g}" width="{width:.9g}" height="{height:.9g}" fill="white"/>'+
        _svg_text(data['identifier'],center[0]-low[0],high[1]-center[1]+size*.5,data)+'</g></svg>')
    return svg,dict(width_mm=w,height_mm=h,symbol_center_mm=[(low[i]+high[i])/2 for i in (0,1)],
        leader_attachment_mm=tip)


def symbol_svg(data):
    validate_description(data)
    return _datum_svg(data) if data['kind']=='datum' else _frame_svg(data)


def _datum_refs(document,page,names):
    if type(names) is not list or len(names)>3 or any(type(name) is not str for name in names) or len(set(names))!=len(names):
        raise ValueError('Choose at most three distinct ordered datum symbol names')
    result=[]
    for name in names:
        obj=document.getObject(name)
        if obj is None or not any(item.Name==obj.Name for item in page.getAllViews()):
            raise ValueError('Datum references must belong to this drawing page')
        if (metadata(obj) or {}).get('kind')!='datum':
            raise ValueError('Reference an actual typed datum identifier')
        data=_validate(document,page,obj)
        result.append(dict(name=name,identifier=data['identifier'],datum_type=data['datum_type'],
            source_name=data['source_name'],face_name=data['face_name']))
    if len({datum['identifier'] for datum in result})!=len(result):
        raise ValueError('A datum identifier is repeated in the datum system')
    return result


def _orientation_angle(first,second):
    a,b=list(first),list(second)
    if len(a)!=3 or len(b)!=3 or not all(math.isfinite(value) for value in a+b):
        raise ValueError('Unresolved nominal orientation vectors')
    length=math.sqrt(sum(value*value for value in a))*math.sqrt(sum(value*value for value in b))
    if length<=0:raise ValueError('Degenerate nominal orientation vector')
    cosine=min(1.,abs(sum(a[i]*b[i] for i in range(3)))/length)
    return math.degrees(math.acos(cosine))


def nominal_relation(document,data):
    """Check a narrow exact-nominal orientation relation, never physical error."""
    characteristic=data.get('characteristic')
    if characteristic not in ('parallelism','perpendicularity','angularity'):
        return dict(assessed=False,reason='characteristic_not_in_nominal_orientation_subset')
    try:
        face=document.getObject(data['source_name']).Shape.getElement(data['face_name'])
        datum=data['datums'][0]
        reference=document.getObject(datum['source_name']).Shape.getElement(datum['face_name'])
        angle=_orientation_angle(face.Surface.Axis,reference.Surface.Axis)
        if characteristic=='parallelism':expected=0.
        elif characteristic=='perpendicularity':expected=0. if data['feature_scope']=='axis' else 90.
        else:
            candidates=[]
            for item in data['nominal_dimensions']:
                if item['unit']=='deg':
                    value=abs(float(item['value']))%180.
                    candidates.append(min(value,180.-value))
            expected=min(candidates,key=lambda value:abs(value-angle))
        return dict(assessed=True,actual_nominal_angle_deg=angle,expected_nominal_angle_deg=expected,
            matches=math.isclose(angle,expected,abs_tol=1e-6),physical_deviation_measured=False)
    except (AttributeError,TypeError,KeyError,IndexError,ValueError,RuntimeError,OverflowError):
        return dict(assessed=False,reason='nominal_orientation_unresolved',physical_deviation_measured=False)


def _validate(document,page,symbol):
    from . import techdraw_dimensions as dims
    data=metadata(symbol)
    views=list(page.getAllViews())
    if len(views)>MAX_SYMBOLS:raise ValueError('Specification page object budget exceeded')
    if data is None or symbol.TypeId!='TechDraw::DrawViewSymbol' or not any(item.Name==symbol.Name for item in views):
        raise ValueError('Choose a source-linked geometrical specification on this page')
    _current_lettering(data)
    view=dims._view(document,page,data['view'])
    for obj in (symbol,view):
        provider=getattr(obj,'ViewObject',None)
        if provider is None or not bool(provider.Visibility) or not bool(getattr(obj,'Visibility',True)):
            raise ValueError('The specification and its source view must be visible on the drawing')
    source,face,current=_face(document,view,data['source_name'],data['face_name'])
    snapshot=face_signature(symbol.MCPSourceFaceSnapshot)
    original=data['source_face']
    if (type(original.get('brep_sha256')) is not str or re.fullmatch('[0-9a-f]{64}',original['brep_sha256']) is None or
            any(original.get(key)!=current.get(key) for key in ('surface','fingerprint_policy'))):
        raise ValueError('Original source-face definition is invalid')
    if original['surface']=='Cylinder':
        _number(original.get('radius_mm'),'original cylinder radius',positive=True)
    # FCStd can quantize insignificant geometric coordinates during serialization.
    # A native face snapshot undergoes the same writer/reader as the source, so
    # compare their current representations without rounding geometry ourselves.
    if current!=snapshot:raise ValueError('Source face geometry changed from its native snapshot')
    if dims.reference(view,data['projected_reference']['name'])!=data['projected_reference']:
        raise ValueError('Projected geometry changed')
    if symbol.MCPSourceFeature!=(source,[data['face_name']]) or symbol.MCPProjectionView is not view:
        raise ValueError('Native source/view links disagree with the specification')
    if _view_pose(view)!=data['view_pose']:
        raise ValueError('View placement/projection changed; review specification attachment')
    if data.get('size_dimension'):
        obj,current_size=_size_dimension(document,page,view,data['projected_reference']['name'],
            data['size_dimension']['name'],current)
        if current_size!=data['size_dimension'] or symbol.MCPSizeDimension is not obj:
            raise ValueError('Associated size dimension changed')
    if data['kind']=='geometric_tolerance':
        if _datum_refs(document,page,[datum['name'] for datum in data['datums']])!=data['datums']:
            raise ValueError('Datum system changed')
        if [obj.Name for obj in symbol.MCPDatums]!=[datum['name'] for datum in data['datums']]:
            raise ValueError('Native datum links changed')
        if _nominal_dimensions(document,page,[item['name'] for item in data['nominal_dimensions']],source.Name)!=data['nominal_dimensions']:
            raise ValueError('Associated nominal dimensions changed')
        if [obj.Name for obj in symbol.MCPNominalDimensions]!=[item['name'] for item in data['nominal_dimensions']]:
            raise ValueError('Native nominal-dimension links changed')
    else:
        if symbol.MCPDatumIdentifier!=data['identifier']:
            raise ValueError('Native datum identifier disagrees with semantic data')
        if any(other.Name!=symbol.Name and getattr(other,'MCPDatumIdentifier','')==data['identifier'] for other in page.getAllViews()):
            raise ValueError('The datum identifier is ambiguous on this page')
    svg,layout=symbol_svg(data)
    if symbol.Symbol!=svg:raise ValueError('Native symbol SVG content changed')
    if list(symbol.EditableTexts):raise ValueError('Native symbol editable-text overrides changed')
    if getattr(symbol,'Owner',None) is not None:raise ValueError('Native symbol owner/coordinate frame changed')
    if not math.isclose(float(symbol.Scale),NATIVE_SYMBOL_SCALE,rel_tol=1e-12) or str(symbol.ScaleType)!='Custom' or float(symbol.Rotation)!=0.:
        raise ValueError('Native symbol scale or rotation changed')
    if any(not math.isclose(actual,expected,abs_tol=1e-8,rel_tol=0.) for actual,expected in
            zip((float(symbol.X),float(symbol.Y)),layout['symbol_center_mm'])):
        raise ValueError('Native symbol placement changed: '+str([float(symbol.X),float(symbol.Y)])+' vs '+str(layout['symbol_center_mm']))
    return data


def _dimension_attachment_state(document,page,symbol,data,emit):
    required=(data['kind']=='datum' and data['datum_type']=='axis') or (
        data['kind']=='geometric_tolerance' and data['feature_scope']=='axis')
    result=dict(required=required,verified=False,attachment_names=[])
    if not required:return result
    from . import techdraw_dimension_attachments as attachments
    for obj in page.getAllViews():
        target=getattr(obj,'MCPAttachmentTarget',None)
        if not getattr(obj,'MCPDimensionAttachmentJson','') or target is None or target.Name!=symbol.Name:
            continue
        checked=attachments.check(document,page,obj,emit)
        if checked is not None and checked['target']==symbol.Name and checked['dimension']==data['size_dimension']['name']:
            result['attachment_names'].append(checked['name'])
    result['verified']=len(result['attachment_names'])==1
    if not result['verified']:
        emit(dict(check='derived_feature_size_attachment_missing_or_invalid',severity='error',specification=symbol.Name,
            message='A cylindrical datum or derived-axis tolerance needs one checked attachment to its measured '
                'diameter-line continuation. Inspect the size dimension and create/recreate its dimension attachment. '
                'An ordinary arrow on the cylinder outline does not establish this supported association.'))
    return result


def _surface_attachment_state(document,page,symbol,data,emit):
    required=data['kind']=='geometric_tolerance' and data['feature_scope']=='surface'
    result=dict(required=required,verified=False,leader_names=[])
    if not required:return result
    from . import techdraw_leaders as leaders
    for obj in page.getAllViews():
        target=getattr(obj,'MCPLeaderTarget',None)
        if not getattr(obj,'MCPLeaderJson','') or target is None or target.Name!=symbol.Name:
            continue
        checked=leaders.check(document,page,obj,emit)
        if (checked is not None and checked['target']==symbol.Name and
                checked['target_connection_geometry_verified'] and
                checked['native_state']['start_symbol']!='None'):
            result['leader_names'].append(checked['name'])
    result['verified']=bool(result['leader_names'])
    if not result['verified']:
        emit(dict(check='surface_feature_attachment_missing_or_invalid',severity='error',specification=symbol.Name,
            message='A surface tolerance frame needs a visible checked source-linked arrow reaching a frame side midpoint. '
                'Complete or recreate its leader and inspect which integral surface it identifies before delivery.'))
    return result


def check(document,page,symbol,emit):
    try:
        data=_validate(document,page,symbol)
        _,layout=symbol_svg(data)
        emit(dict(check='geometrical_specification_attachment_review',severity='warning',specification=symbol.Name,
            message='Review the source-face identification, leader/datum termination and any size-dimension association in the MCP image. Projected-edge linkage alone does not establish the full 3D feature or inspection operator.'))
        relation=nominal_relation(document,data)
        if relation.get('assessed') and not relation['matches']:
            emit(dict(check='geometrical_specification_nominal_orientation_mismatch',severity='error',specification=symbol.Name,
                nominal_relation=relation,message='The selected source features disagree with the stated nominal orientation relationship. Review the feature/datum selection and theoretically exact angular definition.'))
        size_attachment=_dimension_attachment_state(document,page,symbol,data,emit)
        surface_attachment=_surface_attachment_state(document,page,symbol,data,emit)
        datum_attachments=[]
        for ref in data.get('datums',[]):
            datum=document.getObject(ref['name'])
            datum_attachments.append(dict(datum=datum.Name,**_dimension_attachment_state(
                document,page,datum,metadata(datum),emit)))
        return dict(name=symbol.Name,kind=data['kind'],source_name=data['source_name'],face_name=data['face_name'],
            source_surface=data['source_face']['surface'],specification_source=data['specification_source'],
            semantic_specification=data,layout=layout,source_links_verified=True,nominal_relation=relation,
            native_geometry_snapshot_verified=True,
            lettering=_current_lettering(data),
            size_dimension_attachment=size_attachment,surface_feature_attachment=surface_attachment,
            referenced_datum_attachments=datum_attachments,
            symbol_mapping_resolution_mm=1/SVG_PIXELS_PER_MM,
            feature_outline_correspondence_verified=False,manufacturing_conformance_certified=False)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,IndexError,OverflowError) as exc:
        emit(dict(check='geometrical_specification_stale_or_invalid',severity='error',specification=symbol.Name,
            reason=str(exc)[:256],
            message='A datum/tolerance specification has stale source geometry, broken links or changed semantic/frame data. Inspect the part and regenerate it before delivery.'))
        return None


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets,techdraw_dimensions as dims,techdraw_presets
    if command not in COMMANDS:raise ValueError('Unknown geometrical specification command')
    unsupported=('modifiers','material_condition','common_datums','datum_targets','projected_zone',
        'composite','all_around','all_over','tolerance_zone_offset','datum_modifiers')
    if any(key in params for key in unsupported):
        raise ValueError('This specification uses unsupported modifiers or compound/target semantics')
    page=sheets._page(document,params.get('page_name'));dims.prepare(document,page,Gui)
    if command=='get_techdraw_specification':
        obj=document.getObject(params.get('symbol_name'))
        if obj is None or metadata(obj) is None:raise ValueError('Choose a typed datum/tolerance symbol')
        findings=[];result=check(document,page,obj,findings.append)
        return dict(document=document.Name,page=page.Name,specification=result,
            valid=result is not None and not any(item['severity']=='error' for item in findings),findings=findings)
    if (techdraw_presets.profile_details(page) or {}).get('standard_family')=='asme':
        raise ValueError('These semantic specifications currently implement a DIN/ISO subset; ASME interpretation requires separate support')
    view=dims._view(document,page,params.get('view_name'))
    if getattr(view,'MCPProjectionKind',None)=='axonometric':
        raise ValueError('Use an orthographic or section view for specification attachment')
    source,face,signature=_face(document,view,params.get('source_name'),params.get('face_name'))
    reference=_projected(document,page,view,params.get('reference'))
    size=_number(params.get('font_size_mm',3.5),'specification text height',positive=True)
    if not 1<=size<=20:raise ValueError('Specification text height must be 1..20 mm')
    data=dict(policy=POLICY,kind='datum' if command=='create_techdraw_datum' else 'geometric_tolerance',
        view=view.Name,view_pose=_view_pose(view),source_name=source.Name,face_name=params['face_name'],
        source_face=signature,projected_reference=reference,font_size_mm=size,
        specification_source=_text(params.get('specification_source'),'Specification source'),
        standard_family='din-iso',datum_standard='ISO 5459:2011',geometrical_standard='ISO 1101:2017',
        decimal_marker=',',
        layout=dict(box_center_mm=[_number(params.get('x_mm',100.),'symbol X'),_number(params.get('y_mm',100.),'symbol Y')]))
    data.update(_lettering(size))
    size_obj=None
    if params.get('size_dimension_name') is not None:
        size_obj,data['size_dimension']=_size_dimension(document,page,view,reference['name'],params['size_dimension_name'],signature)
    if data['kind']=='datum':
        data.update(identifier=_identifier(params.get('datum_identifier')),
            datum_type='plane' if signature['surface']=='Plane' else 'axis')
        if any((metadata(obj) or {}).get('identifier')==data['identifier'] for obj in _symbols(page)):
            raise ValueError('This datum identifier already exists on the page')
        if signature['surface']=='Plane':
            anchor=_point(params.get('anchor_mm'),'Projected datum anchor')
            import Part
            edge=view.getEdgeBySelection(reference['name'])
            if edge.distToShape(Part.Vertex(App.Vector(*anchor,0.)))[0]>1e-6:
                raise ValueError('The datum anchor must lie on its inspected projected edge')
            data['anchor_mm']=anchor
            data['layout']['attachment_point_mm']=[float(getattr(view,axis))+anchor[i]*float(view.Scale) for i,axis in enumerate(('X','Y'))]
        else:
            data['layout']['attachment_point_mm']=_point(params.get('attachment_point_mm'),'Size-dimension attachment point')
    else:
        nominal=_nominal_dimensions(document,page,params.get('nominal_dimension_names',[]),source.Name)
        data.update(characteristic=params.get('characteristic'),feature_scope=params.get('feature_scope','surface'),
            tolerance_mm=params.get('tolerance_mm'),zone_shape=params.get('zone_shape'),
            datums=_datum_refs(document,page,params.get('datum_names',[])),nominal_dimensions=nominal,
            precision=params.get('precision',3))
        if any(datum['source_name']==source.Name and datum['face_name']==data['face_name'] for datum in data['datums']):
            raise ValueError('A feature cannot establish its own referenced datum in this supported specification')
        if any(datum['source_name']!=source.Name for datum in data['datums']):
            raise ValueError('Cross-part/assembly datum systems are outside this supported specification')
    validate_description(data)
    svg,layout=symbol_svg(data)
    name=sheets._name(document,params.get('name','DatumIdentifier' if data['kind']=='datum' else 'GeometricTolerance'))
    with _explicit_placement(App),sheets._edit(document,'Create source-linked geometrical specification'):
        symbol=document.addObject('TechDraw::DrawViewSymbol',name)
        symbol.Symbol=svg;symbol.ScaleType='Custom';symbol.Scale=NATIVE_SYMBOL_SCALE
        symbol.addProperty('App::PropertyString','MCPSpecificationJson','MCP Drawing')
        symbol.addProperty('App::PropertyLinkSub','MCPSourceFeature','MCP Drawing')
        symbol.addProperty('Part::PropertyPartShape','MCPSourceFaceSnapshot','MCP Drawing')
        symbol.addProperty('App::PropertyLink','MCPProjectionView','MCP Drawing')
        symbol.addProperty('App::PropertyLink','MCPSizeDimension','MCP Drawing')
        symbol.addProperty('App::PropertyLinkList','MCPDatums','MCP Drawing')
        symbol.addProperty('App::PropertyLinkList','MCPNominalDimensions','MCP Drawing')
        symbol.addProperty('App::PropertyString','MCPDatumIdentifier','MCP Drawing')
        symbol.MCPSourceFeature=(source,[data['face_name']]);symbol.MCPProjectionView=view
        symbol.MCPSourceFaceSnapshot=face.copy(True,False)
        symbol.MCPSizeDimension=size_obj
        symbol.MCPDatums=[document.getObject(datum['name']) for datum in data.get('datums',[])]
        symbol.MCPNominalDimensions=[document.getObject(item['name']) for item in data.get('nominal_dimensions',[])]
        symbol.MCPDatumIdentifier=data.get('identifier','')
        symbol.MCPSpecificationJson=json.dumps(data,sort_keys=True,allow_nan=False)
        page.addView(symbol);symbol.X,symbol.Y=layout['symbol_center_mm']
        dims.prepare(document,page,Gui)
        findings=[];result=check(document,page,symbol,findings.append)
        if result is None:raise ValueError('The native specification failed its source/link/content checks: '+findings[0].get('reason','unresolved'))
    return dict(document=document.Name,page=page.Name,specification=result,findings=findings)
