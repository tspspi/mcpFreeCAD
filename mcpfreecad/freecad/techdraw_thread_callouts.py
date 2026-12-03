"""Source-bound thread specifications, kept separate from measured bore sizes.

Nominal thread size, pitch, class and extent are explicit engineering intent.
Inspected circles establish the chosen population and its current geometry.
"""
import json
import math
import re

from . import techdraw_hole_callouts as holes


COMMANDS = frozenset({'create_techdraw_thread_callout','get_techdraw_thread_callout'})
POLICY = 'techdraw-thread-callout-v1'
MAX_METADATA = 65536
MAX_MEMBERS = 64


def _plain(value, name, maximum=256):
    if (type(value) is not str or not value.strip() or len(value)>maximum or
            any(ord(c)<32 or c in '<>' for c in value)):
        raise ValueError(name+' requires nonempty plain text without markup or control characters')
    return value.strip()


def _number(value, name):
    if type(value) not in (int,float) or not math.isfinite(value) or not 1.e-6<=value<=1.e6:
        raise ValueError(name+' must be a positive finite number in 0.000001..1000000 mm')
    return float(value)


def specification(params):
    designation=_plain(params.get('designation'),'Metric designation',64)
    if re.fullmatch(r'M(?:[1-9][0-9]{0,5}|0)(?:[.,][0-9]{1,9})?',designation) is None:
        raise ValueError('Specify M followed by the nominal diameter; supply pitch and class separately')
    nominal=_number(float(designation[1:].replace(',','.')),'Nominal thread diameter')
    pitch=_number(params.get('pitch_mm'),'Thread pitch')
    if pitch>=nominal:
        raise ValueError('Thread pitch must be smaller than nominal diameter')
    kind=params.get('thread_kind')
    if kind not in ('internal','external'):
        raise ValueError('Specify internal or external thread kind')
    tolerance=_plain(params.get('tolerance_class'),'Thread tolerance class',16)
    pattern=r'(?:[3-9][GH]){1,2}' if kind=='internal' else r'(?:[3-9][efgh]){1,2}'
    if re.fullmatch(pattern,tolerance) is None:
        raise ValueError('Use an explicit case-correct ISO metric thread tolerance class')
    hand=params.get('handedness')
    if hand not in ('right','left'):
        raise ValueError('Specify right or left handedness explicitly')
    role=params.get('circle_role')
    if role not in ('tap_drill','nominal_envelope') or (kind=='external' and role!='nominal_envelope'):
        raise ValueError('Internal threads select tap_drill or nominal_envelope; external threads select nominal_envelope')
    extent=params.get('extent')
    allowed=('through','blind') if kind=='internal' else ('specified_length',)
    if extent not in allowed:
        raise ValueError('Choose through/blind for internal or specified_length for external threads')
    depth=params.get('thread_depth_mm')
    depth_name=params.get('depth_dimension_name')
    if extent=='through':
        if depth is not None or depth_name is not None:
            raise ValueError('Through threads omit depth and depth dimension')
    else:
        depth=_number(depth,'Thread depth/length')
        depth_name=_plain(depth_name,'Measured available-depth/length dimension',80)
    return dict(designation=designation,nominal_diameter_mm=nominal,pitch_mm=pitch,
        tolerance_class=tolerance,thread_kind=kind,handedness=hand,circle_role=role,
        extent=extent,thread_depth_mm=depth,depth_dimension=depth_name,
        entry_face=_plain(params.get('entry_face'),'Entry/start face'),
        specification_source=_plain(params.get('specification_source'),'Specification source',1024))


def _numeric_text(value, marker):
    text=format(value,'.9f').rstrip('0').rstrip('.')
    return text.replace('.',marker)


def text_lines(data):
    marker=data['decimal_marker']
    prefix=str(data['quantity'])+'× ' if data['quantity']>1 else ''
    designation=('M'+_numeric_text(data['nominal_diameter_mm'],marker)+'×'+
        _numeric_text(data['pitch_mm'],marker)+'-'+data['tolerance_class'])
    if data['handedness']=='left':
        designation+='-LH'
    lines=[prefix+designation]
    if data['extent']=='through':
        lines.append('THREAD THRU')
    else:
        word='THREAD DEPTH ' if data['extent']=='blind' else 'THREAD LENGTH '
        lines.append(word+_numeric_text(data['thread_depth_mm'],marker))
    lines.append(('ENTRY: ' if data['thread_kind']=='internal' else 'START: ')+data['entry_face'])
    return lines


