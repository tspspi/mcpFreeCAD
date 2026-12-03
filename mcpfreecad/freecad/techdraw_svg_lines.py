"""Bounded SVG stroke/estimated-text review with affine curve geometry.

Ellipse/arc centre lines are tested analytically. Bézier curves use convex-hull
subdivision: a rejected hull excludes an intersection, a curve-point witness
establishes one, and exhausted work is reported as unresolved. No glyph-outline
or stroke-width certification follows from these estimated text rectangles.
"""
import math
import re

_NUMBER=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
_TOKEN=re.compile('[MmLlHhVvCcSsQqTtAaZz]|'+_NUMBER)
MAX_SEGMENTS=4096
MAX_TESTS=65536
MAX_PATH_TOKENS=32768
MAX_CURVE_NODES=65536
MAX_CURVE_DEPTH=24
_EPSILON=1e-12
_TAU=2*math.pi
_COMMANDS=frozenset('MmLlHhVvCcSsQqTtAaZz')


def _finite(values):
    result=tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in result):
        raise ValueError('Nonfinite stroke geometry')
    return result


def _tokens(raw):
    tokens=[];end=0
    for match in _TOKEN.finditer(raw):
        if raw[end:match.start()].strip(' ,\t\r\n'):
            raise ValueError('Unsupported path syntax')
        tokens.append(match.group());end=match.end()
        if len(tokens)>MAX_PATH_TOKENS:
            raise OverflowError('Path token limit')
    if raw[end:].strip(' ,\t\r\n'):
        raise ValueError('Unsupported path syntax')
    return tokens


def _ellipse(center,axes,start=0.,sweep=_TAU):
    values=_finite((*center,*axes[0],*axes[1],start,sweep))
    return dict(kind='ellipse',center=values[:2],axes=(values[2:4],values[4:6]),
        start_angle=values[6],sweep_angle=values[7])


def _arc(first,last,rx,ry,rotation,large,sweep):
    """SVG endpoint-to-centre conversion, W3C SVG implementation notes B.2.

    Zero radii are handled as straight segments by the caller. Equal endpoints
    omit the arc. Negative arc radii use their absolute values as SVG specifies.
    """
    if first==last:
        return None
    rx,ry=abs(rx),abs(ry)
    angle=math.radians(rotation%360.)
    cosine,sine=math.cos(angle),math.sin(angle)
    dx,dy=first[0]/2-last[0]/2,first[1]/2-last[1]/2
    x,y=cosine*dx+sine*dy,-sine*dx+cosine*dy
    scale=math.hypot(x/rx,y/ry)
    if not math.isfinite(scale) or scale==0:
        raise ValueError('Arc conversion is numerically unresolved')
    if scale>1:
        rx*=scale;ry*=scale
    nx,ny=x/rx,y/ry
    square=nx*nx+ny*ny
    if square==0:
        raise ValueError('Arc conversion is numerically unresolved')
    factor=math.sqrt(max(0.,(1-square)/square))*(-1 if large==sweep else 1)
    cx,cy=factor*rx*ny,-factor*ry*nx
    center=(cosine*cx-sine*cy+first[0]/2+last[0]/2,
        sine*cx+cosine*cy+first[1]/2+last[1]/2)
    u=((x-cx)/rx,(y-cy)/ry);v=((-x-cx)/rx,(-y-cy)/ry)
    start=math.atan2(u[1],u[0])
    delta=math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1])
    if sweep and delta<0:delta+=_TAU
    elif not sweep and delta>0:delta-=_TAU
    return _ellipse(center,((rx*cosine,rx*sine),(-ry*sine,ry*cosine)),start,delta)


