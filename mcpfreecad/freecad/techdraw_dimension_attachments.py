"""Measured-diameter continuation attachments for derived-axis drawing intent.

The native dimension supplies geometry and pose. Explicit source-linked GPS
symbols supply intent; this module establishes only their graphical association.
"""
import hashlib
import json
import math
import re

from . import techdraw_leaders as leaders

COMMANDS=frozenset({'get_techdraw_dimension_attachment_geometry',
    'create_techdraw_dimension_attachment','get_techdraw_dimension_attachment'})
POLICY='techdraw-measured-diameter-attachment-v1'
MAX_METADATA=65536


def _point(value):
    if (type(value) not in (list,tuple) or len(value)!=2 or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in value)):
        raise ValueError('Provide two finite sheet-mm coordinates')
    return [float(v) for v in value]


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def diameter_line(row,arrows,arc,scale,origin):
    """Normalize independently checked native diameter witnesses to sheet mm."""
    from .techdraw_hole_callouts import signature
    circle=signature(row)
    if type(scale) not in (int,float) or not math.isfinite(scale) or scale<=0:
        raise ValueError('Diameter parent scale is invalid')
    origin=_point(origin);center=circle['center_mm'];radius=circle['radius_mm']
    if len(arrows)!=2 or len(arc)!=6:
        raise ValueError('Native diameter arrow/arc geometry is unavailable')
    def vector(point):
        if len(point)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in point):
            raise ValueError('Native diameter geometry must be finite')
        return list(point)
    arrows=[vector(point) for point in arrows];arc=[vector(point) for point in arc]
    native_center=[arc[0][0]/scale,-arc[0][1]/scale,arc[0][2]/scale]
    native_radius=math.dist(arc[0],arc[1])/scale
    if math.dist(native_center,center)>1.e-6 or abs(native_radius-radius)>1.e-6:
        raise ValueError('Native arc witnesses disagree with the inspected measured circle')
    if (any(abs(point[2]-center[2])>1.e-6 or abs(math.dist(point,center)-radius)>1.e-6 for point in arrows) or
            math.dist([(arrows[0][i]+arrows[1][i])/2 for i in range(3)],center)>1.e-6):
        raise ValueError('Native arrows must be opposite points on the measured diameter')
    ends=[[origin[i]+point[i]*scale for i in (0,1)] for point in arrows]
    return dict(circle=circle,arrow_points_sheet_mm=ends,
        center_sheet_mm=[origin[i]+center[i]*scale for i in (0,1)],
        native_arrows=arrows,native_arc_points=arc)


def validate_format(value):
    if type(value) is not str or re.fullmatch(r'⌀%(?:\.[0-9])?f',value) is None:
        raise ValueError('Diameter attachment requires a genuine measured label such as ⌀%.1f without fixed text, prefixes or depth/quantity suffixes')


def owner_state(obj):
    if not hasattr(obj,'Owner'):return dict(exposed=False)
    owner=obj.Owner
    if owner is None:return dict(exposed=True,target=None)
    if not hasattr(owner,'Name') or getattr(owner,'Document',None) is not obj.Document:
        raise ValueError('Unsupported native drawing owner reference')
    return dict(exposed=True,target=owner.Name)


def attachment_state(obj):
    return dict(leaders.native_state(obj),owner=owner_state(obj))


def dimension_display(dimension):
    obj=dimension.ViewObject
    if obj is None or not bool(obj.Visibility) or not bool(getattr(dimension,'Visibility',True)):
        raise ValueError('The measured diameter must be visible on the printed drawing')
    result=dict(visible=True,document_visibility=bool(getattr(dimension,'Visibility',True)))
    for key in ('Color','LineColor','TextColor'):
        if hasattr(obj,key):
            value=list(getattr(obj,key))
            if len(value) not in (3,4) or any(not math.isfinite(v) for v in value):
                raise ValueError('Native dimension color is unavailable')
            if all(v>.95 for v in value[:3]):
                raise ValueError('A white diameter label/line cannot establish printed size association')
            result[key]=value
    for key in ('LineStyle','RenderingExtent'):
        if hasattr(obj,key):result[key]=str(getattr(obj,key))
    if result.get('RenderingExtent')!='Normal':
        raise ValueError('Diameter attachment currently requires Normal dimension rendering extent')
    return leaders.canonical(result)


