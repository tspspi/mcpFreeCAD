"""Evaluate a FEM study against an immutable FreeCAD document snapshot."""

from copy import deepcopy
from hashlib import file_digest
import json
from math import floor, isclose
from pathlib import Path
from shutil import rmtree
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from . import bridge
from .adaptation import validate_adaptation, recovery_indicator, refinement_options
from .contracts import object_record, identifier, validate_analysis
from .inspection import summarize
from .quantities import ContractError, standard_registry
from .results import read_result
from .solver_process import RunLimits
from .studies import validate_study, run_study
from ..volume_mesh import runtime
from ..volume_mesh.handoff import read_native
from ..volume_mesh.sweep import MeshError


def _hash(path):
    with path.open('rb') as stream:
        return file_digest(stream,'sha256').hexdigest()


def _directory_size(path):
    return sum(file.stat().st_size for file in path.rglob('*') if file.is_file())


def _save_convergence_receipt(receipt,params):
    run=receipt['analysis_run']
    status={**run,'convergence':{**receipt['convergence'],'iterations':receipt['adaptation']}}
    base,_=bridge._directories(params)
    bridge._save_status(base/run['run_id'],status)
    receipt['analysis_run']=status


def validate_cad_study(record):
    spec = validate_study(record)
    model = object_record(spec.get('model'),'Study model')
    identifier(model.get('object'),'Model object')
    if spec.get('analysis') is not None:
        identifier(model.get('mesh_id'),'Model mesh ID')
        options = object_record(model.get('mesh',{}),'Study mesh settings')
        runtime._options({**options,'formats':['native']})
        if 'adaptation' in model:
            model['adaptation']=validate_adaptation(model['adaptation'])
        solver = object_record(spec.get('solver'),'Study solver')
        identifier(solver.get('id'),'Solver ID')
        RunLimits(**object_record(solver.get('limits',{}),'Solver limits'))
        definition = deepcopy(spec['analysis'])
        if len(definition.get('meshes',[])) != 1 or definition['meshes'][0].get('id') != model['mesh_id']:
            raise ContractError('Initial CAD study requires one declared mesh.')
        definition['meshes'][0]['sha256'] = '0'*64
        validate_analysis(definition,standard_registry())
    if spec.get('analysis') is None and 'adaptation' in model:
        raise ContractError('Adaptive refinement requires a numerical analysis.')
    targets = set()
    for variable in spec['variables']:
        target = variable['target']
        kind = target.get('kind')
        if kind == 'cad_property':
            identifier(target.get('object'),'Parameter object')
            identifier(target.get('property'),'Parameter property')
            key = (kind,target['object'],target['property'])
        elif kind == 'analysis_constant':
            if spec.get('analysis') is None:
                raise ContractError('Analysis parameters require an analysis.')
            identifier(target.get('binding'),'Parameter binding')
            component = target.get('component')
            if component is not None and (type(component) is not int or component < 0):
                raise ContractError('Invalid parameter component index.')
            key = (kind,target['binding'],component)
        else:
            raise ContractError('Unsupported CAD study parameter target.')
        if key in targets:
            raise ContractError('Duplicate parameter target.')
        targets.add(key)
    for metric in spec['metrics']:
        source = metric['source']
        kind = source.get('kind')
        if kind == 'geometry':
            if source.get('measure') not in ('volume','length_x','length_y','length_z'):
                raise ContractError('Unsupported geometry metric.')
        elif kind == 'field_summary':
            if spec.get('analysis') is None:
                raise ContractError('Field metrics require an analysis.')
            identifier(source.get('field_id'),'Metric field')
            if source.get('reduction') not in ('minimum','maximum','mean','rms'):
                raise ContractError('Unsupported field metric reduction.')
        else:
            raise ContractError('Unsupported CAD study metric source.')
    return spec


