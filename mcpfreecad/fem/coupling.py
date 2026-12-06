"""Typed solver graph contracts and explicit field transfer execution."""

from array import array
from copy import deepcopy
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
import json
from time import monotonic
from uuid import uuid4

from .contracts import identifier, object_record, record_list, validate_analysis
from .inspection import field_descriptor
from .quantities import ContractError
from .results import read_result, write_result
from .solver_process import RunLimits
from .studies import _atomic_json, _identity, _encoded


COUPLING_SCHEMA='mcpfreecad.fem.coupling.v1'


def _finite(value,label):
    if type(value) not in (int,float) or not isfinite(value):
        raise ContractError(f'{label} must be finite.')
    return value


def _rotation(matrix):
    if (not isinstance(matrix,list) or len(matrix)!=3
            or any(not isinstance(row,list) or len(row)!=3 for row in matrix)):
        raise ContractError('Frame rotation must be a 3 by 3 matrix.')
    for row in matrix:
        for value in row:
            _finite(value,'Rotation component')
    for i in range(3):
        for j in range(3):
            if abs(sum(matrix[i][k]*matrix[j][k] for k in range(3))-(i==j))>1e-9:
                raise ContractError('Frame rotation must be orthonormal.')
    a,b,c=matrix
    determinant=a[0]*(b[1]*c[2]-b[2]*c[1])-a[1]*(b[0]*c[2]-b[2]*c[0])+a[2]*(b[0]*c[1]-b[1]*c[0])
    if abs(determinant-1)>1e-9:
        raise ContractError('Frame rotation must preserve orientation.')
    return matrix


def _order(nodes,edges):
    remaining=set(nodes)
    parents={node:set() for node in nodes}
    for edge in edges:
        parents[edge['target']['node']].add(edge['source']['node'])
    result=[]
    while remaining:
        ready=[node for node in nodes if node in remaining and not parents[node]&remaining]
        if not ready:
            raise ContractError('Sequential solver graph contains a dependency cycle.')
        result.extend(ready)
        remaining.difference_update(ready)
    return result


@dataclass(frozen=True)
class AdvancedState:
    """A registered advancement operator can publish new immutable state fields."""
    state: dict
    artifacts: dict


class CouplingOperators:
    """Explicit registrations; a JSON descriptor never executes arbitrary code."""

    def __init__(self):
        self.transfers={'identity':identity_transfer}
        self.advancers={}
        self.quantity_transforms={}

    def register_transfer(self,name,operator):
        identifier(name,'Transfer operator')
        if name in self.transfers or not callable(operator):
            raise ContractError('Invalid or duplicate transfer operator.')
        self.transfers[name]=operator

    def register_advancer(self,name,operator):
        identifier(name,'Time advancement operator')
        if name in self.advancers or not callable(operator):
            raise ContractError('Invalid or duplicate time advancement operator.')
        self.advancers[name]=operator

    def register_quantity_transform(self,name,operator):
        identifier(name,'Quantity transformation')
        if name in self.quantity_transforms or not callable(operator):
            raise ContractError('Invalid or duplicate quantity transformation.')
        self.quantity_transforms[name]=operator

    def capabilities(self):
        return {'schema':'mcpfreecad.fem.coupling_capabilities.v1',
                'schedules':{'sequential':True,'time_stepped':bool(self.advancers),
                             'iterative':False,'monolithic':False},
                'transfer_methods':list(self.transfers),'advancement_operators':list(self.advancers),
                'quantity_transformations':list(self.quantity_transforms)}


