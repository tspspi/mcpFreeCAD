"""Render immutable study candidates into reproducible, owner-scoped frame sequences."""

from base64 import b64encode
from hashlib import file_digest
import json
import re
from math import isfinite
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from . import bridge, study_bridge
from .cad_study import _apply_cad, _hash
from .contracts import identifier
from .quantities import ContractError, standard_registry
from .results import read_result
from .studies import _atomic_json
from .inspection import select_display_axes
from .slices import _plane, prepare_slice
from .visualization import (apply_camera, camera_state, capture_overlay, create_overlay,
                            prepare_overlay, _camera_description)
from ..volume_mesh.handoff import read_native
from ..volume_mesh.runtime import _snapshot, MAX_BREP_BYTES


COMMANDS=frozenset({'start_fem_study_frames','get_fem_study_frames_status','get_fem_study_frame',
                    'read_fem_study_frame_chunk','cancel_fem_study_frames'})
_ORIENTATIONS={'isometric':'viewAxonometric','front':'viewFront','back':'viewRear',
               'top':'viewTop','bottom':'viewBottom','left':'viewLeft','right':'viewRight'}


def validate_visualization(record):
    if not isinstance(record,dict) or record.get('kind') not in ('cad','fem'):
        raise ContractError('Choose CAD or FEM study frame visualization.')
    allowed={'kind','width','height','orientation','camera','field_id','component','display_unit',
             'value_range','deformation_scale','complex_projection','wireframe','candidate_indices',
             'max_frames','timeout_seconds','max_bytes','axis_selection','plane','max_triangles','mode_amplitude_mm'}
    if set(record)-allowed:
        raise ContractError('Unknown study visualization option.')
    config=dict(record)
    width,height=config.get('width',1200),config.get('height',900)
    if (type(width) is not int or type(height) is not int or width<320 or height<240
            or width>4096 or height>4096 or width*height>4194304):
        raise ContractError('Study frame dimensions are outside the rendering budget.')
    camera=config.get('camera')
    orientation=config.get('orientation')
    if camera is not None:
        _camera_description(camera)
        if orientation is not None:
            raise ContractError('Choose either a fixed camera or an orientation.')
    elif orientation is None:
        orientation='isometric'
    if orientation is not None and orientation not in _ORIENTATIONS:
        raise ContractError('Unknown study frame orientation.')
    if config['kind']=='fem':
        identifier(config.get('field_id'),'Visualization field ID')
        scale=config.get('deformation_scale',0.)
        if type(scale) not in (int,float) or not isfinite(scale):
            raise ContractError('Deformation scale must be finite.')
        config['deformation_scale']=scale
        amplitude=config.get('mode_amplitude_mm')
        if amplitude is not None and (type(amplitude) not in (int,float) or not isfinite(amplitude) or scale):
            raise ContractError('Choose finite mode amplitude or displacement scale.')

        selection=config.get('axis_selection')
        if selection is not None and (not isinstance(selection,dict) or any(
                not isinstance(k,str) or type(v) is not int or v<0 for k,v in selection.items())):
            raise ContractError('Frame axis selection requires nonnegative integer indices.')
        if 'plane' in config:
            _plane(config['plane'])
            count=config.get('max_triangles',200000)
            if type(count) is not int or not 1<=count<=1000000:
                raise ContractError('Frame slice triangle limit is outside its budget.')
        elif 'max_triangles' in config:
            raise ContractError('A triangle budget requires a frame slice plane.')
        limits=config.get('value_range')
        if limits is not None and (not isinstance(limits,list) or len(limits)!=2
                or any(type(v) not in (int,float) or not isfinite(v) for v in limits) or limits[0]>limits[1]):
            raise ContractError('Color range must contain two ordered finite values.')
    elif any(k in config for k in ('field_id','component','display_unit','value_range','deformation_scale','complex_projection','axis_selection','plane','max_triangles','mode_amplitude_mm')):
        raise ContractError('CAD-only frames cannot select a numerical field.')
    if type(config.get('wireframe',False)) is not bool:
        raise ContractError('Wireframe selection must be boolean.')
    indices=config.get('candidate_indices')
    if indices is not None and (not isinstance(indices,list) or not indices or len(indices)>10000
            or any(type(i) is not int or not 0<=i<10000 for i in indices)):
        raise ContractError('Candidate indices must be a bounded ordered list.')
    for name,default,maximum in (('max_frames',1000,10000),('timeout_seconds',300,604800),
                                 ('max_bytes',128*1024*1024,2**40)):
        value=config.get(name,default)
        if type(value) is not int or not 1<=value<=maximum:
            raise ContractError(f'{name} is outside the study frame budget.')
        config[name]=value
    config.update(width=width,height=height,orientation=orientation,wireframe=config.get('wireframe',False))
    return config