def _apply_cad(document, variable, value, registry):
    target = variable['target']
    obj = document.getObject(target['object'])
    name = target['property']
    if obj is None or name not in obj.PropertiesList:
        raise ContractError('CAD parameter property is unavailable.')
    if obj.isDerivedFrom('Part::FeaturePython') and getattr(obj,'Proxy',None) is None:
        raise ContractError('Parameterized Python shape has no restored implementation proxy.')
    if any(path == name for path,_ in obj.ExpressionEngine):
        raise ContractError('CAD study cannot replace an existing expression.')
    if obj.getEditorMode(name):
        raise ContractError('CAD parameter must be editable.')
    kind = obj.getTypeIdOfProperty(name)
    if kind in ('App::PropertyLength','App::PropertyDistance'):
        converted = registry.convert(value,variable['unit'],'mm')
    elif kind in ('App::PropertyFloat','App::PropertyFloatConstraint'):
        converted = registry.convert(value,variable['unit'],'1')
    elif kind in ('App::PropertyInteger','App::PropertyIntegerConstraint'):
        converted = registry.convert(value,variable['unit'],'1')
        if converted != int(converted):
            raise ContractError('Integer CAD parameter requires an integer value.')
        converted = int(converted)
    else:
        raise ContractError(f'Unsupported numeric CAD property type {kind}.')
    setattr(obj,name,converted)
    actual = getattr(obj,name)
    actual = getattr(actual,'Value',actual)
    if not isclose(actual,converted,rel_tol=1e-12,abs_tol=1e-12):
        raise ContractError('CAD parameter assignment did not reproduce the requested value.')


def _apply_analysis(definition, variable, value, registry):
    target = variable['target']
    binding = next((b for b in definition['inputs'] if b['id']==target['binding']),None)
    if binding is None or binding['data'].get('kind') != 'constant':
        raise ContractError('Analysis parameter must target an existing constant input.')
    data = binding['data']
    value = registry.convert(value,variable['unit'],data['unit'])
    component = target.get('component')
    if component is None:
        if isinstance(data['value'],list):
            raise ContractError('Multicomponent input needs a component index.')
        data['value'] = value
    elif isinstance(data['value'],list) and component < len(data['value']) and not isinstance(data['value'][component],list):
        data['value'][component] = value
    else:
        raise ContractError('Invalid analysis input component.')