def validate_graph(record,registry):
    graph=deepcopy(object_record(record,'Coupling graph'))
    if graph.get('schema')!=COUPLING_SCHEMA:
        raise ContractError('Unsupported coupling graph schema.')
    identifier(graph.get('id'),'Coupling ID')
    nodes={}
    studies={}
    for node in record_list(graph.get('nodes'),'Coupling nodes'):
        name=identifier(node.get('id'),'Node ID')
        if name in nodes:
            raise ContractError('Duplicate coupling node.')
        adapter=registry.adapter(node.get('solver_id'))
        capabilities=adapter.capabilities()
        definition=validate_analysis(node.get('analysis'),registry.quantities)
        study=next((s for s in capabilities.studies if s.id==definition['study_family']),None)
        if study is None or not capabilities.execution_available:
            raise ContractError('Coupling node solver study is unavailable.')
        nodes[name]={**node,'analysis':definition}
        studies[name]=study
    if not 1<=len(nodes)<=128:
        raise ContractError('A coupling graph needs 1..128 nodes.')
    edges=record_list(graph.get('bindings',[]),'Coupling bindings')
    if len(edges)>1024:
        raise ContractError('Coupling graph exceeds its binding budget.')
    ids=set()
    targets=set()
    for edge in edges:
        name=identifier(edge.get('id'),'Binding ID')
        if name in ids:
            raise ContractError('Duplicate coupling binding.')
        ids.add(name)
        src=object_record(edge.get('source'),'Source port')
        dst=object_record(edge.get('target'),'Target port')
        if src.get('node') not in nodes or dst.get('node') not in nodes:
            raise ContractError('Coupling binding references an unknown node.')
        output=next((p for p in studies[src['node']].outputs if p.id==src.get('port')),None)
        target=object_record(dst.get('binding'),'Destination input binding')
        port=next((p for p in studies[dst['node']].inputs if p.id==target.get('port')),None)
        if output is None or port is None or 'field' not in port.representations:
            raise ContractError('Coupling binding requires advertised output and field input ports.')
        binding_id=identifier(target.get('id'),'Destination binding ID')
        identity=(dst['node'],binding_id)
        existing={b['id'] for b in nodes[dst['node']]['analysis']['inputs']}
        if identity in targets or binding_id in existing:
            raise ContractError('Coupling binding duplicates a destination input.')
        targets.add(identity)
        destination=object_record(target.get('target'),'Destination region')
        if destination.get('kind') not in port.targets:
            raise ContractError('Coupling target region is incompatible with its input port.')
        target_mesh=next((m for m in nodes[dst['node']]['analysis']['meshes']
                          if m['id']==destination.get('mesh')),None)
        if target_mesh is None:
            raise ContractError('Coupling binding targets an unknown mesh.')
        transform=edge.get('quantity_transform')
        if (output.quantity,output.quantity_revision)!=(port.quantity,port.quantity_revision) and not transform:
            raise ContractError('Coupling quantities differ without a registered physical transformation.')
        if transform is not None:
            identifier(transform,'Quantity transformation')
        transfer=object_record(edge.get('transfer'),'Field transfer')
        method=identifier(transfer.get('method'),'Transfer method')
        unit=transfer.get('unit')
        quantity=registry.quantities.quantity(port.quantity,port.quantity_revision)
        registry.quantities.compatible_unit(quantity,unit)
        source_frame=identifier(transfer.get('source_frame'),'Source frame')
        target_frame=identifier(transfer.get('target_frame'),'Destination frame')
        association=identifier(transfer.get('association'),'Destination association')
        if port.field_associations and association not in port.field_associations:
            raise ContractError('Coupling field association is incompatible with destination port.')
        if port.field_frames and target_frame not in port.field_frames:
            raise ContractError('Coupling field frame is incompatible with destination port.')
        if transfer.get('conservation') not in ('identity','required','not_required'):
            raise ContractError('Field transfer requires an explicit conservation policy.')
        if method=='identity':
            if association!=output.association:
                raise ContractError('Identity transfer cannot change field association.')
            if src.get('mesh') is None:
                source_meshes=nodes[src['node']]['analysis']['meshes']
                if len(source_meshes)!=1:
                    raise ContractError('Identity transfer needs an explicit source mesh.')
                source_mesh=source_meshes[0]
            else:
                source_mesh=next((m for m in nodes[src['node']]['analysis']['meshes'] if m['id']==src['mesh']),None)
            if source_mesh is None or source_mesh['sha256']!=target_mesh['sha256']:
                raise ContractError('Identity transfer requires the exact same mesh digest.')
            if source_frame!=target_frame:
                _rotation(transfer.get('rotation'))
            elif 'rotation' in transfer:
                raise ContractError('A rotation requires distinct declared frames.')
        if method!='identity' and transfer.get('conservation')=='identity':
            raise ContractError('Nonidentity transfer cannot claim identity conservation.')
        if method!='identity' and transfer['conservation']=='required':
            if _finite(transfer.get('conservation_tolerance'),'Conservation tolerance')<0:
                raise ContractError('Conservation tolerance must be nonnegative.')
        if 'sampling' in transfer:
            object_record(transfer['sampling'],'Transfer sampling')
    schedule=object_record(graph.get('schedule'),'Coupling schedule')
    mode=schedule.get('mode')
    if mode in ('sequential','time_stepped'):
        graph['order']=_order(nodes,edges)
    if mode=='time_stepped':
        times=schedule.get('times')
        if not isinstance(times,list) or not 2<=len(times)<=10000:
            raise ContractError('Time stepping needs 2..10000 explicit synchronization times.')
        unit=schedule.get('unit')
        times=[registry.quantities.convert(_finite(t,'Synchronization time'),unit,'s') for t in times]
        if any(b<=a for a,b in zip(times,times[1:])):
            raise ContractError('Synchronization times must strictly increase.')
        identifier(schedule.get('advancement_operator'),'Advancement operator')
        object_record(schedule.get('initial_state'),'Initial dynamic state')
        if schedule.get('interpolation','none') not in ('none','linear','registered'):
            raise ContractError('Unsupported time interpolation declaration.')
        subcycles=schedule.get('subcycles',1)
        if type(subcycles) is not int or subcycles<=0:
            raise ContractError('Subcycle count must be positive.')
        state_targets=set()
        for binding in record_list(schedule.get('state_inputs',[]),'State inputs'):
            node=nodes.get(binding.get('node'))
            if node is None or not any(b['id']==binding.get('binding') and b['data']['kind'] in ('constant','field')
                                       for b in node['analysis']['inputs']):
                raise ContractError('Dynamic state input must target an existing typed binding.')
            identifier(binding.get('state_key'),'Dynamic state key')
            target=(binding['node'],binding['binding'])
            if target in state_targets:
                raise ContractError('Duplicate dynamic state input target.')
            state_targets.add(target)
    elif mode=='iterative':
        groups=record_list(schedule.get('feedback_groups'),'Feedback groups')
        if not groups:
            raise ContractError('Iterative scheduling requires declared feedback groups.')
        for group in groups:
            members=group.get('nodes')
            if not isinstance(members,list) or not members or any(n not in nodes for n in members):
                raise ContractError('Invalid feedback group nodes.')
            if type(group.get('max_iterations')) is not int or group['max_iterations']<=0:
                raise ContractError('Feedback group needs an iteration limit.')
            if not 0<_finite(group.get('relaxation'),'Relaxation')<=1:
                raise ContractError('Relaxation must be in (0,1].')
            if _finite(group.get('tolerance'),'Convergence tolerance')<=0:
                raise ContractError('Convergence tolerance must be positive.')
            object_record(group.get('initial_state'),'Feedback initial state')
            object_record(group.get('metric'),'Feedback convergence metric')
        if schedule.get('failure_policy') not in ('stop','retain_last'):
            raise ContractError('Feedback scheduling requires a failure policy.')
    elif mode=='monolithic':
        identifier(schedule.get('solver_id'),'Monolithic solver ID')
        identifier(schedule.get('study_family'),'Monolithic study family')
        if schedule['solver_id'] not in {n['solver_id'] for n in nodes.values()}:
            raise ContractError('Monolithic solver is not a declared graph node.')
    elif mode!='sequential':
        raise ContractError('Unknown coupling scheduling mode.')
    graph['nodes']=list(nodes.values())
    graph['bindings']=edges
    if len(_encoded(graph))>2*1024*1024:
        raise ContractError('Coupling graph exceeds its metadata budget.')
    return graph


