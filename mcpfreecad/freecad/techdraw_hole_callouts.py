"""Measured hole sizes and inspected repetition, with explicit design intent.

A circular projection establishes a diameter and centre. It does not establish
through termination, a thread specification or the orientation of a depth.
Those requirements remain explicit in the returned evidence and checker.
"""
import json
import math

MAX_HOLES = 64
MAX_METADATA = 65536
POLICY = 'techdraw-hole-callout-v1'
COMMANDS = frozenset({'create_techdraw_hole_callout', 'get_techdraw_hole_callout'})


def signature(row):
    if row.get('curve') != 'Circle':
        raise ValueError('Hole callouts require inspected circular edges')
    radius = row.get('radius_mm')
    center = row.get('center_mm')
    if (type(radius) not in (int,float) or not math.isfinite(radius) or radius <= 0 or
            type(center) not in (list,tuple) or len(center) != 3 or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in center)):
        raise ValueError('Hole circle geometry must be finite and nondegenerate')
    span = row.get('parameters')
    if (type(span) not in (list,tuple) or len(span) != 2 or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in span) or
            not math.isclose(abs(span[1]-span[0]), 2*math.pi, abs_tol=1e-6)):
        raise ValueError('Choose complete circles; an arc does not identify a hole')
    return dict(name=row['name'], center_mm=[round(v,9) for v in center], radius_mm=round(radius,9))


def analyze(rows):
    if type(rows) is not list or not 1 <= len(rows) <= MAX_HOLES:
        raise ValueError('Choose 1..64 inspected hole circles')
    members = [signature(row) for row in rows]
    if len({member['name'] for member in members}) != len(members):
        raise ValueError('Hole references must be distinct')
    radius = members[0]['radius_mm']
    for i, member in enumerate(members):
        if not math.isclose(member['radius_mm'], radius, abs_tol=1e-6, rel_tol=1e-8):
            raise ValueError('A repeated-hole callout requires equal measured diameters')
        if any(math.dist(member['center_mm'],other['center_mm']) <= 1e-6 for other in members[:i]):
            raise ValueError('Coincident circles cannot establish distinct holes')
    return dict(members=members, quantity=len(members), diameter_mm=2*radius)


def metadata(dimension):
    raw = getattr(dimension, 'MCPHoleCalloutJson', '')
    if not raw:
        return None
    if type(raw) is not str or len(raw) > MAX_METADATA:
        raise ValueError('Hole callout metadata exceeds its limit')
    data = json.loads(raw)
    if (type(data) is not dict or data.get('policy') != POLICY or
            type(data.get('members')) is not list or not 1 <= len(data['members']) <= MAX_HOLES):
        raise ValueError('Unsupported hole callout metadata')
    if data.get('termination') not in ('unspecified','through','blind'):
        raise ValueError('Invalid hole termination metadata')
    return data


def format_spec(data, precision):
    prefix = str(data['quantity']) + '× ' if data['quantity'] > 1 else ''
    result = prefix + '⌀%.' + str(precision) + 'f'
    if data['termination'] == 'through':
        result += ' THRU'
    elif data['termination'] == 'blind':
        depth = format(data['depth_mm'], '.'+str(precision)+'f')
        if data['decimal_marker'] == ',':
            depth = depth.replace('.', ',')
        result += ' ↧' + depth
    return result


def _depth(document, page, name):
    from . import techdraw_dimensions as dims
    dimension = dims._dimension(document, page, name)
    data = dims.dimension_details(dimension)
    if (data['type'] not in ('Distance','DistanceX','DistanceY') or
            data['value_unit'] != 'mm' or data['arbitrary'] or
            not math.isfinite(data['value']) or data['value'] <= 0):
        raise ValueError('Depth must reference a positive measured linear dimension on this page')
    return dimension, data


def _axial_depth(document,page,view,name):
    from .techdraw_depth_bindings import axial_depth
    return axial_depth(document,page,view,name)


def check(document, page, dimension, emit):
    """Recheck the selected population, measured depth and actual formatter."""
    from . import techdraw_dimensions as dims
    try:
        data = metadata(dimension)
        if data is None:
            return None
        view = dims._view(document, page, data['view'])
        rows = [dims.reference(view, member['name']) for member in data['members']]
        current = analyze(rows)
        if current != {key:data[key] for key in ('members','quantity','diameter_mm')}:
            raise ValueError('Selected hole population changed')
        details = dims.dimension_details(dimension)
        if (details['type'] != 'Diameter' or details['arbitrary'] or
                details['dimension_role'] != 'controlling' or
                details['references'] != [dict(view=view.Name,names=[data['members'][0]['name']])] or
                not math.isclose(details['value'],current['diameter_mm'],abs_tol=1e-6)):
            raise ValueError('Callout no longer measures its selected hole')
        if data['termination'] == 'blind':
            depth_obj, depth = _axial_depth(document, page, view, data['depth_dimension'])
            if (not math.isclose(depth['value'],data['depth_mm'],abs_tol=1e-8) or
                    depth['references'] != data['depth_references']):
                raise ValueError('Depth dimension changed; regenerate the callout')
        if details['format_spec'] != format_spec(data,data['precision']):
            raise ValueError('Callout text no longer agrees with its measured specification')
        if data['termination'] != 'unspecified':
            emit(dict(check='hole_termination_design_review',severity='warning',dimension=dimension.Name,
                message='Hole termination and depth direction come from the stated design intent. '
                'Verify the section, entry face and source solid; projected circles do not establish termination.'))
        return dict(dimension=dimension.Name,view=view.Name,**current,
            termination=data['termination'],depth_mm=data.get('depth_mm'),
            specification_source=data['specification_source'],
            quantity_scope='explicitly_selected_projected_circles',
            source_feature_completeness_certified=False,termination_geometry_verified=False,
            depth_axis_verified=data['termination']=='blind')
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError):
        emit(dict(check='hole_callout_stale_or_invalid',severity='error',dimension=dimension.Name,
            message='Hole callout references, depth, metadata or displayed specification changed. '
            'Inspect the source geometry and regenerate this callout before delivery.'))
        return None