class CandidateEvaluator:
    """Runs inside an isolated FreeCAD process, with one fresh model per candidate."""

    def __init__(self, spec, directory, params, app, part, executable):
        self.spec = validate_cad_study(spec)
        self.directory = Path(directory)
        self.params = params
        self.app, self.part, self.executable = app,part,executable
        self.registry = standard_registry()
        self.snapshot = self.directory/'model.FCStd'
        self.model_sha256 = _hash(self.snapshot)
        if self.spec.get('snapshot_sha256',self.model_sha256) != self.model_sha256:
            raise ContractError('Study model snapshot identity differs.')
        self.spec['snapshot_sha256'] = self.model_sha256
        self.cache = {}
        for path in sorted((self.directory/'candidates').glob('*.json')):
            row = json.loads(path.read_bytes())
            mesh = row.get('mesh')
            if mesh and mesh.get('cache_key'):
                self.cache[mesh['cache_key']] = {'mesh':mesh['mesh'],'artifacts':mesh['artifacts']}

    def __call__(self, parameters, context):
        document = self.app.openDocument(str(self.snapshot))
        receipt = {'status':'invalid','model_sha256':self.model_sha256,'artifact_bytes':0}
        start = monotonic()
        last_completed=None
        try:
            definition = deepcopy(self.spec.get('analysis'))
            for variable in self.spec['variables']:
                value = parameters[variable['id']]
                if variable['target']['kind']=='cad_property':
                    _apply_cad(document,variable,value,self.registry)
                else:
                    _apply_analysis(definition,variable,value,self.registry)
            document.recompute()
            model = self.spec['model']
            obj = document.getObject(model['object'])
            shape = getattr(obj,'Shape',None)
            cad_parameters=any(v['target']['kind']=='cad_property' for v in self.spec['variables'])
            if (obj is not None and cad_parameters and obj.isDerivedFrom('Part::FeaturePython')
                    and getattr(obj,'Proxy',None) is None):
                raise ContractError('Parameterized Python shape has no restored implementation proxy.')
            if obj is not None and any('Invalid' in item.State or 'Error' in item.State
                                       for item in getattr(obj,'OutListRecursive',())):
                raise ContractError('Candidate CAD dependency is invalid after recomputation.')
            if shape is None or shape.isNull() or not shape.isValid() or 'Invalid' in obj.State:
                raise ContractError('Candidate CAD model is invalid.')
            bbox = shape.BoundBox
            geometry = {'volume':{'value':shape.Volume,'unit':'mm3'},
                        'length_x':{'value':bbox.XLength,'unit':'mm'},
                        'length_y':{'value':bbox.YLength,'unit':'mm'},
                        'length_z':{'value':bbox.ZLength,'unit':'mm'}}
            world_shape=shape.copy(False,False)
            if hasattr(obj,'getGlobalPlacement') and hasattr(obj,'Placement'):
                world_shape.Placement=obj.getGlobalPlacement()*obj.Placement.inverse()*world_shape.Placement
            world_box=world_shape.BoundBox
            receipt['geometry_bounds_mm']=[world_box.XMin,world_box.YMin,world_box.ZMin,
                                           world_box.XMax,world_box.YMax,world_box.ZMax]
            receipt['geometry'] = geometry
            receipt['metrics'] = {}
            if definition is not None:
                mesh_options=deepcopy(model.get('mesh',{}))
                adaptation=model.get('adaptation')
                history=[]
                iterations=adaptation['max_iterations'] if adaptation else 1
                convergence={'status':'not_assessed'}
                for iteration in range(iterations):
                    # A cache hit is based on exact BREP, resolved regions and mesh
                    # settings, independent of changes to analysis constants.
                    time_left = floor(context['timeout_seconds']-(monotonic()-start))
                    if time_left < 1:
                        raise ContractError('Insufficient candidate mesh time budget.')
                    result = runtime.execute('generate_fem_volume_mesh',{
                        **mesh_options,**self.params,'object_name':obj.Name,'formats':['native']},
                        lambda name:document,self.part,lambda fn:fn(),app=self.app,reuse_cache=self.cache,
                        cancelled=context['cancelled'],timeout_seconds=time_left,
                        max_artifact_bytes=context['artifact_bytes']-receipt['artifact_bytes'],
                        geometry_directory=self.directory/'geometry')
                    mesh_receipt = result['artifacts']['native']
                    receipt['mesh'] = result
                    receipt['geometry_sha256'] = result['mesh']['source']['brep_sha256']
                    receipt['geometry_artifact']=result['geometry_artifact']
                    if not receipt['geometry_artifact']['reused']:
                        receipt['artifact_bytes']+=receipt['geometry_artifact']['size_bytes']
                    if not result['reused']:
                        receipt['artifact_bytes'] += mesh_receipt['size_bytes']
                    if receipt['artifact_bytes'] > context['artifact_bytes']:
                        raise ContractError('Candidate mesh exceeded remaining artifact budget.')
                    definition['meshes'][0]['sha256'] = mesh_receipt['sha256']
                    definition = validate_analysis(definition,self.registry)
                    solver = self.spec['solver']
                    limits = RunLimits(**solver.get('limits',{}))
                    time_left = floor(context['timeout_seconds']-(monotonic()-start))
                    file_left = (context['artifact_bytes']-receipt['artifact_bytes'])//(1024*1024)
                    if time_left < 1 or file_left < 1:
                        raise ContractError('Insufficient candidate solver budget.')
                    limits = RunLimits(min(limits.timeout_seconds,time_left),limits.memory_mib,
                                       min(limits.file_mib,file_left))
                    analysis_base,mesh_directory = bridge._directories(self.params)
                    run_directory = analysis_base/uuid4().hex
                    run_directory.mkdir(parents=True)
                    bridge._save_status(run_directory,{'run_id':run_directory.name,'status':'running'})
                    class Cancel:
                        def is_set(self):
                            return bool(context['cancelled'] and context['cancelled']())
                    bridge._run(run_directory,mesh_directory,definition,solver['id'],self.executable,limits,Cancel())
                    status = bridge._status(run_directory)
                    run_bytes = _directory_size(run_directory)
                    if run_bytes+receipt['artifact_bytes'] > context['artifact_bytes']:
                        rmtree(run_directory)
                        raise ContractError('Candidate solver artifacts exceeded remaining budget.')
                    receipt['artifact_bytes'] += run_bytes
                    receipt['analysis_run'] = status
                    receipt['analysis'] = definition
                    if status['status'] != 'completed':
                        if last_completed is not None and status['status']!='cancelled':
                            receipt['refinement_failure']={'iteration':iteration,'run':status,'mesh_options':mesh_options}
                            receipt.update(last_completed)
                            receipt['convergence'].update(status='unconverged',reason='solver_failed',
                                                         diagnostic=status.get('reason'))
                            receipt['status']='unconverged'
                            _save_convergence_receipt(receipt,self.params)
                        else:
                            receipt.update(status=status['status'],reason=status.get('reason'))
                        return receipt
                    path, artifact = bridge._result(run_directory)
                    mesh = read_native(mesh_directory/(mesh_receipt['sha256']+'.zip'),
                                       expected_sha256=mesh_receipt['sha256'])
                    if adaptation is None:
                        break
                    field,data=bridge._field_result(path,artifact,adaptation['field_id'])
                    indicator,errors=recovery_indicator(mesh,field,data)
                    item={'iteration':iteration,'mesh_sha256':mesh.sha256,'run_id':status['run_id'],
                          'result_sha256':status['result_sha256'],'mesh_options':deepcopy(mesh_options),
                          'element_count':mesh.manifest['elements']['count'],'relative_indicator':indicator}
                    history.append(item)
                    receipt['adaptation']=history
                    convergence={'status':'unconverged','method':'material_local_component_recovery',
                                 'relative_indicator':indicator,'relative_tolerance':adaptation['relative_tolerance'],
                                 'reason':'iteration_limit'}
                    receipt['convergence']=convergence
                    last_completed=deepcopy({key:receipt[key] for key in ('mesh','geometry_sha256','geometry_artifact','analysis_run','analysis')})
                    if indicator<=adaptation['relative_tolerance']:
                        convergence.update(status='converged',reason='indicator_tolerance')
                        break
                    if iteration+1>=iterations:
                        break
                    mesh_options,marking=refinement_options(mesh,mesh_options,errors,adaptation)
                    item['refinement']=marking
                    if not marking['changed']:
                        convergence['reason']='size_limit'
                        break
                if adaptation is not None and history:
                    _save_convergence_receipt(receipt,self.params)
            if definition is None:
                with TemporaryDirectory(dir=self.directory) as temporary:
                    brep = Path(temporary)/'geometry.brep'
                    runtime._snapshot(brep,document,obj.Name,self.app.Vector)
                    if not 0 < brep.stat().st_size <= runtime.MAX_BREP_BYTES:
                        raise ContractError('Candidate CAD snapshot is outside the geometry budget.')
                    receipt['geometry_sha256'] = _hash(brep)
                    receipt['geometry_artifact']=runtime.retain_geometry(brep,self.directory/'geometry',
                        receipt['geometry_sha256'],context['artifact_bytes']-receipt['artifact_bytes'])
                    if not receipt['geometry_artifact']['reused']:
                        receipt['artifact_bytes']+=receipt['geometry_artifact']['size_bytes']
            for metric in self.spec['metrics']:
                source = metric['source']
                if source['kind']=='geometry':
                    value = geometry[source['measure']]
                else:
                    field, data = bridge._field_result(path,artifact,source['field_id'])
                    summary = summarize(field,data,component=source.get('component'),
                        complex_projection=source.get('complex_projection'),mesh=mesh,region=source.get('region'),
                        axis_selection=source.get('axis_selection'))
                    value = {'value':summary[source['reduction']],'unit':summary['unit']}
                receipt['metrics'][metric['id']] = value
            receipt.update(status='unconverged' if definition is not None and convergence['status']=='unconverged'
                           else 'completed',convergence=convergence if definition is not None else {'status':'not_applicable'})
            return receipt
        except (ContractError,MeshError,OSError,ValueError,RuntimeError) as error:
            interrupted=bool(context['cancelled'] and context['cancelled']())
            if receipt.get('adaptation') and not interrupted:
                if last_completed is not None:
                    receipt.update(last_completed)
                reason='resource_limit' if any(word in str(error).lower() for word in ('budget','limit','timed out')) else 'refinement_failed'
                receipt['convergence'].update(status='unconverged',reason=reason,diagnostic=str(error))
                receipt.update(status='unconverged',reason=str(error))
                if last_completed is not None:
                    _save_convergence_receipt(receipt,self.params)
            else:
                receipt.update(status='cancelled' if interrupted else 'invalid',reason=str(error))
            return receipt
        finally:
            self.app.closeDocument(document.Name)


def run_cad_study(spec, directory, params, app, part, executable, *, cancelled=None):
    evaluator = CandidateEvaluator(spec,directory,params,app,part,executable)
    return run_study(evaluator.spec,directory,evaluator,cancelled=cancelled)