def _rotate_components(values,components,matrix):
    if len(components)==1:
        return values
    if components==['x','y','z']:
        return [sum(row[j]*values[j] for j in range(3)) for row in matrix]
    if components==['xx','yy','zz','xy','xz','yz']:
        xx,yy,zz,xy,xz,yz=values
        tensor=((xx,xy,xz),(xy,yy,yz),(xz,yz,zz))
        def transformed(i,j):
            return sum(matrix[i][a]*tensor[a][b]*matrix[j][b] for a in range(3) for b in range(3))
        return [transformed(i,j) for i,j in ((0,0),(1,1),(2,2),(0,1),(0,2),(1,2))]
    raise ContractError('Frame rotation needs a declared Cartesian vector or symmetric tensor convention.')


def identity_transfer(field,values,transfer,target_mesh,registry):
    """Validate exact entity identity, convert units, and optionally rotate frames."""
    if (field['domain'].get('kind')!='mesh' or field['domain'].get('sha256')!=target_mesh.sha256
            or field['association']!=transfer['association'] or field['frame']!=transfer['source_frame']
            or field.get('layout',{}).get('kind','dense')!='dense' or field.get('layout',{}).get('validity')
            or field.get('auxiliary')):
        raise ContractError('Identity transfer requires the exact dense field discretization and frame.')
    count=target_mesh.node_count if field['association']=='node' else target_mesh.manifest['elements']['count']
    if field['association'] not in ('node','element','integration_point') or field['shape'][0]!=count:
        raise ContractError('Identity transfer cannot establish entity count for this field.')
    if field['axes'][0]['kind']!='entity':
        raise ContractError('Identity transfer requires a leading entity axis.')
    if transfer.get('sampling'):
        raise ContractError('Identity transfer does not resample independent axes.')
    matrix=transfer.get('rotation')
    if matrix is not None:
        _rotation(matrix)
    width=len(field['components'])
    complex_data=field['dtype'].startswith('c')
    if complex_data and (registry.unit(field['unit']).offset or registry.unit(transfer['unit']).offset):
        raise ContractError('Complex fields cannot use affine unit conversions.')
    result=array(values.typecode)
    stride=width*(2 if complex_data else 1)
    for offset in range(0,len(values),stride):
        parts=[]
        for part in range(2 if complex_data else 1):
            converted=[registry.convert(values[offset+j*(2 if complex_data else 1)+part],
                                        field['unit'],transfer['unit']) for j in range(width)]
            if matrix is not None:
                converted=_rotate_components(converted,field['components'],matrix)
            parts.append(converted)
        result.extend(v for pair in zip(*parts) for v in pair)
    metadata={**field,'unit':transfer['unit'],'frame':transfer['target_frame']}
    metadata.pop('file',None); metadata.pop('sha256',None)
    return metadata,result,{'method':'identity','unmapped_entities':0,'conservation':'entity_identity',
                            'source_mesh_sha256':target_mesh.sha256,'target_mesh_sha256':target_mesh.sha256}