def _population(rows, data):
    population=holes.analyze(rows)
    measured=population['diameter_mm']
    nominal=data['nominal_diameter_mm']
    if data['circle_role']=='tap_drill':
        if measured>=nominal-1.e-6:
            raise ValueError('The selected tap-drill diameter must be smaller than the specified nominal thread')
    elif not math.isclose(measured,nominal,rel_tol=1.e-8,abs_tol=1.e-6):
        raise ValueError('A nominal-envelope reference must match the specified nominal diameter')
    return population


def _frame(view):
    return dict(source_names=[obj.Name for obj in view.Source],direction=list(view.Direction),
        x_direction=list(view.XDirection),rotation_deg=float(view.Rotation))


def metadata(note):
    raw=getattr(note,'MCPThreadCalloutJson','')
    if not raw:
        return None
    if type(raw) is not str or len(raw)>MAX_METADATA:
        raise ValueError('Thread callout metadata exceeds its limit')
    data=json.loads(raw)
    if type(data) is not dict or data.get('policy')!=POLICY:
        raise ValueError('Unsupported thread callout metadata')
    # Validate semantic fields again; a modified JSON field must not bypass input checks.
    params=dict(data,depth_dimension_name=data.get('depth_dimension'))
    checked=specification(params)
    if any(data.get(key)!=value for key,value in checked.items()):
        raise ValueError('Thread callout specification metadata changed')
    if data.get('decimal_marker') not in (',','.'):
        raise ValueError('Invalid thread decimal marker')
    if (type(data.get('members')) is not list or not 1<=len(data['members'])<=MAX_MEMBERS or
            type(data.get('quantity')) is not int or data['quantity']!=len(data['members'])):
        raise ValueError('Invalid thread population metadata')
    return data


def _available_depth(document,page,view,name):
    return holes._axial_depth(document,page,view,name)

def _annotation(document,page,name):
    note=document.getObject(name)
    if (note is None or note.TypeId!='TechDraw::DrawViewAnnotation' or
            not any(obj.Name==note.Name for obj in page.getAllViews())):
        raise ValueError('Choose a thread annotation on this page')
    return note


