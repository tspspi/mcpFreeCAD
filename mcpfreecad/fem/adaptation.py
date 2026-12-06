"""Solver-independent field recovery indicator and bounded size refinement."""

from array import array
from math import isfinite, sqrt

from .quantities import ContractError
from ..volume_mesh.sweep import _jacobian, _point


def validate_adaptation(record):
    if not isinstance(record,dict) or set(record)-{'field_id','relative_tolerance','max_iterations',
                                                    'refinement_factor','mark_fraction'}:
        raise ContractError('Invalid adaptive refinement configuration.')
    field=record.get('field_id')
    if not isinstance(field,str) or not field:
        raise ContractError('Adaptation requires an integration-point field ID.')
    result={'field_id':field,'relative_tolerance':record.get('relative_tolerance',.05),
            'max_iterations':record.get('max_iterations',4),'refinement_factor':record.get('refinement_factor',.5),
            'mark_fraction':record.get('mark_fraction',.5)}
    for key in ('relative_tolerance','refinement_factor','mark_fraction'):
        value=result[key]
        if type(value) not in (int,float) or not isfinite(value) or not 0<value<=1:
            raise ContractError(f'{key} must be in (0,1].')
    if result['refinement_factor']>=1:
        raise ContractError('Refinement factor must decrease the requested size.')
    if type(result['max_iterations']) is not int or not 1<=result['max_iterations']<=20:
        raise ContractError('Adaptation iteration limit must be in 1..20.')
    return result


def recovery_indicator(mesh,field,values):
    """Volume-weighted, material-local recovery of integration-point values.

    This is a relative componentwise L2 discrepancy indicator. It is not
    a rigorous error bound or an energy-norm estimator.
    """
    count=mesh.manifest['elements']['count']
    width=mesh.element_width
    if (field['domain'].get('sha256')!=mesh.sha256 or field['association']!='integration_point'
            or field['dtype'].startswith('c') or field.get('layout',{}).get('kind','dense')!='dense'
            or field.get('layout',{}).get('validity') or len(field['shape'])!=3 or field['shape'][0]!=count):
        raise ContractError('Adaptation needs a real dense integration-point field on the exact mesh.')
    points,components=field['shape'][1:]
    axis=field['axes'][1]
    coordinates=axis.get('coordinates')
    weights=axis.get('weights')
    if (axis.get('reference_coordinates')!='tetrahedral_barycentric'
            or not isinstance(coordinates,list) or len(coordinates)!=points
            or not isinstance(weights,list) or len(weights)!=points
            or any(not isinstance(q,list) or len(q)!=4 or any(not isfinite(v) or v<0 for v in q)
                   or abs(sum(q)-1)>1e-8 for q in coordinates)
            or any(not isfinite(w) or w<=0 for w in weights)):
        raise ContractError('Adaptation requires explicit tetrahedral quadrature coordinates and positive weights.')
    weights=[w/sum(weights) for w in weights]
    if len(values)!=count*points*components:
        raise ContractError('Adaptation field sample length differs.')
    scale=max(map(abs,values),default=0.)
    errors=array('d',[0])*count
    if scale==0:
        return 0.,errors
    volumes=array('d')
    means=array('d')
    for cell in range(count):
        corners=mesh.elements[cell*width:cell*width+4]
        volume=abs(_jacobian(*(_point(mesh.points,node) for node in corners)))/6
        if not isfinite(volume) or volume<=0:
            raise ContractError('Adaptation requires positive finite cell volumes.')
        volumes.append(volume)
        begin=cell*points*components
        means.extend(sum(weights[q]*values[begin+q*components+j]/scale for q in range(points))
                     for j in range(components))
    norm=0.
    for _,first,length in mesh.material_runs:
        # Recover independently per material to avoid smoothing genuine
        # discontinuities at material interfaces.
        nodal=array('d',[0])*(mesh.node_count*components)
        supports=array('d',[0])*mesh.node_count
        for cell in range(first,first+length):
            volume=volumes[cell]
            for node in mesh.elements[cell*width:cell*width+4]:
                supports[node]+=volume
                for j in range(components):
                    nodal[node*components+j]+=volume*means[cell*components+j]
        for cell in range(first,first+length):
            corners=mesh.elements[cell*width:cell*width+4]
            begin=cell*points*components
            for q,coordinate in enumerate(coordinates):
                weight=volumes[cell]*weights[q]
                for j in range(components):
                    original=values[begin+q*components+j]/scale
                    recovered=sum(coordinate[i]*nodal[node*components+j]/supports[node]
                                  for i,node in enumerate(corners))
                    errors[cell]+=weight*(original-recovered)**2
                    norm+=weight*original**2
    total=sum(errors)
    if not isfinite(total) or not isfinite(norm) or norm<=0:
        raise ContractError('Recovery indicator is nonfinite or lacks a nonzero reference norm.')
    return sqrt(total/norm),errors


def refinement_options(mesh,options,errors,config):
    """Select exterior CAD regions by incident cell discrepancy and shrink sizes."""
    source=mesh.manifest['source']
    allowed=source.get('local_size_groups')
    groups=[]
    for group in mesh.manifest['boundary_groups']:
        name=group['name']
        if group.get('location')!='exterior' or (allowed is not None and name not in allowed):
            continue
        sides=mesh.boundary[name]
        contribution=sum(errors[cell] for cell in set(sides[::2]))
        if contribution>0:
            groups.append((contribution,name))
    groups.sort(key=lambda item:(-item[0],item[1]))
    target=sum(score for score,_ in groups)*config['mark_fraction']
    marked=[]
    accumulated=0.
    for score,name in groups:
        marked.append(name)
        accumulated+=score
        if accumulated>=target:
            break
    factor=config['refinement_factor']
    baseline=mesh.manifest['quality']['maximum_edge_mm']
    minimum=options.get('min_size') or 0.
    refined=dict(options)
    # Global layer refinement reaches interior cells. Marked boundary groups
    # receive stronger in-plane refinement than the global target.
    for key in ('size','layer_size'):
        old=options.get(key) or baseline
        step=factor if key=='layer_size' or not marked else sqrt(factor)
        refined[key]=max(minimum,old*step)
    if options.get('max_size') is not None:
        refined['max_size']=max(minimum,options['max_size']*factor)
    local=dict(options.get('local_sizes') or {})
    for name in marked:
        local[name]=max(minimum,min(local.get(name,baseline),refined['size'])*factor)
    refined['local_sizes']=local
    changed=any(refined.get(key)!=options.get(key) for key in ('size','layer_size','max_size','local_sizes'))
    return refined,{'marked_regions':marked,'region_indicator_scores':[{'name':n,'score':v} for v,n in groups],
                    'changed':changed}
