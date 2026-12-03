"""Shared measured axial-depth checks for circular feature specifications."""
import math


def axial_depth(document,page,view,name):
    """Require same-part measured witnesses along the full projected bore axis."""
    from . import techdraw_dimensions as dims,techdraw_measurement_checks as measurements
    from . import techdraw_hole_callouts as holes
    obj,details=holes._depth(document,page,name)
    if details.get('dimension_role')!='controlling' or details.get('measure_type')!='Projected':
        raise ValueError('Available depth/length must use a controlling measured dimension')
    sources={source.Name for ref_view,_ in obj.References2D for source in getattr(ref_view,'Source',[])}
    if not sources.intersection(source.Name for source in view.Source):
        raise ValueError('Depth/length dimension must describe the same source part')
    references=list(obj.References2D)
    if not references or any(parent is not references[0][0] for parent,_ in references):
        raise ValueError('Depth/length references need one inspected projected view')
    parent=references[0][0]
    def normalized(vector):
        values=[float(value) for value in vector]
        length=math.hypot(*values)
        if len(values)!=3 or not math.isfinite(length) or length<=1.e-12:
            raise ValueError('Depth/length projection frame is unavailable')
        return [value/length for value in values]
    def dot(a,b):return sum(x*y for x,y in zip(a,b))
    axis=normalized(view.Direction)
    normal=normalized(parent.Direction)
    x=normalized(parent.XDirection)
    x=normalized([value-dot(x,normal)*normal[i] for i,value in enumerate(x)])
    y=[normal[1]*x[2]-normal[2]*x[1],normal[2]*x[0]-normal[0]*x[2],normal[0]*x[1]-normal[1]*x[0]]
    if abs(dot(axis,normal))>1.e-8:
        raise ValueError('Use a side/section view showing the full hole/thread axis for depth/length')
    angle=math.radians(float(parent.Rotation))
    vx,vy=dot(axis,x),dot(axis,y)
    projected=[vx*math.cos(angle)-vy*math.sin(angle),vx*math.sin(angle)+vy*math.cos(angle)]
    names=[name for _,selection in references for name in selection]
    dims._verify_dimension_geometry(parent,names,details)
    if details['type']=='DistanceX':
        aligned=abs(projected[1])<=1.e-8
    elif details['type']=='DistanceY':
        aligned=abs(projected[0])<=1.e-8
    else:
        rows=[dims.reference(parent,name) for name in names]
        if len(rows)==2 and all('point_mm' in row for row in rows):
            points=[row['point_mm'] for row in rows]
        elif len(rows)==1 and rows[0].get('curve')=='Line':
            points=rows[0].get('vertices_mm') or []
        else:points=measurements._line_pair(rows)
        if len(points)!=2:
            raise ValueError('Available depth/length needs inspectable linear witnesses')
        direction=[points[1][i]-points[0][i] for i in range(2)]
        length=math.hypot(*direction)
        aligned=length>1.e-12 and abs(direction[0]*projected[1]-direction[1]*projected[0])/length<=1.e-8
    if not aligned:
        raise ValueError('Measured available depth/length must follow the hole/thread axis')
    return obj,details