def _path(raw,style):
    tokens=_tokens(raw)
    if not tokens:return [],[]
    if tokens[0] not in ('M','m'):
        raise ValueError('A path must start with moveto')
    i=0;command=None;p=(0.,0.);start=p;previous=None;control=None
    straight=[];curves=[]

    def numbers(count):
        nonlocal i
        values=_finite(tokens[i:i+count])
        if len(values)!=count:raise ValueError('Incomplete path command')
        i+=count
        return values

    def flag():
        nonlocal i
        if i>=len(tokens) or tokens[i][:1] not in ('0','1'):
            raise ValueError('Arc flags must be 0 or 1')
        result=tokens[i][0]=='1'
        tokens[i]=tokens[i][1:]
        if not tokens[i]:i+=1
        return result

    while i<len(tokens):
        if tokens[i] in _COMMANDS:
            command=tokens[i];i+=1
        if command is None:raise ValueError('Missing path command')
        op=command.upper();relative=command.islower()
        if op=='Z':
            straight.append((p,start));p=start;command=None;previous='Z';control=None
            if len(straight)+len(curves)>MAX_SEGMENTS:
                raise OverflowError('Stroke primitive limit')
            continue
        def point(x,y):
            return _finite((x+(p[0] if relative else 0.),y+(p[1] if relative else 0.)))
        if op in ('M','L'):
            q=point(*numbers(2))
            if op=='M':start=q;command='l' if relative else 'L'
            else:straight.append((p,q))
        elif op=='H':
            value=numbers(1)[0];q=_finite((value+(p[0] if relative else 0.),p[1]));straight.append((p,q))
        elif op=='V':
            value=numbers(1)[0];q=_finite((p[0],value+(p[1] if relative else 0.)));straight.append((p,q))
        elif op in ('C','S'):
            if op=='C':
                values=numbers(6);first=point(*values[:2]);second=point(*values[2:4]);q=point(*values[4:])
            else:
                values=numbers(4)
                first=_finite((2*p[0]-control[0],2*p[1]-control[1])) if previous in ('C','S') else p
                second=point(*values[:2]);q=point(*values[2:])
            curves.append(dict(kind='bezier',points=(p,first,second,q)));control=second
        elif op in ('Q','T'):
            if op=='Q':
                values=numbers(4);first=point(*values[:2]);q=point(*values[2:])
            else:
                first=_finite((2*p[0]-control[0],2*p[1]-control[1])) if previous in ('Q','T') else p
                q=point(*numbers(2))
            curves.append(dict(kind='bezier',points=(p,first,q)));control=first
        elif op=='A':
            rx,ry,rotation=numbers(3);large=flag();sweep=flag();q=point(*numbers(2))
            if rx==0 or ry==0:straight.append((p,q))
            else:
                arc=_arc(p,q,rx,ry,rotation,large,sweep)
                if arc is not None:curves.append(arc)
        else:raise ValueError('Unsupported path command')
        if op not in ('C','S','Q','T'):control=None
        p=q;previous=op
        if len(straight)+len(curves)>MAX_SEGMENTS:
            raise OverflowError('Stroke primitive limit')
    return straight,curves


