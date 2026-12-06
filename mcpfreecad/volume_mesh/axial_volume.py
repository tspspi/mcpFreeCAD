"""Conforming axial sweeps of coaxial stepped full-cylinder solids."""

from array import array
from math import acos, ceil, cos, isclose, isfinite, pi, sin, sqrt

from .sweep import Limits, MeshBudgetError, MeshError, _prism_cells, encode_volume, validate_edge_sizes


def axial_profile(shape,tolerance):
    """Recognize a filled, coaxial, piecewise cylindrical CAD solid.

    Require exact full cylindrical lateral faces, matching annular shoulders,
    two end disks, and independent CAD volume agreement. No bore or enclosed
    shell is inferred from bounding-box geometry.
    """
    if len(shape.Solids)!=1 or len(shape.Shells)!=1:
        return None
    cylinders=[]; planes=[]
    origin=axis=None
    for i,face in enumerate(shape.Faces,1):
        name=f'Face{i}'; surface=face.Surface
        kind=type(surface).__name__
        if kind=='Cylinder':
            u0,u1,v0,v1=face.ParameterRange
            if not isclose(u1-u0,2*pi,rel_tol=1e-10,abs_tol=1e-10):
                return None
            if axis is None:
                origin=surface.Center
                axis=surface.Axis
                axis.normalize()
            if (abs(abs(axis.dot(surface.Axis))-1)>1e-10
                    or (surface.Center-origin).cross(axis).Length>tolerance):
                return None
            radius=surface.Radius
            lo,hi=sorted((face.valueAt(u0,v)-origin).dot(axis) for v in (v0,v1))
            if radius<=tolerance or hi-lo<=tolerance or not isclose(
                    face.Area,2*pi*radius*(hi-lo),rel_tol=1e-8,abs_tol=tolerance*tolerance):
                return None
            cylinders.append((lo,hi,radius,name))
        elif kind=='Plane':
            planes.append((name,face))
        else:
            return None
    if len(cylinders)<2:
        return None
    cylinders.sort()
    for a,b in zip(cylinders,cylinders[1:]):
        if abs(a[1]-b[0])>tolerance:
            return None
    # Canonicalize shared interval endpoints and nearly identical radii.
    radii=[]
    segments=[]
    for lo,hi,radius,name in cylinders:
        radius=next((r for r in radii if abs(r-radius)<=tolerance),radius)
        if radius not in radii:radii.append(radius)
        if segments: lo=segments[-1][1]
        segments.append((lo,hi,radius,name))
    if len(radii)<2:
        return None
    sections=[(segments[0][0],0.,segments[0][2],-1)]
    for a,b in zip(segments,segments[1:]):
        if a[2]!=b[2]:
            sections.append((a[1],a[2],b[2],1 if a[2]>b[2] else -1))
    sections.append((segments[-1][1],segments[-1][2],0.,1))
    if len(planes)!=len(sections):
        return None
    shoulders={}
    unused=list(planes)
    for z,r0,r1,sign in sections:
        expected=pi*abs(r1*r1-r0*r0)
        matches=[(name,face) for name,face in unused
                 if abs((face.CenterOfMass-origin).dot(axis)-z)<=tolerance
                 and (face.CenterOfMass-origin).cross(axis).Length<=tolerance
                 and face.normalAt(0,0).dot(axis)*sign>=1-1e-10
                 and isclose(face.Area,expected,rel_tol=1e-8,abs_tol=tolerance*tolerance)]
        if len(matches)!=1:
            return None
        shoulders[z]=matches[0][0];unused.remove(matches[0])
    volume=sum(pi*r*r*(hi-lo) for lo,hi,r,_ in segments)
    if not isclose(volume,shape.Volume,rel_tol=1e-8,abs_tol=tolerance*shape.Area):
        return None
    vector=type(origin)
    first=vector(1,0,0) if abs(axis.x)<.8 else vector(0,1,0)
    radial=first-axis*first.dot(axis);radial.normalize()
    tangent=axis.cross(radial);tangent.normalize()
    return segments,shoulders,tuple(origin),tuple(axis),tuple(radial),tuple(tangent)


