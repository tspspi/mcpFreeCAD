"""Inspected source anchors and native TechDraw leader lines.

Leader routes are validated snapshots. Editing the view transform, source,
route or associated annotation requires a fresh inspection and route review.
"""
import json
import math

COMMANDS = frozenset({'create_techdraw_leader', 'get_techdraw_leader'})
SYMBOLS = ('Filled Arrow','Open Arrow','Tick','Dot','Open Circle','Fork','Filled Triangle','None')
POLICY = 'techdraw-inspected-leader-v1'
MAX_METADATA = 32768


def canonical(value):
    if type(value) is float:
        if not math.isfinite(value):raise ValueError('Nonfinite leader reference data')
        return round(value,9)
    if type(value) is list or type(value) is tuple:
        return [canonical(item) for item in value]
    if type(value) is dict:
        return {key:canonical(item) for key,item in value.items()}
    return value


def view_frame(view):
    return canonical(dict(sources=[obj.Name for obj in view.Source],direction=list(view.Direction),
        x_direction=list(view.XDirection),rotation=float(view.Rotation),scale=float(view.Scale),
        x_mm=float(view.X),y_mm=float(view.Y)))


def native_state(leader):
    return canonical(dict(x_mm=float(leader.X),y_mm=float(leader.Y),rotation=float(leader.Rotation),
        scale=float(leader.Scale),scale_type=str(leader.ScaleType),scalable=bool(leader.Scalable),
        rotates_with_parent=bool(leader.RotatesWithParent),auto_horizontal=bool(leader.AutoHorizontal),
        start_symbol=str(leader.StartSymbol),end_symbol=str(leader.EndSymbol),
        waypoints=[list(point) for point in leader.WayPoints]))


def require_printed_line(leader, view):
    """Refuse invisible linework even when its geometry snapshot still agrees."""
    for obj in (leader, view):
        provider=getattr(obj,'ViewObject',None)
        if provider is None or not bool(provider.Visibility) or not bool(getattr(obj,'Visibility',True)):
            raise ValueError('The leader and its source view must be visible on the printed drawing')
    provider=leader.ViewObject
    width=float(provider.LineWidth)
    if not math.isfinite(width) or width<=0:
        raise ValueError('Printed leader line width must be positive and finite')
    color=list(provider.Color)
    if len(color) not in (3,4) or any(not math.isfinite(value) for value in color):
        raise ValueError('Native leader color is unavailable')
    if all(value>.95 for value in color[:3]) or (len(color)==4 and color[3]<=0):
        raise ValueError('A white or transparent leader cannot establish printed association')


def native_origin(point,rotation_deg):
    angle=math.radians(rotation_deg);cosine,sine=math.cos(angle),math.sin(angle)
    return [point[0]*cosine+point[1]*sine,-point[0]*sine+point[1]*cosine]


def native_route(leader,view):
    """Reconstruct the native rendered centre line in printed sheet mm.

    Leader X/Y are unscaled/unrotated view offsets. Native waypoints are
    inverted-Y canonical deltas; Scalable controls only those deltas.
    """
    angle=math.radians(float(view.Rotation));cosine,sine=math.cos(angle),math.sin(angle)
    def rotated(x,y):return [cosine*x-sine*y,sine*x+cosine*y]
    offset=rotated(float(leader.X),float(leader.Y))
    origin=[float(view.X)+float(view.Scale)*offset[0],float(view.Y)+float(view.Scale)*offset[1]]
    scale=float(view.Scale) if leader.Scalable else 1.
    result=[]
    for point in leader.WayPoints:
        delta=[float(point[0])*scale,-float(point[1])*scale]
        if leader.RotatesWithParent:delta=rotated(*delta)
        result.append([origin[0]+delta[0],origin[1]+delta[1],0.])
    return result


def route(anchor, waypoints, width, height):
    if type(waypoints) is not list or not 1 <= len(waypoints) <= 15:
        raise ValueError('Provide 1..15 leader waypoints after the source anchor')
    points = [anchor]
    for point in waypoints:
        if (type(point) not in (list,tuple) or len(point) != 2 or
                any(type(v) not in (int,float) or not math.isfinite(v) for v in point)):
            raise ValueError('Leader waypoints require two finite sheet-mm coordinates')
        points.append([float(point[0]),float(point[1]),0.])
    for index, point in enumerate(points):
        if not 0 <= point[0] <= width or not 0 <= point[1] <= height:
            raise ValueError('Every leader point must fit inside the drawing sheet')
        if index and math.dist(point,points[index-1]) <= 1e-6:
            raise ValueError('Adjacent leader points must be distinct')
    return points