def _result_display(row,config,params,value_range=None):
    run=row.get('analysis_run')
    if not run or run['status']!='completed':
        raise ContractError('Candidate has no completed numerical result.')
    path,receipt=bridge._result(bridge._run_directory({**params,'run_id':run['run_id']}))
    if receipt['sha256']!=run['result_sha256']:
        raise ContractError('Candidate result identity differs.')
    field_id=config['field_id']
    selected=[field_id]
    if config['deformation_scale'] and field_id!='displacement':
        selected.append('displacement')
    if config.get('mode_amplitude_mm') is not None and field_id!='mode_shape': selected.append('mode_shape')
    _,manifest,values=read_result(path,field_ids=selected,expected_sha256=receipt['sha256'],
                                  max_bytes=receipt['max_decoded_bytes'])
    fields={f['id']:f for f in manifest['fields']}
    fields,values,axis_receipt=select_display_axes(fields,values,selected,config.get('axis_selection'))
    domain=fields[field_id]['domain']
    mesh_hash=row['mesh']['artifacts']['native']['sha256']
    if domain.get('kind')!='mesh' or domain.get('sha256')!=mesh_hash:
        raise ContractError('Candidate field mesh identity differs.')
    _,mesh_directory=bridge._directories(params)
    mesh=read_native(mesh_directory/(mesh_hash+'.zip'),expected_sha256=mesh_hash)
    points,scalars,metadata=prepare_overlay(mesh,manifest,fields,values,field_id,
        component=config.get('component'),display_unit=config.get('display_unit'),
        complex_projection=config.get('complex_projection'),value_range=value_range,
        deformation_scale=config['deformation_scale'],mode_amplitude_mm=config.get('mode_amplitude_mm'))
    if axis_receipt: metadata['axis_selection']=axis_receipt
    if 'plane' in config:
        mesh,points,scalars,metadata=prepare_slice(mesh,points,scalars,metadata,config['plane'],
                                                  max_triangles=config.get('max_triangles',200000))
    return mesh,points,scalars,metadata


def _cad_capture(document,gui,obj,destination,config,camera,row,annotation):
    from PySide import QtGui

    view=gui.getDocument(document.Name).activeView()
    get_animation=getattr(view,'isAnimationEnabled',None)
    set_animation=getattr(view,'setAnimationEnabled',None)
    animated=bool(get_animation()) if callable(get_animation) and callable(set_animation) else None
    width,height=config['width'],config['height']
    raw=destination.with_suffix('.raw.png')
    band=92
    try:
        if animated is not None:
            set_animation(False)
        for item in document.Objects:
            if item.ViewObject is not None:
                item.ViewObject.Visibility=item.Name==obj.Name
        if camera is None:
            getattr(view,_ORIENTATIONS[config['orientation']])()
            view.fitAll()
        else:
            apply_camera(view,camera)
        gui.updateGui()
        captured=camera_state(view)
        view.saveImage(str(raw),width,height-band,'White')
        source=QtGui.QImage(str(raw))
        if source.isNull():
            raise ContractError('FreeCAD returned an empty CAD frame.')
        output=QtGui.QImage(width,height,QtGui.QImage.Format_RGB32)
        output.fill(QtGui.QColor('white'))
        painter=QtGui.QPainter(output)
        try:
            painter.drawImage(0,0,source)
            painter.setPen(QtGui.QColor('#203040'))
            painter.setFont(QtGui.QFont('Sans Serif',10))
            painter.drawText(16,height-band+20,f'CAD candidate {row["index"]}')
            painter.drawText(16,height-band+40,annotation)
        finally:
            painter.end()
        if not output.save(str(destination),'PNG'):
            raise ContractError('Could not save CAD study frame.')
        return {'camera':captured,'width':width,'height':height}
    finally:
        raw.unlink(missing_ok=True)
        if animated is not None:
            set_animation(animated)