def extract(node,style):
    """Return local straight segments, affine curve primitives and any gap."""
    name=node.tag.rsplit('}',1)[-1]
    if style.get('stroke','none')=='none':return [],[],None
    try:
        if name=='line':
            values=_finite(node.get(key,'0') for key in ('x1','y1','x2','y2'))
            return [(values[:2],values[2:])],[],None
        if name in ('polyline','polygon'):
            raw=node.get('points','')
            tokens=_tokens(raw)
            if len(tokens)%2:raise ValueError('Incomplete point pair')
            if len(tokens)>MAX_SEGMENTS*2:raise OverflowError('Point limit')
            values=_finite(tokens)
            points=list(zip(values[::2],values[1::2]));result=list(zip(points,points[1:]))
            if name=='polygon' and len(points)>1:result.append((points[-1],points[0]))
            return result,[],None
        if name in ('circle','ellipse'):
            x,y=_finite((node.get('cx','0'),node.get('cy','0')))
            rx,ry=_finite((node.get('r','0'),)*2 if name=='circle' else (node.get('rx','0'),node.get('ry','0')))
            if rx<0 or ry<0:raise ValueError('Negative ellipse radius')
            return ([],[_ellipse((x,y),((rx,0.),(0.,ry)))],None) if rx and ry else ([],[],None)
        if name=='rect':
            x,y,w,h=_finite(node.get(key,'0') for key in ('x','y','width','height'))
            if w<0 or h<0:raise ValueError('Negative rectangle size')
            if not w or not h:return [],[],None
            rx,ry=_finite((node.get('rx',node.get('ry','0')),node.get('ry',node.get('rx','0'))))
            if rx<0 or ry<0:raise ValueError('Negative rectangle corner radius')
            rx,ry=min(rx,w/2),min(ry,h/2)
            if rx and ry:
                points=[((x+rx,y),(x+w-rx,y)),((x+w,y+ry),(x+w,y+h-ry)),
                    ((x+w-rx,y+h),(x+rx,y+h)),((x,y+h-ry),(x,y+ry))]
                centres=((x+w-rx,y+ry),(x+w-rx,y+h-ry),(x+rx,y+h-ry),(x+rx,y+ry))
                curves=[_ellipse(center,((rx,0.),(0.,ry)),-math.pi/2+i*math.pi/2,math.pi/2) for i,center in enumerate(centres)]
                return points,curves,None
            points=[(x,y),(x+w,y),(x+w,y+h),(x,y+h),(x,y)]
            return list(zip(points,points[1:])),[],None
        if name=='path':
            straight,curves=_path(node.get('d',''),style)
            return straight,curves,None
    except (ValueError,TypeError,ZeroDivisionError):return [],[],'invalid_line_geometry'
    except OverflowError:return [],[],'line_segment_limit'
    return [],[],None


def segments(node,style):
    """Compatibility extraction for callers that cannot inspect curves yet."""
    straight,curves,gap=extract(node,style)
    # Older callers excluded filled closed polygons as presumed arrowheads.
    # Keep that legacy result here only. The full extract/check path includes
    # their stroked outlines because fill alone cannot identify an arrowhead.
    if (gap is None and not curves and node.tag.rsplit('}',1)[-1]=='path' and
            re.search('[Zz]',node.get('d','')) and style.get('fill','black')!='none'):
        return [],None
    return straight,gap or ('curved_or_unsupported_path' if curves else None)


def transform_curve(curve,matrix):
    """Apply an arbitrary affine transform without tessellation error."""
    a,b,c,d,e,f=_finite(matrix)
    def point(p):return _finite((a*p[0]+c*p[1]+e,b*p[0]+d*p[1]+f))
    if curve['kind']=='bezier':
        return dict(kind='bezier',points=tuple(point(p) for p in curve['points']))
    center=point(curve['center'])
    axes=tuple(_finite((a*v[0]+c*v[1],b*v[0]+d*v[1])) for v in curve['axes'])
    return _ellipse(center,axes,curve['start_angle'],curve['sweep_angle'])


def intersects(box,a,b):
    """Rectangle clipping supports arbitrary segment direction and zero length."""
    low,high=0.,1.
    dx,dy=b[0]-a[0],b[1]-a[1]
    for p,q in ((-dx,a[0]-box[0]),(dx,box[2]-a[0]),(-dy,a[1]-box[1]),(dy,box[3]-a[1])):
        if abs(p)<1e-15:
            if q<0:return False
        else:
            t=q/p
            if p<0:low=max(low,t)
            else:high=min(high,t)
            if low>high:return False
    return True


def intersects_quad(points,a,b):
    origin=points[0]
    u=(points[1][0]-origin[0],points[1][1]-origin[1])
    v=(points[2][0]-origin[0],points[2][1]-origin[1])
    determinant=u[0]*v[1]-u[1]*v[0]
    if abs(determinant)<1e-12:return False
    def local(p):
        x,y=p[0]-origin[0],p[1]-origin[1]
        return ((x*v[1]-y*v[0])/determinant,(u[0]*y-u[1]*x)/determinant)
    return intersects((0.,0.,1.,1.),local(a),local(b))