def mesh_axial_profile(segments,shoulders,origin,axis,radial,tangent,*,deflection,
                       material_region,order=1,size=None,layer_size=None,local_sizes=None,
                       min_size=None,max_size=None,limits=Limits()):
    """Generate concentric disks and conforming prism subdivisions.

    Every axial level keeps a shared radial prefix, including at steps.
    Each prism layer below the global midplane uses the opposite extrusion
    direction from layers above it. Mirrored profiles therefore have
    mirrored tetra connectivity, without imposing symmetry on the solve.
    """
    validate_edge_sizes(min_size,max_size)
    local_sizes=local_sizes or {}
    names={name for _,_,_,name in segments}|set(shoulders.values())
    if set(local_sizes)-names:
        raise MeshError('Local sizes must target original axial CAD faces.')
    if any(not isfinite(v) or v<=0 for v in (deflection,*local_sizes.values())):
        raise MeshError('Axial mesh sizes must be positive and finite.')
    radii=sorted({r for _,_,r,_ in segments});largest=radii[-1]
    # Conservative global cross-section limit preserves common radial rings.
    caps=[v for v in (size,*local_sizes.values(),max_size/sqrt(3) if max_size else None) if v is not None]
    target=min(caps) if caps else largest/3
    if target<=0 or not isfinite(target): raise MeshError('Invalid axial size.')
    angle=acos(max(-1.,min(1.,1-deflection/largest)))
    if angle<=0: raise MeshBudgetError('Angular sampling exceeds supported resolution.')
    # Multiple of four gives exact opposing sector/axis sample positions.
    requested=max(32.,pi/angle,2*pi*largest/target)
    if not isfinite(requested) or requested>min(limits.max_nodes,limits.max_elements//3):
        raise MeshBudgetError('Angular sampling exceeds the axial mesh budget.')
    sector_count=ceil(requested)
    sector_count=ceil(sector_count/4)*4
    rings=[];radius_ring={}
    previous=0.
    for radius in radii:
        count=max(1,ceil((radius-previous)/target))
        limits.check(1+(len(rings)+count)*sector_count,sector_count*count)
        rings.extend(previous+(radius-previous)*i/count for i in range(1,count))
        rings.append(radius);radius_ring[radius]=len(rings)
        previous=radius
    triangles=array('I');prefix={0:0}
    def node(r,j):return 1+(r-1)*sector_count+(j%sector_count)
    for ring in range(1,len(rings)+1):
        for j in range(sector_count):
            if ring==1:
                triangles.extend((0,node(1,j),node(1,j+1)))
            else:
                a,b=node(ring-1,j),node(ring-1,j+1)
                c,d=node(ring,j),node(ring,j+1)
                triangles.extend((a,c,d,a,d,b))
        prefix[ring]=len(triangles)
    levels=[];slabs=[]
    center=(segments[0][0]+segments[-1][1])/2
    axial_target=layer_size or target
    if max_size is not None: axial_target=min(axial_target,max_size/sqrt(3))
    if local_sizes: axial_target=min(axial_target,min(local_sizes.values()))
    if not isfinite(axial_target) or axial_target<=0: raise MeshError('Invalid axial layer size.')
    count=0
    for lo,hi,radius,name in segments:
        ring=radius_ring[radius]
        cuts=[lo,center,hi] if lo<center<hi else [lo,hi]
        for a,b in zip(cuts,cuts[1:]):
            if not levels: levels.append([a,ring])
            else: levels[-1][1]=max(levels[-1][1],ring)
            length=b-a
            layers=max(1,ceil(length/axial_target))
            count+=layers*prefix[ring]
            limits.check(sum(1+sector_count*r for _,r in levels)+layers*(1+sector_count*ring),count,
                         count*6*160 if order==2 else 0)
            for i in range(layers):
                z=b if i==layers-1 else a+length*(i+1)/layers
                low=len(levels)-1
                levels.append([z,ring])
                slabs.append((low,low+1,ring,name))
    points=array('d');offsets=[]
    angles=[(cos(2*pi*j/sector_count),sin(2*pi*j/sector_count)) for j in range(sector_count)]
    for z,ring in levels:
        offsets.append(len(points)//3)
        base=[origin[i]+axis[i]*z for i in range(3)]
        points.extend(base)
        for r in rings[:ring]:
            for c,s in angles:
                points.extend(base[i]+r*(radial[i]*c+tangent[i]*s) for i in range(3))
    boundary={name:array('I') for name in sorted(names)}
    for low,high,ring,name in slabs:
        a,b=offsets[low],offsets[high]
        if (levels[low][0]+levels[high][0])/2>center:a,b=b,a
        for j in range(sector_count):
            p,q=sorted((node(ring,j),node(ring,j+1)))
            boundary[name].extend((a+p,a+q,b+q,a+p,b+q,b+p))
    section_groups={segments[0][0]:(0,radius_ring[segments[0][2]]),
                    segments[-1][1]:(0,radius_ring[segments[-1][2]])}
    for a,b in zip(segments,segments[1:]):
        if a[2]!=b[2]:section_groups[a[1]]=tuple(sorted((radius_ring[a[2]],radius_ring[b[2]])))
    level_by_z={z:i for i,(z,_) in enumerate(levels)}
    for z,(small,big) in section_groups.items():
        base=offsets[level_by_z[z]]
        boundary[shoulders[z]].extend(base+n for n in triangles[prefix[small]:prefix[big]])
    if any(not facets for facets in boundary.values()):
        raise MeshError('Axial mesher did not cover every original CAD face.')
    def cells():
        for low,high,ring,_ in slabs:
            a,b=offsets[low],offsets[high]
            if (levels[low][0]+levels[high][0])/2>center:a,b=b,a
            yield from _prism_cells(triangles[:prefix[ring]],a,b)
    mesh=encode_volume(points,cells(),count,boundary,((material_region,0,count),),{},
                       order=order,limits=limits,min_size=min_size,max_size=max_size,layers=len(slabs))
    return mesh,{'meshing_method':'stepped_axial_sweep','sweep_layers':len(slabs),
                 'angular_sectors':sector_count,'radial_rings':len(rings),
                 'local_size_groups':sorted(names),'local_sizes_conservative_global':bool(local_sizes)}