def _union_bounds(bounds,other):
    if other is None:
        return bounds
    if bounds is None:
        return list(other)
    return [min(bounds[i],other[i]) for i in range(3)]+[max(bounds[i],other[i]) for i in range(3,6)]


def _point_bounds(points):
    low=[min(points[i::3]) for i in range(3)]
    high=[max(points[i::3]) for i in range(3)]
    return low+high


def _fit_camera(document,gui,app,bounds,orientation):
    """Fit the common sequence extent once; remove the temporary fit geometry."""
    import Part

    view=gui.getDocument(document.Name).activeView()
    box=document.addObject('Part::Feature','FEMFrameFitBounds')
    get_animation=getattr(view,'isAnimationEnabled',None)
    set_animation=getattr(view,'setAnimationEnabled',None)
    animated=bool(get_animation()) if callable(get_animation) and callable(set_animation) else None
    try:
        dimensions=[max(bounds[i+3]-bounds[i],1e-6) for i in range(3)]
        box.Shape=Part.makeBox(*dimensions,app.Vector(*bounds[:3]))
        document.recompute()
        for item in document.Objects:
            if item.ViewObject is not None:
                item.ViewObject.Visibility=item.Name==box.Name
        if animated is not None:
            set_animation(False)
        getattr(view,_ORIENTATIONS[orientation])()
        view.fitAll()
        gui.updateGui()
        return camera_state(view)
    finally:
        document.removeObject(box.Name)
        if animated is not None:
            set_animation(animated)