def check(document,page,note,emit):
    """Check actual selected circles, native links, annotation and depth binding."""
    from . import techdraw_dimensions as dims
    try:
        data=metadata(note)
        if data is None:
            return None
        view=dims._view(document,page,data['view'])
        if getattr(note,'MCPThreadSourceView',None) is not view or _frame(view)!=data['frame']:
            raise ValueError('Thread source binding or projection frame changed')
        rows=[]
        for member in data['members']:
            name=member['name']
            try:view.getCosmeticEdgeBySelection(name)
            except ValueError:pass
            else:raise ValueError('Cosmetic geometry cannot establish a thread population')
            rows.append(dims.reference(view,name))
        population=_population(rows,data)
        if population!={key:data[key] for key in ('members','quantity','diameter_mm')}:
            raise ValueError('Selected thread population changed')
        if list(note.Text)!=text_lines(data):
            raise ValueError('Displayed thread specification changed')
        if data['extent']!='through':
            obj,depth=_available_depth(document,page,view,data['depth_dimension'])
            if (getattr(note,'MCPThreadDepthDimension',None) is not obj or
                    depth['references']!=data['depth_references'] or
                    not math.isclose(depth['value'],data['available_depth_mm'],abs_tol=1.e-8) or
                    data['thread_depth_mm']>depth['value']+1.e-8):
                raise ValueError('Thread depth or its measured available-length binding changed')
        emit(dict(check='thread_specification_design_review',severity='warning',annotation=note.Name,
            message='Thread nominal size, pitch, class, lead and extent are explicit design intent. '
            'Review entry face, section, conventional thread linework, runout and governing thread standards. '
            'Inspected circles verify the selected population, not a modeled helix or thread tolerance.'))
        return dict(annotation=note.Name,view=view.Name,**population,
            nominal_diameter_mm=data['nominal_diameter_mm'],pitch_mm=data['pitch_mm'],
            tolerance_class=data['tolerance_class'],thread_kind=data['thread_kind'],
            handedness=data['handedness'],circle_role=data['circle_role'],extent=data['extent'],
            thread_depth_mm=data['thread_depth_mm'],available_depth_mm=data.get('available_depth_mm'),
            entry_face=data['entry_face'],specification_source=data['specification_source'],
            text=list(note.Text),source_feature_completeness_certified=False,
            thread_geometry_verified=False,thread_series_and_tolerance_tables_checked=False,
            conventional_thread_representation_created=False,
            quantity_scope='explicitly_selected_projected_circles',
            available_depth_axis_verified=data['extent']!='through',
            position_frame='absolute_sheet_mm',leader_created=False,leader_attachment_checked=False)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError):
        emit(dict(check='thread_callout_stale_or_invalid',severity='error',annotation=note.Name,
            message='Thread annotation, selected circle population, source link, depth or specification changed. '
            'Inspect the source and recreate the semantic thread callout before delivery.'))
        return None


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets,techdraw_dimensions as dims,techdraw_presets
    if command not in COMMANDS:
        raise ValueError('Unknown thread callout command')
    page=sheets._page(document,params.get('page_name'))
    dims.prepare(document,page,Gui)
    if command=='get_techdraw_thread_callout':
        note=_annotation(document,page,params.get('annotation_name'))
        if metadata(note) is None:
            raise ValueError('Choose a semantic thread callout')
        findings=[]
        result=check(document,page,note,findings.append)
        endview=None
        has_endview=bool(getattr(note,'MCPThreadEndviewJson',''))
        if has_endview:
            from . import techdraw_thread_endviews
            endview=techdraw_thread_endviews.check(document,page,note,findings.append)
        if result is not None:result['conventional_thread_endview_created']=endview is not None
        return dict(document=document.Name,page=page.Name,valid=result is not None and (not has_endview or endview is not None),
            callout=result,endview=endview,findings=findings)
    data=specification(params)
    view=dims._view(document,page,params.get('view_name'))
    if (getattr(view,'MCPProjectionKind',None) in ('isometric','axonometric') or
            getattr(view,'MCPViewPreset',None)=='isometric'):
        raise ValueError('Use a true-shape orthographic thread view')
    refs=params.get('references')
    if type(refs) is not list or not 1<=len(refs)<=MAX_MEMBERS:
        raise ValueError('Choose 1..64 inspected complete circles')
    rows=[]
    for ref in refs:
        name=dims._references(document,page,view,[ref],'Diameter')[0]
        try:view.getCosmeticEdgeBySelection(name)
        except ValueError:pass
        else:raise ValueError('Cosmetic circles cannot establish threaded features')
        rows.append(dims.reference(view,name))
    data.update(_population(rows,data))
    data.update(policy=POLICY,view=view.Name,frame=_frame(view),decimal_marker=',' if
        (techdraw_presets.profile_details(page) or {}).get('standard_family')=='din-iso' else '.')
    depth_obj=None
    if data['extent']!='through':
        depth_obj,depth=_available_depth(document,page,view,data['depth_dimension'])
        if data['thread_depth_mm']>depth['value']+1.e-8:
            raise ValueError('Specified thread depth/length exceeds the measured available depth/length')
        data.update(available_depth_mm=depth['value'],depth_references=depth['references'])
    name=sheets._name(document,params.get('name','ThreadCallout'))
    x=sheets._number(params.get('x_mm',20.),'Thread annotation X')
    y=sheets._number(params.get('y_mm',30.),'Thread annotation Y')
    size=dims._font_size(params.get('font_size_mm',3.5))
    with sheets._edit(document,'Create source-bound thread specification'):
        note=document.addObject('TechDraw::DrawViewAnnotation',name)
        note.Text=text_lines(data);note.TextSize=size
        note.addProperty('App::PropertyLink','MCPThreadSourceView','MCP Drawing')
        note.MCPThreadSourceView=view
        if depth_obj is not None:
            note.addProperty('App::PropertyLink','MCPThreadDepthDimension','MCP Drawing')
            note.MCPThreadDepthDimension=depth_obj
        note.addProperty('App::PropertyString','MCPThreadCalloutJson','MCP Drawing')
        note.MCPThreadCalloutJson=json.dumps(data,allow_nan=False)
        page.addView(note);note.X,note.Y=x,y
        document.recompute()
        findings=[]
        result=check(document,page,note,findings.append)
        if result is None:
            raise ValueError('Thread callout failed its source/specification checks')
    return dict(document=document.Name,page=page.Name,valid=True,callout=result,findings=findings)