def _quad_transform(points):
    origin=points[0]
    u=(points[1][0]-origin[0],points[1][1]-origin[1])
    v=(points[2][0]-origin[0],points[2][1]-origin[1])
    determinant=u[0]*v[1]-u[1]*v[0]
    size=math.hypot(*u)*math.hypot(*v)
    if not math.isfinite(size) or size==0 or abs(determinant)<=1e-14*size:
        raise ValueError('Degenerate text quad')
    # The quad maps to a unit square; this preserves rotated/sheared text
    # bounds instead of expanding them to an axis-aligned global rectangle.
    a,b,c,d=v[1]/determinant,-u[1]/determinant,-v[0]/determinant,u[0]/determinant
    return _finite((a,b,c,d,-a*origin[0]-c*origin[1],-b*origin[0]-d*origin[1]))


def _inside(point):
    return all(-_EPSILON<=value<=1+_EPSILON for value in point)


def _on_arc(angle,start,sweep):
    if abs(sweep)>=_TAU-_EPSILON:return True
    distance=((angle-start) if sweep>=0 else (start-angle))%_TAU
    return distance<=abs(sweep)+_EPSILON or _TAU-distance<=_EPSILON


def _ellipse_hit(curve):
    center=curve['center'];u,v=curve['axes']
    start,sweep=curve['start_angle'],curve['sweep_angle']
    if abs(sweep)>_TAU+_EPSILON:
        raise ValueError('Unsupported ellipse sweep')
    def at(angle):
        cosine,sine=math.cos(angle),math.sin(angle)
        return (center[0]+u[0]*cosine+v[0]*sine,center[1]+u[1]*cosine+v[1]*sine)
    if _inside(at(start)) or _inside(at(start+sweep)):
        return True
    # A continuous curve with endpoints outside must cross one of the four
    # boundaries before entering the square. Solve those crossings directly.
    for axis in (0,1):
        amplitude=math.hypot(u[axis],v[axis])
        if amplitude==0:continue
        phase=math.atan2(v[axis],u[axis])
        for boundary in (0.,1.):
            ratio=(boundary-center[axis])/amplitude
            if not math.isfinite(ratio) or not -1-_EPSILON<=ratio<=1+_EPSILON:
                continue
            offset=math.acos(min(1.,max(-1.,ratio)))
            for angle in (phase-offset,phase+offset):
                if _on_arc(angle,start,sweep) and _inside(at(angle)):
                    return True
    return False


def _split_bezier(points):
    left=[points[0]];right=[points[-1]]
    while len(points)>1:
        points=tuple((a[0]/2+b[0]/2,a[1]/2+b[1]/2) for a,b in zip(points,points[1:]))
        left.append(points[0]);right.append(points[-1])
    return tuple(left),tuple(reversed(right))


def curve_intersects_quad(curve,points,budget=None):
    """Return (intersection or None, unresolved reason), consuming bounded work.

    ``None`` is an unresolved convex-hull possibility rather than a miss. The
    caller must report it. Floating comparisons use a 1e-12 tolerance after
    mapping to the estimated text's unit square.
    """
    if budget is None:budget={'remaining':MAX_CURVE_NODES,'used':0}
    try:
        local=transform_curve(curve,_quad_transform(points))
    except (ValueError,TypeError,KeyError,IndexError,OverflowError):
        return None,'curve_or_text_transform_unresolved'
    coordinates=(list(local['center'])+list(local['axes'][0])+list(local['axes'][1])
        if local['kind']=='ellipse' else [coordinate for point in local['points'] for coordinate in point])
    if 64*math.ulp(max(1.,*(abs(value) for value in coordinates)))>_EPSILON:
        # Very large coordinates compared with the text height cannot support
        # the configured comparison tolerance. A broad disjoint bound remains
        # useful; an overlapping bound stays unresolved rather than becoming a
        # false clean result through cancellation in roots/subdivision.
        if local['kind']=='ellipse':
            center=local['center'];u,v=local['axes']
            low=[center[i]-math.hypot(u[i],v[i]) for i in (0,1)]
            high=[center[i]+math.hypot(u[i],v[i]) for i in (0,1)]
        else:
            low=[min(point[i] for point in local['points']) for i in (0,1)]
            high=[max(point[i] for point in local['points']) for i in (0,1)]
        padding=64*math.ulp(max(1.,*(abs(value) for value in coordinates)))
        if all(math.isfinite(value) for value in (*low,*high,padding)) and (
                high[0]<-padding or low[0]>1+padding or high[1]<-padding or low[1]>1+padding):
            return False,None
        return None,'curve_numeric_range_unresolved'
    if local['kind']=='ellipse':
        if budget['remaining']<=0:return None,'curve_work_limit'
        budget['remaining']-=1;budget['used']+=1
        try:return _ellipse_hit(local),None
        except (ValueError,OverflowError,ZeroDivisionError):return None,'curve_numeric_range_unresolved'
    controls=local.get('points',())
    if len(controls) not in (3,4):return None,'unsupported_curve_geometry'
    stack=[(controls,0)];unresolved=False
    while stack:
        if budget['remaining']<=0:return None,'curve_work_limit'
        controls,depth=stack.pop();budget['remaining']-=1;budget['used']+=1
        if _inside(controls[0]) or _inside(controls[-1]):return True,None
        x=[p[0] for p in controls];y=[p[1] for p in controls]
        if max(x)<-_EPSILON or min(x)>1+_EPSILON or max(y)<-_EPSILON or min(y)>1+_EPSILON:
            continue
        if depth>=MAX_CURVE_DEPTH:
            unresolved=True;continue
        left,right=_split_bezier(controls)
        stack.append((right,depth+1));stack.append((left,depth+1))
    return (None,'curve_subdivision_depth_limit') if unresolved else (False,None)