def _capture(study_dir,sequence,spec,row,config,camera,display,destination,app,gui,owner,bounds):
    # Verify the evaluated source identity, then display its exact retained
    # geometry or its immutable numerical mesh. Repeating a complex OCCT
    # Boolean expression can produce a different BREP serialization.
    snapshot=study_dir/'model.FCStd'
    if _hash(snapshot)!=row['model_sha256'] or row['model_sha256']!=spec['snapshot_sha256']:
        raise ContractError('Candidate model snapshot identity differs.')
    previous=getattr(app,'ActiveDocument',None)
    previous_name=previous.Name if previous is not None else None
    document=None
    with TemporaryDirectory(dir=sequence) as temporary:
        try:
            if config['kind']=='fem':
                mesh,points,scalars,metadata=display
                if mesh.manifest['source'].get('brep_sha256')!=row['geometry_sha256']:
                    raise ContractError('Result mesh geometry identity differs from the evaluated candidate.')
                document=app.newDocument('FEMStudyFrame')
                geometry_source='immutable_result_mesh'
            elif row.get('geometry_artifact'):
                import Part
                artifact=row['geometry_artifact']
                identity=artifact['sha256']
                if identity!=row['geometry_sha256'] or not re.fullmatch(r'[0-9a-f]{64}',identity):
                    raise ContractError('Retained CAD geometry identity differs.')
                brep=study_dir/'geometry'/(identity+'.brep')
                if (not brep.is_file() or brep.stat().st_size!=artifact['size_bytes']
                        or not 0<brep.stat().st_size<=MAX_BREP_BYTES or _hash(brep)!=identity):
                    raise ContractError('Retained CAD geometry bytes differ.')
                shape=Part.Shape()
                shape.read(str(brep))
                if shape.isNull() or not shape.isValid():
                    raise ContractError('Retained CAD geometry is invalid.')
                document=app.newDocument('FEMStudyFrame')
                obj=document.addObject('Part::Feature','EvaluatedGeometry')
                obj.Shape=shape
                document.recompute()
                geometry_source='retained_brep'
            else:
                # Compatibility with old CAD-only journals that predate
                # retained BREP artifacts; never weaken their identity gate.
                model=Path(temporary)/'model.FCStd'
                shutil.copyfile(snapshot,model)
                document=app.openDocument(str(model))
                registry=standard_registry()
                for variable in spec['variables']:
                    if variable['target']['kind']=='cad_property':
                        _apply_cad(document,variable,row['parameters'][variable['id']],registry)
                document.recompute()
                obj=document.getObject(spec['model']['object'])
                brep=Path(temporary)/'geometry.brep'
                _snapshot(brep,document,obj.Name,app.Vector)
                if not 0<brep.stat().st_size<=MAX_BREP_BYTES or _hash(brep)!=row['geometry_sha256']:
                    raise ContractError('Rendered CAD geometry differs from the evaluated candidate.')
                geometry_source='recomputed_brep'
            units={variable['id']:variable['unit'] for variable in spec['variables']}
            annotation=', '.join(f'{key}={value:g} {units[key]}' for key,value in row['parameters'].items())
            if camera is None and bounds is not None:
                camera=_fit_camera(document,gui,app,bounds,config['orientation'])
            if config['kind']=='cad':
                captured=_cad_capture(document,gui,obj,destination,config,camera,row,annotation)
            else:
                overlay=create_overlay(document,mesh,points,scalars,metadata,owner,
                    row['analysis_run']['run_id'],row['analysis_run']['result_sha256'],
                    wireframe=config['wireframe'])
                captured=capture_overlay(document,gui,overlay['overlay_id'],owner,destination,
                    width=config['width'],height=config['height'],
                    orientation=config['orientation'] if camera is None else None,camera=camera,
                    annotation=f'Candidate {row["index"]}: {annotation}')
            return {**captured,'camera_reference':camera or captured['camera'],'geometry_source':geometry_source}
        finally:
            if document is not None:
                app.closeDocument(document.Name)
            if previous_name is not None and previous_name in app.listDocuments():
                app.setActiveDocument(previous_name)


def _frame_record(row,index,config):
    return {'schema':'mcpfreecad.fem.study_frame.v1','index':index,'candidate_index':row['index'],
            'candidate_status':row['status'],'parameters':row['parameters'],
            'candidate_sha256':row['record_sha256'],'model_sha256':row.get('model_sha256'),
            'geometry_sha256':row.get('geometry_sha256'),'kind':config['kind'],
            'mesh_sha256':row.get('mesh',{}).get('artifacts',{}).get('native',{}).get('sha256'),
            'result_sha256':row.get('analysis_run',{}).get('result_sha256'),
            'run_id':row.get('analysis_run',{}).get('run_id')}