def _anchor(view, row, requested, App):
    from . import techdraw as sheets
    if requested is None and row['kind']=='vertex':
        point=list(row['point_mm'])
    else:
        if (type(requested) not in (list,tuple) or len(requested)!=2 or
                any(type(v) not in (int,float) or not math.isfinite(v) for v in requested)):
            raise ValueError('Supply anchor_mm=[x,y] from the inspected projected selection')
        point=[float(requested[0]),float(requested[1]),0.]
    if row['kind']=='vertex':
        if math.dist(point,row['point_mm']) > 1e-6:
            raise ValueError('Leader anchor must coincide with the inspected vertex')
    else:
        import Part
        edge=view.getEdgeBySelection(row['name'])
        distance=edge.distToShape(Part.Vertex(App.Vector(*point)))[0]
        if not math.isfinite(distance) or distance > 1e-6:
            raise ValueError('Leader anchor must lie on the inspected projected edge')
    return point


def _target_binding(target,view,row,endpoint):
    """Check semantic source identity and a known frame connection point."""
    if getattr(target,'MCPSpecificationJson',''):
        from . import techdraw_specifications as specifications
        data=specifications.metadata(target)
        if data['kind']!='geometric_tolerance':
            raise ValueError('A datum identifier already carries its own triangle/connection')
        if data['feature_scope']=='axis':
            raise ValueError('Use a checked measured-diameter dimension attachment for a derived-axis tolerance')
        if data['view']!=view.Name or data['projected_reference']['name']!=row['name']:
            raise ValueError('The leader must identify the tolerance frame\'s selected source feature')
        _,layout=specifications.symbol_svg(data)
        center=layout['symbol_center_mm'];width=layout['width_mm']
        sides=([center[0]-width/2,center[1]],[center[0]+width/2,center[1]])
        if not any(math.dist(endpoint[:2],point)<=1e-6 for point in sides):
            raise ValueError('The tolerance leader must meet a frame side midpoint')
        return dict(kind='geometrical_tolerance_frame',connection_geometry_verified=True,
            attachment_mm=canonical(endpoint[:2]))
    if getattr(target,'MCPThreadCalloutJson',''):
        from . import techdraw_thread_callouts as threads
        data=threads.metadata(target)
        if data['view']!=view.Name or row['name'] not in {member['name'] for member in data['members']}:
            raise ValueError('The thread leader must identify a member of its selected feature population')
        return dict(kind='thread_annotation',connection_geometry_verified=False)
    return dict(kind='annotation',connection_geometry_verified=False)