def _state_analysis(node,state,schedule,registry):
    definition=deepcopy(node['analysis'])
    for binding in schedule.get('state_inputs',[]):
        if binding['node']!=node['id']:
            continue
        target=next(b for b in definition['inputs'] if b['id']==binding['binding'])
        value=object_record(state.get(binding['state_key']),'Dynamic state quantity')
        if value.get('quantity')!=target['data']['quantity'] or value.get('quantity_revision',1)!=target['data'].get('quantity_revision',1):
            raise ContractError('Dynamic state quantity differs from its input binding.')
        target['data']={**value,'kind':value.get('kind','constant')}
    return validate_analysis(definition,registry)


def _run_graph(graph,registry,mesh_catalog,directory,limits,operators,state,catalog,*,cancelled=None,deadline):
    nodes={node['id']:node for node in graph['nodes']}
    outputs={}
    transfers=[]
    for name in graph['order']:
        if cancelled and cancelled():
            raise ContractError('Coupling execution cancelled.')
        remaining=deadline-monotonic()
        if remaining<=0:
            raise ContractError('Coupling time budget exhausted.')
        node=nodes[name]
        definition=_state_analysis(node,state,graph['schedule'],registry.quantities)
        meshes={m['id']:mesh_catalog[m['sha256']] for m in definition['meshes']}
        dependencies=catalog
        for binding in graph['bindings']:
            if binding['target']['node']!=name:
                continue
            source=outputs[binding['source']['node']]
            field_id=binding['source']['port']
            _,manifest,values=read_result(source['result_path'],field_ids=[field_id],
                expected_sha256=source['result_sha256'],max_bytes=limits.file_mib*1024*1024)
            field=field_descriptor(manifest,field_id)
            source_node=nodes[binding['source']['node']]
            source_study=next(s for s in registry.adapter(source_node['solver_id']).capabilities().studies
                              if s.id==source_node['analysis']['study_family'])
            port=next(p for p in source_study.outputs if p.id==field_id)
            if (manifest['status']!='completed' or field['quantity']!=port.quantity
                    or field.get('quantity_revision',1)!=port.quantity_revision or field['association']!=port.association):
                raise ContractError('Actual source field differs from its advertised output port.')
            transform=binding.get('quantity_transform')
            data=values[field_id]
            transform_diagnostics=None
            if transform:
                if transform not in operators.quantity_transforms:
                    raise ContractError('Quantity transformation is not registered for execution.')
                field,data,transform_diagnostics=operators.quantity_transforms[transform](field,data,binding,
                                                                                        registry.quantities)
            target=binding['target']['binding']
            mesh=meshes[target['target']['mesh']]
            method=binding['transfer']['method']
            if method not in operators.transfers:
                raise ContractError('Requested field transfer method is unavailable.')
            mapped,data,diagnostics=operators.transfers[method](field,data,binding['transfer'],mesh,
                                                                 registry.quantities)
            if mapped['domain'].get('sha256')!=mesh.sha256 or mapped['association']!=binding['transfer']['association']:
                raise ContractError('Transferred field does not match the destination discretization.')
            if binding['transfer']['conservation']=='required' and method!='identity':
                residual=_finite(diagnostics.get('conservation_residual'),'Conservation residual')
                if diagnostics.get('unmapped_entities')!=0 or abs(residual)>binding['transfer']['conservation_tolerance']:
                    raise ContractError('Conservative transfer exceeds its declared tolerance or leaves unmapped entities.')
            transfer_path=directory/('transfer-'+uuid4().hex+'.zip')
            mapped['domain']={**mapped['domain'],'id':target['target']['mesh']}
            receipt={'schema':'mcpfreecad.fem.result.v1','id':binding['id'],
                     'analysis_sha256':_identity(binding),'status':'completed',
                     'backend':{'id':'coupling_transfer','version':'1','adapter_revision':'1'},
                     'fields':[mapped],'diagnostics':diagnostics,'source_result_sha256':source['result_sha256']}
            digest=write_result(transfer_path,receipt,{mapped['id']:data},registry.quantities,
                                max_bytes=limits.file_mib*1024*1024)
            dependencies[digest]=transfer_path
            catalog[digest]=transfer_path
            definition['inputs'].append({**target,'data':{'kind':'field','quantity':mapped['quantity'],
                'quantity_revision':mapped.get('quantity_revision',1),'unit':mapped['unit'],
                'result_sha256':digest,'field':mapped['id']}})
            transfers.append({'binding':binding['id'],'source_result_sha256':source['result_sha256'],
                              'result_sha256':digest,'artifact':transfer_path.name,'diagnostics':diagnostics,
                              'quantity_transformation':transform_diagnostics})
        run_directory=directory/('node-'+str(len(outputs)))
        receipt=registry.run(node['solver_id'],definition,meshes,run_directory,
                             RunLimits(min(limits.timeout_seconds,max(1,int(remaining))),limits.memory_mib,limits.file_mib),
                             cancelled=cancelled,dependencies=dependencies)
        if receipt['status']!='completed':
            raise ContractError(f'Coupling node {name} did not complete: {receipt["status"]}.')
        artifact=Path(receipt['result_path']).resolve()
        if not artifact.is_relative_to(run_directory.resolve()):
            raise ContractError('Solver result is outside its owned run directory.')
        _,manifest,_=read_result(artifact,expected_sha256=receipt['result_sha256'],max_bytes=limits.file_mib*1024*1024)
        if manifest['status']!='completed':
            raise ContractError('Solver returned a noncompleted result artifact.')
        outputs[name]=receipt
        catalog[receipt['result_sha256']]=artifact
    return outputs,transfers