def _render(study_dir,sequence,config,rows,params,app,gui,on_cad_thread,cancel,budget):
    state={'status':'running','sequence_id':sequence.name,'frame_count':0,'rendered_count':0,'byte_length':0}
    directory=sequence/'frames'
    camera=config.get('camera')
    deadline=monotonic()+config['timeout_seconds']
    ranges={}
    bounds=None
    bad={}
    common=config.get('value_range')
    try:
        directory.mkdir()
        spec=study_bridge._read(study_dir/'request.json')['specification']
        if config['kind']=='fem':
            signature=None
            for index,row in enumerate(rows):
                if cancel.is_set() or monotonic()>=deadline:
                    break
                if row['status']!='completed':
                    continue
                display=None
                try:
                    display=_result_display(row,config,params)
                    metadata=display[3]
                    bounds=_union_bounds(bounds,_point_bounds(display[1]))
                    del display
                    current=tuple(metadata[key] for key in ('quantity','component','display_unit','frame',
                                                         'display_association','display_method','complex_projection'))
                    if signature is not None and current!=signature:
                        raise ContractError('Field semantics differ between study candidates.')
                    signature=current
                    ranges[index]=metadata['actual_display_range']
                except (ContractError,OSError,ValueError,RuntimeError) as error:
                    bad[index]=str(error)
            if common is None and ranges:
                common=[min(r[0] for r in ranges.values()),max(r[1] for r in ranges.values())]
        else:
            for row in rows:
                if row['status']=='completed':
                    bounds=_union_bounds(bounds,row.get('geometry_bounds_mm'))
        state['value_range']=common
        state['fit_bounds_mm']=bounds
        for index,row in enumerate(rows):
            frame=_frame_record(row,index,config)
            destination=directory/f'{index:06d}.png'
            if row['status']!='completed':
                frame.update(status='missing',reason='Candidate did not complete.')
            elif cancel.is_set() or monotonic()>=deadline:
                frame.update(status='missing',reason='Rendering cancelled or timed out.')
            elif state['byte_length']>=budget:
                frame.update(status='missing',reason='Frame artifact budget exhausted.')
            elif index in bad:
                frame.update(status='missing',reason=bad[index])
            elif config['kind']=='fem' and index not in ranges:
                frame.update(status='missing',reason='Field range was not assessed.')
            else:
                display=None
                try:
                    display=_result_display(row,config,params,common) if config['kind']=='fem' else None
                    captured=on_cad_thread(lambda:_capture(study_dir,sequence,spec,row,config,camera,
                        display,destination,app,gui,params['mesh_owner'],bounds))
                    size=destination.stat().st_size
                    if size+state['byte_length']>budget:
                        raise ContractError('Frame exceeds remaining artifact budget.')
                    digest=_hash(destination)
                    camera=camera or captured['camera_reference']
                    frame.update(captured,status='rendered',sha256=digest,byte_length=size,
                                 mime_type='image/png',chunk_bytes=bridge._CHUNK_BYTES,
                                 chunk_count=(size+bridge._CHUNK_BYTES-1)//bridge._CHUNK_BYTES)
                    state['rendered_count']+=1
                    state['byte_length']+=size
                except (ContractError,OSError,ValueError,RuntimeError) as error:
                    destination.unlink(missing_ok=True)
                    frame.update(status='missing',reason=str(error))
                finally:
                    del display
            _atomic_json(directory/f'{index:06d}.json',frame)
            state['frame_count']+=1
            state['camera']=camera
            _atomic_json(sequence/'state.json',state)
        state['status']='cancelled' if cancel.is_set() else ('timed_out' if monotonic()>=deadline else 'completed')
    except Exception as error:
        state.update(status='failed',reason=str(error))
    finally:
        try:
            _atomic_json(sequence/'state.json',state)
        finally:
            with bridge._LOCK:
                bridge._ACTIVE.pop(sequence,None)


def _start(study_dir,params,app,gui,on_cad_thread,*,parent_active=False):
    if gui is None or not getattr(app,'GuiUp',False):
        raise ContractError('Study frame rendering requires a FreeCAD GUI.')
    config=validate_visualization(params.get('visualization'))
    state=study_bridge._state(study_dir)
    if parent_active and (study_dir/'status.json').is_file():
        state['study_result']=study_bridge._read(study_dir/'status.json')
    elif state['status']=='running' or 'study_result' not in state:
        raise ContractError('Study frame rendering requires committed candidate results.')
    indices=config.get('candidate_indices')
    if indices is None:
        indices=list(range(state['candidate_count']))
    if not indices or len(indices)>config['max_frames']:
        raise ContractError('Frame sequence exceeds its candidate budget.')
    rows=[study_bridge._candidate(study_dir,index) for index in indices]
    sequences=study_dir/'frame-sequences'
    previous_bytes=sum(path.stat().st_size for path in sequences.glob('*/frames/*.png'))
    spec=study_bridge._read(study_dir/'request.json')['specification']
    remaining=spec['limits']['artifact_bytes']-state['study_result']['artifact_bytes']-previous_bytes
    budget=min(config['max_bytes'],remaining)
    if budget<=0:
        raise ContractError('Study retained artifact budget is exhausted.')
    sequence=sequences/uuid4().hex
    cancel=Event()
    with bridge._LOCK:
        if bridge._ACTIVE and not (parent_active and set(bridge._ACTIVE)=={study_dir}):
            raise ContractError('A FEM run or frame sequence is already active.')
        sequence.mkdir(parents=True)
        _atomic_json(sequence/'configuration.json',config)
        _atomic_json(sequence/'state.json',{'status':'running','sequence_id':sequence.name,
                                           'frame_count':0,'rendered_count':0,'byte_length':0})
        bridge._ACTIVE[sequence]=cancel
        try:
            Thread(target=_render,args=(study_dir,sequence,config,rows,params,app,gui,on_cad_thread,
                                        cancel,budget),daemon=True).start()
        except Exception:
            bridge._ACTIVE.pop(sequence,None)
            raise
    return {'status':'running','study_id':study_dir.name,'sequence_id':sequence.name}


def execute(command,params,app,gui,on_cad_thread):
    study_dir=study_bridge._directory(params)
    if command=='start_fem_study_frames':
        return _start(study_dir,params,app,gui,on_cad_thread)
    sequence_id=params.get('sequence_id')
    if not isinstance(sequence_id,str) or not bridge._RUN_ID.fullmatch(sequence_id):
        raise ContractError('Invalid study frame sequence identifier.')
    sequence=study_dir/'frame-sequences'/sequence_id
    if not (sequence/'state.json').is_file():
        raise ContractError('Study frame sequence is unavailable.')
    if command=='get_fem_study_frames_status':
        state=study_bridge._read(sequence/'state.json')
        with bridge._LOCK:
            if state['status']=='running' and sequence not in bridge._ACTIVE:
                state.update(status='untracked',reason='Frame renderer is no longer tracked.')
        return {**state,'study_id':study_dir.name,'configuration':study_bridge._read(sequence/'configuration.json')}
    if command=='cancel_fem_study_frames':
        with bridge._LOCK:
            event=bridge._ACTIVE.get(sequence)
            if event is not None:
                event.set()
        return {'cancellation_requested':event is not None}
    index=params.get('index')
    if type(index) is not int or not 0<=index<10000:
        raise ContractError('Invalid study frame index.')
    try:
        frame=study_bridge._read(sequence/'frames'/f'{index:06d}.json')
    except FileNotFoundError as error:
        raise ContractError('Study frame is unavailable.') from error
    path=sequence/'frames'/f'{index:06d}.png'
    if command=='get_fem_study_frame':
        if frame['status']=='rendered' and frame['byte_length']<=bridge._MAX_INLINE_IMAGE:
            if _hash(path)!=frame['sha256']:
                raise ContractError('Study frame identity differs.')
            frame['data_base64']=b64encode(path.read_bytes()).decode('ascii')
        return frame
    if command=='read_fem_study_frame_chunk':
        chunk=params.get('chunk_index')
        if (frame['status']!='rendered' or params.get('sha256')!=frame['sha256']
                or type(chunk) is not int or not 0<=chunk<frame['chunk_count']):
            raise ContractError('Invalid study frame chunk or identity.')
        with path.open('rb') as stream:
            stream.seek(chunk*bridge._CHUNK_BYTES)
            data=stream.read(bridge._CHUNK_BYTES)
        return {'sha256':frame['sha256'],'chunk_index':chunk,'offset':chunk*bridge._CHUNK_BYTES,
                'size_bytes':len(data),'data_base64':b64encode(data).decode('ascii')}
    raise ContractError('Unsupported study frame command.')