def check(document,page,leader,emit):
    from . import techdraw_dimensions as dims, techdraw as sheets
    try:
        raw=getattr(leader,'MCPLeaderJson','')
        if not raw:return None
        if type(raw) is not str or len(raw)>MAX_METADATA:
            raise ValueError('Leader metadata exceeds its limit')
        data=json.loads(raw)
        if type(data) is not dict or data.get('policy')!=POLICY:
            raise ValueError('Unsupported leader metadata')
        view=dims._view(document,page,data['view'])
        row=dims.reference(view,data['reference'])
        require_printed_line(leader,view)
        if leader.TypeId!='TechDraw::DrawLeaderLine' or leader.LeaderParent is None or leader.LeaderParent.Name!=view.Name:
            raise ValueError('Native leader type/parent changed')
        if canonical(row)!=data['geometry']:raise ValueError('Leader source geometry changed')
        if view_frame(view)!=data['view_frame']:raise ValueError('Leader view transform changed')
        current_state=native_state(leader)
        if current_state!=data['native_state']:
            changed=[key for key in current_state if current_state[key]!=data['native_state'].get(key)]
            raise ValueError('Native leader state changed: '+', '.join(changed))
        actual_route=native_route(leader,view)
        if len(actual_route)!=len(data['waypoints_mm']) or any(math.dist(a,b)>1e-6 for a,b in zip(actual_route,data['waypoints_mm'])):
            raise ValueError('Native leader rendering does not match the requested sheet route')
        target_data=data.get('target')
        if target_data is not None:
            target=sheets._existing_view(document,page,target_data['name'])
            linked=getattr(leader,'MCPLeaderTarget',None)
            if (linked is None or linked.Name!=target.Name or
                    canonical([float(target.X),float(target.Y)])!=target_data['position_mm'] or
                    _target_binding(target,view,row,data['waypoints_mm'][-1])!=target_data['connection']):
                raise ValueError('Associated drawing annotation changed')
        return dict(name=leader.Name,label=leader.Label,view=view.Name,reference=data['reference'],
            anchor_mm=data['anchor_mm'],waypoints_mm=data['waypoints_mm'],
            coordinate_system='sheet_mm_bottom_left',target=None if target_data is None else target_data['name'],
            target_connection_geometry_verified=False if target_data is None else target_data['connection']['connection_geometry_verified'],
            native_route_verified=True,
            associativity='validated_snapshot',native_state=data['native_state'])
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError) as exc:
        emit(dict(check='leader_stale_or_invalid',severity='error',leader=leader.Name,
            reason=str(exc)[:256],
            message='Leader source, view transform, route, target or metadata changed. '
            'Inspect its feature and annotation, then regenerate the leader before delivery.'))
        return None


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets, techdraw_dimensions as dims
    if command not in COMMANDS:raise ValueError('Unknown drawing leader command')
    page=sheets._page(document,params.get('page_name'))
    dims.prepare(document,page,Gui)
    if command=='get_techdraw_leader':
        leader=sheets._existing_view(document,page,params.get('leader_name'))
        if leader.TypeId!='TechDraw::DrawLeaderLine' or not getattr(leader,'MCPLeaderJson',''):
            raise ValueError('Choose an inspected source-linked leader on this page')
        findings=[];result=check(document,page,leader,findings.append)
        return dict(document=document.Name,page=page.Name,valid=result is not None,leader=result,findings=findings)
    view=dims._view(document,page,params.get('view_name'))
    ref=params.get('reference')
    if type(ref) is not dict or set(ref)!={'name','reference_token'}:
        raise ValueError('Leader reference requires an inspected name and reference_token')
    row=dims.reference(view,ref['name'])
    if ref['reference_token']!=dims.token(document,page,view,row):
        raise ValueError('Projected geometry changed; inspect it again before adding a leader')
    point=_anchor(view,row,params.get('anchor_mm'),App)
    anchor=[float(view.X)+point[0]*float(view.Scale),float(view.Y)+point[1]*float(view.Scale),0.]
    points=route(anchor,params.get('waypoints_mm'),float(page.Template.Width),float(page.Template.Height))
    name=sheets._name(document,params.get('name','DrawingLeader'))
    if any(obj.Label==name for obj in document.Objects):
        raise ValueError('Leader label already exists')
    symbol=params.get('start_symbol','Filled Arrow')
    if symbol not in SYMBOLS:raise ValueError('Choose a supported leader start symbol')
    target=None
    if params.get('target_name') is not None:
        target=sheets._existing_view(document,page,params['target_name'])
        if target.TypeId not in ('TechDraw::DrawViewAnnotation','TechDraw::DrawViewSymbol','TechDraw::DrawRichAnno'):
            raise ValueError('Leader target must be an existing annotation or symbol on this page')
        connection=_target_binding(target,view,row,points[-1])
    import TechDraw
    if not hasattr(TechDraw,'makeLeader'):
        raise RuntimeError('The target TechDraw does not support native leader creation')
    from .techdraw_specifications import _explicit_placement
    with _explicit_placement(App),sheets._edit(document,'Create inspected TechDraw leader'):
        leader=TechDraw.makeLeader(view,[App.Vector(*p) for p in points],SYMBOLS.index(symbol),SYMBOLS.index('None'))
        if leader is None:raise ValueError('FreeCAD did not create a native leader')
        leader.Label=name
        leader.AutoHorizontal=False
        leader.Scalable=False
        leader.RotatesWithParent=True
        leader.X,leader.Y=native_origin(point,float(view.Rotation))
        leader.addProperty('App::PropertyString','MCPLeaderJson','MCP Drawing')
        leader.addProperty('App::PropertyLink','MCPLeaderTarget','MCP Drawing')
        leader.MCPLeaderTarget=target
        dims.prepare(document,page,Gui)
        data=dict(policy=POLICY,view=view.Name,reference=row['name'],geometry=canonical(row),
            anchor_mm=point,waypoints_mm=points,view_frame=view_frame(view),native_state=native_state(leader),
            target=None if target is None else dict(name=target.Name,position_mm=canonical([float(target.X),float(target.Y)]),connection=connection))
        leader.MCPLeaderJson=json.dumps(data,allow_nan=False)
        document.recompute()
        findings=[];result=check(document,page,leader,findings.append)
        if result is None:raise ValueError('Native leader failed its source/route checks: '+findings[0].get('reason','unresolved'))
    return dict(document=document.Name,page=page.Name,leader=result,findings=findings)