def inspect(document,page,dimension):
    from . import techdraw_dimensions as dims
    from . import techdraw_native_units as units
    details=dims.dimension_details(dimension)
    units.require_presentation(details['native_unit_context'],'mm')
    if details['native_unit_context'].get('length_presentation_verified') is not True:
        raise ValueError('Native diameter mm presentation requires verified formatter evidence')
    formatted=details['native_formatted_value']
    if (formatted.get('available') is not True or type(formatted.get('text')) is not str or
            not formatted['text'].strip()):
        raise ValueError('Native diameter formatted-value readback is unavailable')
    if abs(float(dimension.Rotation))>1.e-10:
        raise ValueError('Diameter attachment requires zero dimension rotation')
    validate_format(details['format_spec'])
    if (details['type']!='Diameter' or details['measure_type']!='Projected' or
            details['dimension_role']!='controlling' or details['arbitrary'] or
            details['theoretical_exact'] or details['arbitrary_tolerances'] or details['style']!='ISO Oriented'):
        raise ValueError('Use a controlling measured projected diameter without value overrides')
    refs=list(dimension.References2D)
    if len(refs)!=1 or len(refs[0][1])!=1:
        raise ValueError('Choose a diameter of one complete inspected source circle')
    view=refs[0][0];dims._view(document,page,view.Name)
    if view.TypeId!='TechDraw::DrawViewPart' or abs(float(view.Rotation))>1.e-10:
        raise ValueError('Diameter attachments currently require an unrotated plain orthographic view')
    if owner_state(dimension).get('target') is not None or owner_state(view).get('target') is not None:
        raise ValueError('Additional owner transforms on measured dimensions/views are outside the verified coordinate scope')
    if not bool(view.ViewObject.Visibility):raise ValueError('The source diameter view must be visible')
    name=refs[0][1][0]
    try:view.getCosmeticEdgeBySelection(name)
    except ValueError:pass
    else:raise ValueError('A cosmetic circle cannot establish the measured feature of size')
    row=dims.reference(view,name);dims._verify_dimension_geometry(view,[name],details)
    if not math.isclose(details['value'],2*row.get('radius_mm',-1),abs_tol=1.e-6,rel_tol=1.e-8):
        raise ValueError('Measured diameter disagrees with its source circle')
    line=diameter_line(row,[list(p) for p in dimension.getArrowPositions()],
        [list(p) for p in dimension.getArcPoints()],float(view.Scale),[float(view.X),float(view.Y)])
    state=dict(name=dimension.Name,view=view.Name,references=details['references'],owner=owner_state(dimension),
        display=dimension_display(dimension),view_owner=owner_state(view),
        value_mm=details['value'],x_mm=float(dimension.X),y_mm=float(dimension.Y),
        rotation_deg=float(dimension.Rotation),view_frame=leaders.view_frame(view),
        style=details['style'],format_spec=details['format_spec'],font_size_mm=details['font_size_mm'],
        presentation=units.presentation_signature(details['native_unit_context']),
        native_formatted_value=formatted['text'],
        inverted=details['inverted'],line_width_mm=float(dimension.ViewObject.LineWidth),
        arrowsize_mm=float(dimension.ViewObject.Arrowsize),font=str(dimension.ViewObject.Font),
        flip_arrowheads=bool(dimension.ViewObject.FlipArrowheads),
        upper_tolerance=details['upper_tolerance'],
        lower_tolerance=details['lower_tolerance'],line=line)
    # Native geometry is a rendering cache; compare it geometrically on readback,
    # while pose, source refs and formatting remain explicit snapshot bindings.
    state=leaders.canonical(state)
    rays=[]
    for i,point in enumerate(line['arrow_points_sheet_mm']):
        other=line['arrow_points_sheet_mm'][1-i];length=math.dist(point,other)
        rays.append(dict(arrow_index=i,origin_mm=point,direction=[(point[j]-other[j])/length for j in (0,1)]))
    return view,dict(snapshot=state,reference_token=digest(dict(document=document.Name,page=page.Name,snapshot=state)),continuation_rays=rays,
        coordinate_system='sheet_mm_bottom_left',minimum_extension_mm=1.,maximum_extension_mm=100.,
        physical_tolerance_verified=False)