def _preflight(graph,registry,mesh_catalog,state):
    for node in graph['nodes']:
        definition=_state_analysis(node,state,graph['schedule'],registry.quantities)
        study=next(s for s in registry.adapter(node['solver_id']).capabilities().studies
                   if s.id==definition['study_family'])
        for binding in graph['bindings']:
            if binding['target']['node']!=node['id']:
                continue
            target=binding['target']['binding']
            port=next(p for p in study.inputs if p.id==target['port'])
            definition['inputs'].append({**target,'data':{'kind':'field','quantity':port.quantity,
                'quantity_revision':port.quantity_revision,'unit':binding['transfer']['unit'],
                'result_sha256':'0'*64,'field':binding['source']['port']}})
        try:
            meshes={m['id']:mesh_catalog[m['sha256']] for m in definition['meshes']}
        except KeyError as error:
            raise ContractError('Coupling mesh artifact is unavailable.') from error
        registry.validate(node['solver_id'],definition,meshes)


def run_coupling(graph,registry,mesh_catalog,directory,limits=RunLimits(),*,operators=None,cancelled=None,
                 collect_steps=True,dependencies=None):
    """Execute or resume sequential and explicit time-stepped coupling."""
    import fcntl

    operators=operators or CouplingOperators()
    graph=validate_graph(graph,registry)
    schedule=graph['schedule']
    mode=schedule['mode']
    if mode not in ('sequential','time_stepped'):
        raise ContractError('Declared coupling schedule is not yet executable.')
    for binding in graph['bindings']:
        if binding['transfer']['method'] not in operators.transfers:
            raise ContractError('Requested field transfer method is unavailable.')
        if binding.get('quantity_transform') and binding['quantity_transform'] not in operators.quantity_transforms:
            raise ContractError('Requested quantity transformation is unavailable.')
    if mode=='time_stepped':
        advance=operators.advancers.get(schedule['advancement_operator'])
        if advance is None or schedule.get('subcycles',1)!=1 or schedule.get('interpolation','none')!='none':
            raise ContractError('Requested time advancement or interpolation is unavailable.')
        times=[registry.quantities.convert(t,schedule['unit'],'s') for t in schedule['times']]
        state=deepcopy(schedule['initial_state'])
    else:
        advance=None
        times=[None]
        state={}
    catalog=dict(dependencies or {})
    _preflight(graph,registry,mesh_catalog,state)
    directory=Path(directory).resolve()
    directory.mkdir(parents=True,exist_ok=True)
    with (directory/'coupling.lock').open('a+b') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ContractError('Coupling run is already active.') from error
        return _run_locked(graph,registry,mesh_catalog,directory,limits,operators,cancelled,times,state,advance,collect_steps,catalog)