def check(boxes,strokes,gaps,emit,quads=None,curves=None):
    tests=0;found=set();curve_tests=0;possible=0
    budget={'remaining':MAX_CURVE_NODES,'used':0}
    for box_index,(text,box) in enumerate(boxes):
        for index,(a,b) in enumerate(strokes):
            if tests>=MAX_TESTS:
                gaps.add('text_line_test_limit');break
            tests+=1
            hit=intersects_quad(quads[box_index],a,b) if quads is not None else intersects(box,a,b)
            if hit and (text,box) not in found:
                found.add((text,box))
                emit(dict(check='svg_text_line_overlap',severity='warning',text=text,stroke_index=index,
                    bounds_estimated=True,message='An estimated text box intersects a rendered straight stroke. '
                    'Inspect the label and line in the MCP image; glyph bounds are estimates and the crossing can be intentional.'))
        if tests>=MAX_TESTS:
            if box_index+1<len(boxes):gaps.add('text_line_test_limit')
            break
    for box_index,(text,box) in enumerate(boxes):
        if tests>=MAX_TESTS:
            if curves:gaps.add('text_line_test_limit')
            break
        quad=quads[box_index] if quads is not None else [(box[0],box[1]),(box[2],box[1]),(box[0],box[3]),(box[2],box[3])]
        for index,curve in enumerate(curves or []):
            if tests>=MAX_TESTS:
                gaps.add('text_line_test_limit');break
            tests+=1;curve_tests+=1
            hit,reason=curve_intersects_quad(curve,quad,budget)
            if reason:gaps.add(reason)
            if (hit is True or hit is None) and (text,box) not in found:
                found.add((text,box))
                possible+=hit is None
                emit(dict(check='svg_text_curve_overlap' if hit else 'svg_text_curve_possible_overlap',
                    severity='warning',text=text,curve_index=index,bounds_estimated=True,
                    intersection_established=hit is True,
                    message=('An estimated text box intersects a rendered curved centre line. '
                        if hit else 'A bounded curved-line check could not exclude intersection with the estimated text box. ')+
                        'Inspect the label and curve in the MCP image; glyph outlines and stroke widths remain unassessed.'))
    return dict(segments_checked=len(strokes),text_line_tests=tests,coverage_complete=not gaps,
        coverage_gaps=sorted(gaps),curved_strokes_checked=bool(curves),curves_checked=len(curves or []),
        text_curve_tests=curve_tests,curve_work_nodes=budget['used'],possible_curve_overlaps=possible,
        glyph_metrics_measured=False,stroke_width_assessed=False,
        filled_closed_strokes_included=True,
        curve_comparison_tolerance_in_text_frame=_EPSILON)