def attachment(line,point):
    """Require a point on one outward continuation, beyond the source contour."""
    point=_point(point)
    a,b=line['arrow_points_sheet_mm'];length=math.dist(a,b)
    if not math.isfinite(length) or length<=1.e-6:raise ValueError('Diameter line is degenerate')
    distance=abs((point[0]-a[0])*(b[1]-a[1])-(point[1]-a[1])*(b[0]-a[0]))/length
    if distance>1.e-6:raise ValueError('Attach on the continuation of the measured diameter line')
    parameter=sum((point[i]-a[i])*(b[i]-a[i]) for i in (0,1))/length**2
    index=0 if parameter<0 else 1
    extension=(-parameter if parameter<0 else parameter-1)*length
    if not 1.-1.e-6<=extension<=100.+1.e-6:
        raise ValueError('Attachment must extend 1..100 paper mm beyond a diameter arrow, outside the source circle')
    return dict(arrow_index=index,point_mm=point,extension_mm=extension,
        extension_start_mm=line['arrow_points_sheet_mm'][index])


def _target(document,page,target,dimension,view,endpoint=None):
    from . import techdraw_specifications as specs
    data=specs._validate(document,page,target)
    if (data['view']!=view.Name or data['source_face']['surface']!='Cylinder' or
            (data.get('size_dimension') or {}).get('name')!=dimension.Name):
        raise ValueError('Target must bind this measured cylinder diameter')
    _,layout=specs.symbol_svg(data)
    if data['kind']=='geometric_tolerance':
        if data['feature_scope']!='axis':raise ValueError('Use dimension-line attachment for derived-axis intent')
        center=layout['symbol_center_mm'];width=layout['width_mm']
        allowed=[[center[0]-width/2,center[1]],[center[0]+width/2,center[1]]]
        if endpoint is not None and not any(math.dist(endpoint,point)<1.e-6 for point in allowed):
            raise ValueError('Tolerance leader must meet a frame side midpoint')
        mode='derived_axis_tolerance'
    elif data['kind']=='datum':
        allowed=[data['layout']['attachment_point_mm']];mode='cylindrical_datum'
    else:raise ValueError('Unsupported dimension attachment target')
    return dict(name=target.Name,mode=mode,semantic_sha256=digest(data),connection_points_mm=allowed)


def _frame_approach(target,route):
    point=route[-1][:2];previous=route[-2][:2]
    try:index=next(i for i,allowed in enumerate(target['connection_points_mm']) if math.dist(point,allowed)<1.e-6)
    except StopIteration:raise ValueError('End the connector on a frame side midpoint')
    distance=(point[0]-previous[0])*(1. if index==0 else -1.)
    if abs(point[1]-previous[1])>1.e-6 or distance<3.-1.e-6:
        raise ValueError('Approach the unrotated frame from outside with a horizontal segment of at least 3 mm to avoid border overlap')


def _drawing_style(obj):
    return leaders.canonical(dict(line_width=float(obj.ViewObject.LineWidth),
        line_style=str(obj.ViewObject.LineStyle),color=list(obj.ViewObject.Color),
        visible=bool(obj.ViewObject.Visibility)))