def _prune_catalog(catalog,external,state):
    """Keep dependency references for the current state and explicit inputs."""
    keep=set(external)
    def visit(value):
        if isinstance(value,dict):
            if value.get('kind')=='field':
                keep.add(value.get('result_sha256'))
            for item in value.values():
                visit(item)
        elif isinstance(value,list):
            for item in value:
                visit(item)
    visit(state)
    for digest in list(catalog):
        if digest not in keep:
            del catalog[digest]


def _run_locked(graph,registry,mesh_catalog,directory,limits,operators,cancelled,times,state,advance,collect_steps,catalog):
    identity=_identity(graph)
    specification=directory/'coupling.json'
    if specification.exists():
        if _identity(json.loads(specification.read_bytes()))!=identity:
            raise ContractError('Coupling resume requires the identical graph.')
    else:
        _atomic_json(specification,graph)
    limit_path=directory/'limits.json'
    if limit_path.exists():
        if json.loads(limit_path.read_bytes())!=asdict(limits):
            raise ContractError('Coupling resume requires identical resource limits.')
    else:
        _atomic_json(limit_path,asdict(limits))
    prior_status=json.loads((directory/'status.json').read_bytes()) if (directory/'status.json').exists() else None
    committed=directory/'steps'
    committed.mkdir(exist_ok=True)
    steps=[]
    count=0
    previous=identity
    elapsed=0.
    prior_hash=identity
    external=set(catalog)
    for index,path in enumerate(sorted(committed.glob('*.json'))):
        step=json.loads(path.read_bytes())
        digest=step.pop('record_sha256',None)
        if (path.name!=f'{index:06d}.json' or index>=len(times) or step['index']!=index
                or step['time_s']!=times[index] or step['state']!=state
                or step['previous_sha256']!=previous or _identity(step)!=digest):
            raise ContractError('Committed coupling step identity differs.')
        for receipt in step['outputs'].values():
            artifact=(directory/receipt['artifact']).resolve()
            if not artifact.is_relative_to(directory):
                raise ContractError('Coupling result is outside its run directory.')
            read_result(artifact,expected_sha256=receipt['result_sha256'],max_bytes=limits.file_mib*1024*1024)
            catalog[receipt['result_sha256']]=artifact
        for transfer in step['transfers']:
            artifact=(directory/transfer['artifact']).resolve()
            if not artifact.is_relative_to(directory):
                raise ContractError('Coupling transfer is outside its run directory.')
            read_result(artifact,expected_sha256=transfer['result_sha256'],max_bytes=limits.file_mib*1024*1024)
            catalog[transfer['result_sha256']]=artifact
        for field in step.get('state_artifacts',[]):
            artifact=(directory/field['artifact']).resolve()
            if not artifact.is_relative_to(directory):
                raise ContractError('Coupling state artifact is outside its run directory.')
            read_result(artifact,expected_sha256=field['sha256'],max_bytes=limits.file_mib*1024*1024)
            catalog[field['sha256']]=artifact
        previous=digest
        step['record_sha256']=digest
        if collect_steps:
            steps.append(step)
        count+=1
        if prior_status and count==prior_status.get('step_count'):
            prior_hash=digest
        state=step['next_state']
        _prune_catalog(catalog,external,state)
        elapsed+=step['elapsed_seconds']
    if prior_status and (type(prior_status.get('step_count')) is not int
            or not 0<=prior_status['step_count']<=count or prior_status.get('journal_sha256')!=prior_hash
            or prior_status.get('graph_sha256')!=identity):
        raise ContractError('Coupling journal differs from its previous terminal status.')
    # Failed attempts remain independently inspectable; their elapsed time
    # also consumes the original execution budget.
    for path in directory.glob('step-*/failure.json'):
        elapsed+=json.loads(path.read_bytes())['elapsed_seconds']
    deadline=monotonic()+max(0.,limits.timeout_seconds-elapsed)
    status='completed'
    reason=None
    for index in range(count,len(times)):
        time=times[index]
        if cancelled and cancelled():
            status='cancelled'; reason='cancelled before coupling step'; break
        if monotonic()>=deadline:
            status='failed'; reason='Coupling time budget exhausted.'; break
        step_directory=directory/f'step-{index:06d}-{uuid4().hex}'
        step_directory.mkdir()
        start=monotonic()
        try:
            outputs,transfers=_run_graph(graph,registry,mesh_catalog,step_directory,limits,operators,state,catalog,
                                         cancelled=cancelled,deadline=deadline)
            dt=times[index+1]-time if index+1<len(times) else None
            advanced=advance(deepcopy(state),outputs,time,dt,registry.quantities,
                             {'directory':step_directory,'limits':limits,'cancelled':cancelled}) if dt is not None else state
            state_artifacts=[]
            if isinstance(advanced,AdvancedState):
                next_state=advanced.state
                for digest,path in advanced.artifacts.items():
                    artifact=Path(path).resolve()
                    if not artifact.is_relative_to(step_directory.resolve()):
                        raise ContractError('New state artifacts must stay inside the owned coupling step.')
                    _,manifest,_=read_result(artifact,expected_sha256=digest,max_bytes=limits.file_mib*1024*1024)
                    if manifest['status']!='completed':
                        raise ContractError('Advanced state artifact must be complete.')
                    catalog[digest]=artifact
                    state_artifacts.append({'sha256':digest,'artifact':str(artifact.relative_to(directory))})
            else:
                next_state=advanced
            object_record(next_state,'Advanced dynamic state')
            for value in next_state.values():
                if isinstance(value,dict) and value.get('kind')=='field':
                    digest=value.get('result_sha256')
                    if digest not in catalog:
                        raise ContractError('Advanced state field artifact is unavailable.')
                    _,manifest,_=read_result(catalog[digest],expected_sha256=digest,max_bytes=limits.file_mib*1024*1024)
                    field=field_descriptor(manifest,value.get('field'))
                    if (manifest['status']!='completed' or field['quantity']!=value.get('quantity')
                            or field.get('quantity_revision',1)!=value.get('quantity_revision',1)
                            or field['unit']!=value.get('unit')):
                        raise ContractError('Advanced state field differs from its typed reference.')
            if dt is not None:
                _preflight(graph,registry,mesh_catalog,next_state)
            portable={}
            for name,receipt in outputs.items():
                portable[name]={**{k:v for k,v in receipt.items() if k!='result_path'},
                                'artifact':str(Path(receipt['result_path']).resolve().relative_to(directory))}
            for transfer in transfers:
                transfer['artifact']=str((step_directory/transfer['artifact']).relative_to(directory))
            step={'index':index,'time_s':time,'dt_s':dt,'state':state,'next_state':next_state,
                  'outputs':portable,'transfers':transfers,'state_artifacts':state_artifacts,'status':'completed',
                  'elapsed_seconds':monotonic()-start,'previous_sha256':previous}
            previous=_identity(step)
            step['record_sha256']=previous
            _atomic_json(committed/f'{index:06d}.json',step)
            if collect_steps:
                steps.append(step)
            count+=1
            state=next_state
            _prune_catalog(catalog,external,state)
        except (ContractError,OSError,ValueError,RuntimeError,KeyError,ArithmeticError) as error:
            status='cancelled' if cancelled and cancelled() else 'failed'
            reason=str(error)
            _atomic_json(step_directory/'failure.json',{'index':index,'time_s':time,'status':status,
                                                       'reason':reason,'state':state,
                                                       'elapsed_seconds':monotonic()-start})
            break
    receipt={'schema':'mcpfreecad.fem.coupling_result.v1','graph_sha256':identity,
             'status':status,'reason':reason,'step_count':count,'final_state':state,'journal_sha256':previous}
    _atomic_json(directory/'status.json',receipt)
    return {**receipt,'steps':steps} if collect_steps else receipt