def execute(command, params, App, Gui, document):
    from . import techdraw as sheets, techdraw_dimensions as dims, techdraw_presets
    page = sheets._page(document, params.get('page_name'))
    dims.prepare(document,page,Gui)
    if command == 'get_techdraw_hole_callout':
        obj = dims._dimension(document,page,params.get('dimension_name'))
        if metadata(obj) is None:
            raise ValueError('Choose a semantic hole callout on this page')
        findings = []
        result = check(document,page,obj,findings.append)
        return dict(document=document.Name,page=page.Name,callout=result,findings=findings,
            valid=result is not None,dimension=dims.dimension_details(obj,App=App))
    view = dims._view(document,page,params.get('view_name'))
    if (getattr(view,'MCPProjectionKind',None) in ('isometric','axonometric') or
            getattr(view,'MCPViewPreset',None) == 'isometric'):
        raise ValueError('Use a true-shape orthographic view for a hole diameter')
    refs = params.get('references')
    if type(refs) is not list or not 1 <= len(refs) <= MAX_HOLES:
        raise ValueError('Choose 1..64 inspected hole circles')
    rows = []
    for ref in refs:
        names = dims._references(document,page,view,[ref],'Diameter')
        try:
            view.getCosmeticEdgeBySelection(names[0])
        except ValueError:
            pass
        else:
            raise ValueError('Cosmetic circles cannot establish hole sizes')
        rows.append(dims.reference(view,names[0]))
    data = analyze(rows)
    name = sheets._name(document,params.get('name','HoleCallout'))
    termination = params.get('termination','unspecified')
    if termination not in ('unspecified','through','blind'):
        raise ValueError('Choose unspecified, through or blind termination')
    source = params.get('specification_source','')
    if type(source) is not str or len(source) > 1024 or (termination != 'unspecified' and not source.strip()):
        raise ValueError('Identify the design requirement or section establishing the hole termination')
    precision = params.get('precision',2)
    if type(precision) is not int or not 0 <= precision <= 6:
        raise ValueError('Dimension precision must be 0..6')
    depth_name = params.get('depth_dimension_name')
    if (termination == 'blind') != (depth_name is not None):
        raise ValueError('Blind holes require a measured depth dimension; other terminations omit it')
    data.update(policy=POLICY,view=view.Name,termination=termination,specification_source=source,
        precision=precision,decimal_marker=',' if (techdraw_presets.profile_details(page) or {}).get('standard_family')=='din-iso' else '.')
    if depth_name is not None:
        depth_obj, depth = _axial_depth(document,page,view,depth_name)
        data.update(depth_dimension=depth_name,depth_mm=depth['value'],depth_references=depth['references'])
    style = params.get('style','ISO Oriented')
    if style not in dims.STYLES:
        raise ValueError('Choose a FreeCAD ISO/ASME dimension style')
    x=sheets._number(params.get('x_mm',25.),'callout X')
    y=sheets._number(params.get('y_mm',25.),'callout Y')
    font = dims._font_size(params.get('font_size_mm',3.5))
    allow_unverified=dims._creation_presentation(App,params,'mm')
    with sheets._edit(document,'Create measured hole callout'):
        dimension=document.addObject('TechDraw::DrawViewDimension',name)
        dimension.Type='Diameter';dimension.MeasureType='Projected'
        dims._declare_presentation(dimension,'mm')
        dimension.References2D=[(view,[rows[0]['name']])]
        dimension.Arbitrary=False;dimension.ArbitraryTolerances=False
        dimension.EqualTolerance=False
        dims._apply_role(dimension,'controlling')
        dimension.FormatSpec=format_spec(data,precision)
        dimension.addProperty('App::PropertyString','MCPHoleCalloutJson','MCP Drawing')
        dimension.MCPHoleCalloutJson=json.dumps(data,allow_nan=False)
        dimension.ViewObject.StandardAndStyle=style
        if font is not None:dimension.ViewObject.Fontsize=font
        page.addView(dimension);dimension.X,dimension.Y=x,y
        document.recompute()
        details=dims.dimension_details(dimension,App=App)
        dims.native_units.require_presentation(details['native_unit_context'],'mm',allow_unverified=allow_unverified)
        dims._verify_dimension_geometry(view,[rows[0]['name']],details)
        findings=[]
        result=check(document,page,dimension,findings.append)
        if result is None:
            raise ValueError('FreeCAD hole callout failed its reference/measurement checks')
    return dict(document=document.Name,page=page.Name,callout=result,findings=findings,
        dimension=dims.dimension_details(dimension,App=App))