def _make(App,view,points,start_symbol,paper_width):
    import TechDraw
    from .techdraw_specifications import _explicit_placement
    with _explicit_placement(App):
        obj=TechDraw.makeLeader(view,[App.Vector(p[0],p[1],0.) for p in points],
            leaders.SYMBOLS.index(start_symbol),leaders.SYMBOLS.index('None'))
    if obj is None:raise ValueError('Native dimension continuation/leader creation failed')
    obj.AutoHorizontal=False;obj.Scalable=False;obj.RotatesWithParent=True
    obj.X=(points[0][0]-float(view.X))/float(view.Scale)
    obj.Y=(points[0][1]-float(view.Y))/float(view.Scale)
    # Set style explicitly instead of trusting constructor/repaint defaults.
    # SVG proof checks the exported paper stroke independently of this model.
    obj.ViewObject.LineWidth=paper_width
    obj.ViewObject.LineStyle=1;obj.ViewObject.Color=(0.,0.,0.,1.)
    if not math.isclose(float(obj.ViewObject.LineWidth),paper_width,abs_tol=1.e-8):
        raise ValueError('Native leader cannot represent the required paper line width at this view scale')
    return obj


def check(document,page,extension,emit):
    from . import techdraw_dimensions as dims
    try:
        raw=getattr(extension,'MCPDimensionAttachmentJson','')
        if not raw:return None
        if type(raw) is not str or len(raw)>MAX_METADATA:raise ValueError('Attachment metadata exceeds limit')
        data=json.loads(raw)
        if data.get('policy')!=POLICY:raise ValueError('Unsupported attachment policy')
        dimension=dims._dimension(document,page,data['dimension'])
        view,current=inspect(document,page,dimension)
        if current['snapshot']!=data['dimension_snapshot'] or extension.MCPAttachmentDimension is not dimension:
            raise ValueError('Measured size dimension, pose or formatting changed')
        target=document.getObject(data['target']['name'])
        if extension.MCPAttachmentTarget is not target:raise ValueError('Native attachment target link changed')
        if _target(document,page,target,dimension,view)!=data['target']:
            raise ValueError('Derived-axis target changed')
        bound=attachment(current['snapshot']['line'],data['attachment']['point_mm'])
        if leaders.canonical(bound)!=data['attachment']:raise ValueError('Continuation geometry changed')
        objects=[extension]
        connector=extension.MCPAttachmentConnector
        if data['target']['mode']=='derived_axis_tolerance':
            if connector is None:raise ValueError('Tolerance connector is missing')
            objects.append(connector)
            _target(document,page,target,dimension,view,data['routes'][1][-1][:2])
            _frame_approach(data['target'],data['routes'][1])
        elif connector is not None or math.dist(bound['point_mm'],data['target']['connection_points_mm'][0])>1.e-6:
            raise ValueError('Datum triangle must terminate on the checked dimension-line continuation')
        if any(len(values)!=len(objects) for values in (data['routes'],data['native_states'],data['drawing_styles'])):
            raise ValueError('Attachment route/state count changed')
        members={item.Name for item in page.getAllViews()}
        if len(members)>4096:raise ValueError('Attachment page membership budget exceeded')
        for obj,route,state,style in zip(objects,data['routes'],data['native_states'],data['drawing_styles']):
            if (obj.Name not in members or obj.TypeId!='TechDraw::DrawLeaderLine' or obj.LeaderParent is not view or
                    attachment_state(obj)!=state or _drawing_style(obj)!=style or
                    any(math.dist(a,b)>1.e-6 for a,b in zip(leaders.native_route(obj,view),route)) or
                    len(leaders.native_route(obj,view))!=len(route)):
                raise ValueError('Native attachment route or leader state changed')
        return dict(name=extension.Name,dimension=dimension.Name,target=target.Name,
            mode=data['target']['mode'],attachment=bound,dimension_snapshot=current['snapshot'],
            connector_name=None if connector is None else connector.Name,
            native_continuation_verified=True,axis_attachment_convention_verified=True,
            measured_diameter_line_association_verified=True,source_face_to_projection_correspondence_verified=False,
            physical_tolerance_verified=False,standards_conformance_certified=False)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,IndexError,OverflowError) as error:
        emit(dict(check='dimension_attachment_stale_or_invalid',severity='error',attachment=extension.Name,
            reason=str(error)[:256],message='Measured size, dimension pose, target or native continuation changed; inspect and recreate the attachment.'))
        return None


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets,techdraw_dimensions as dims
    if command not in COMMANDS:raise ValueError('Unknown dimension attachment command')
    page=sheets._page(document,params.get('page_name'));dims.prepare(document,page,Gui)
    if command=='get_techdraw_dimension_attachment':
        obj=sheets._existing_view(document,page,params.get('attachment_name'))
        if not getattr(obj,'MCPDimensionAttachmentJson',''):raise ValueError('Choose a managed dimension attachment')
        findings=[];result=check(document,page,obj,findings.append)
        return dict(document=document.Name,page=page.Name,valid=result is not None,attachment=result,findings=findings)
    dimension=dims._dimension(document,page,params.get('dimension_name'));view,current=inspect(document,page,dimension)
    if command=='get_techdraw_dimension_attachment_geometry':
        return dict(document=document.Name,page=page.Name,dimension=dimension.Name,**current)
    if params.get('reference_token')!=current['reference_token']:
        raise ValueError('Dimension changed; inspect its current attachment geometry again')
    bound=attachment(current['snapshot']['line'],params.get('attachment_mm'))
    target=sheets._existing_view(document,page,params.get('target_name'))
    target_data=_target(document,page,target,dimension,view)
    waypoints=params.get('waypoints_mm')
    width,height=float(page.Template.Width),float(page.Template.Height)
    extension_route=leaders.route([*bound['extension_start_mm'],0.],[bound['point_mm']],width,height)
    connector_route=None
    if target_data['mode']=='derived_axis_tolerance':
        if not waypoints:raise ValueError('Provide the tolerance leader waypoints ending on a frame side midpoint')
        connector_route=leaders.route([*bound['point_mm'],0.],waypoints,width,height)
        _target(document,page,target,dimension,view,connector_route[-1][:2])
        _frame_approach(target_data,connector_route)
    elif waypoints is not None or math.dist(bound['point_mm'],target_data['connection_points_mm'][0])>1.e-6:
        raise ValueError('Datum triangle tip must equal the requested continuation point; datum attachment needs no extra leader')
    if any(getattr(obj,'MCPAttachmentTarget',None) is target for obj in page.getAllViews()):
        raise ValueError('Target already has a managed dimension attachment')
    name=sheets._name(document,params.get('name','DimensionAttachment'))
    if any(obj.Label==name for obj in document.Objects):raise ValueError('Attachment label already exists')
    with sheets._edit(document,'Attach derived feature to measured diameter continuation'):
        extension=_make(App,view,extension_route,'None',current['snapshot']['line_width_mm']);extension.Label=name
        connector=None;routes=[extension_route]
        if connector_route:
            connector=_make(App,view,connector_route,'Filled Arrow',current['snapshot']['line_width_mm']);routes.append(connector_route)
        extension.addProperty('App::PropertyLink','MCPAttachmentDimension','MCP Drawing');extension.MCPAttachmentDimension=dimension
        extension.addProperty('App::PropertyLink','MCPAttachmentTarget','MCP Drawing');extension.MCPAttachmentTarget=target
        extension.addProperty('App::PropertyLink','MCPAttachmentConnector','MCP Drawing');extension.MCPAttachmentConnector=connector
        extension.addProperty('App::PropertyString','MCPDimensionAttachmentJson','MCP Drawing')
        dims.prepare(document,page,Gui)
        extension.MCPDimensionAttachmentJson=json.dumps(dict(policy=POLICY,dimension=dimension.Name,
            dimension_snapshot=current['snapshot'],attachment=leaders.canonical(bound),target=target_data,
            routes=routes,native_states=[attachment_state(obj) for obj in ([extension,connector] if connector else [extension])],
            drawing_styles=[_drawing_style(obj) for obj in ([extension,connector] if connector else [extension])]),allow_nan=False)
        findings=[];result=check(document,page,extension,findings.append)
        if result is None:raise ValueError('Native dimension attachment failed validation: '+str(findings))
    return dict(document=document.Name,page=page.Name,valid=True,attachment=result,findings=findings)
