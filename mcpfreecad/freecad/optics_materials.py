"""Installed optical material models and source-bound per-solid lens assignments."""
import hashlib
import json
import math
import re


MATERIAL_POLICY='optics-material-v1'
SOLID_POLICY='optics-solid-selection-v1'
MAX_METADATA=65536
MAX_SELECTIONS=64


def _plain(value,name,maximum=1024,optional=False):
    if optional and value is None:return None
    if (type(value) is not str or not value.strip() or len(value)>maximum or
            any(ord(c)<32 or c in '<>' for c in value)):
        raise ValueError(name+' requires nonempty plain text within its size limit')
    return value.strip()


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def catalog(module,wavelength_nm=580.):
    from .optics import _number
    wavelength=_number(wavelength_nm,'Material evaluation wavelength',1.,1.e6)
    provider=module.OpticalObject
    getter=getattr(provider,'getMaterials',None)
    evaluate=getattr(provider,'refraction_index_from_sellmeier',None)
    if not callable(getter) or not callable(evaluate):
        raise RuntimeError('Installed OpticsWorkbench has no supported material catalog')
    source=getter()
    if type(source) is not dict or not 1<=len(source)<=256:
        raise ValueError('Installed optical material catalog exceeds its supported size')
    rows=[]
    for name,coefficients in source.items():
        _plain(name,'Installed material name',128)
        if name=='?':continue
        if type(coefficients) not in (tuple,list) or len(coefficients)!=6:
            raise ValueError('Installed material coefficients require six Sellmeier values')
        values=[_number(value,'Sellmeier coefficient',-1.e20,1.e20) for value in coefficients]
        row=dict(name=name,model='installed_sellmeier',coefficients=values,
            coefficient_units=['1','1','1','nm^2','nm^2','nm^2'],
            coefficient_source='target_OpticsWorkbench_OpticalObject.getMaterials',
            validity_range_verified=False)
        try:
            index=_number(float(evaluate(wavelength,values)),'Evaluated refractive index',1.e-6,1.e6)
            row.update(refraction_index=index,evaluation_available=True)
        except (ValueError,TypeError,RuntimeError,ZeroDivisionError,OverflowError):
            row.update(refraction_index=None,evaluation_available=False,
                reason='installed_model_undefined_at_requested_wavelength')
        rows.append(row)
    return dict(wavelength_nm=wavelength,materials=rows,
        supported_models=['constant_index','installed_sellmeier'],
        user_defined_material_requires_explicit_index=True,
        spectral_validity_and_physical_qualification_performed=False)


def _definition(obj):
    return dict(material_name=str(obj.Material),refraction_index_at_580_nm=float(obj.RefractionIndex),
        sellmeier_coefficients=[float(value) for value in obj.Sellmeier])


def material_details(obj):
    definition=_definition(obj)
    raw=getattr(obj,'MCPOpticsMaterialJson','')
    result=dict(**definition,reference_wavelength_nm=580.,
        model='installed_sellmeier' if len(definition['sellmeier_coefficients'])==6 else 'constant_index',
        material_assignment_recorded=bool(raw),material_definition_current=None,
        specification_source=None,spectral_validity_verified=False)
    if not raw:return result
    if type(raw) is not str or len(raw)>MAX_METADATA:
        return dict(result,material_definition_current=False,reason='invalid_material_metadata')
    try:
        data=json.loads(raw)
        if type(data) is not dict or data.get('policy')!=MATERIAL_POLICY:
            raise ValueError('Unsupported optical material metadata')
        if data.get('model')!=result['model']:
            raise ValueError('Optical material model metadata changed')
        source=_plain(data.get('specification_source'),'Material provenance',optional=True)
        return dict(result,specification_source=source,
            material_definition_current=data.get('definition_digest')==_digest(definition),
            model=data['model'])
    except (ValueError,TypeError,KeyError,OverflowError):
        return dict(result,material_definition_current=False,reason='invalid_material_metadata')


def set_material(module,obj,*,material_name=None,refraction_index=None,specification_source=None,
        require_source=True):
    from .optics import _number
    if str(getattr(obj,'OpticalType',''))!='lens':
        raise ValueError('Refractive material models require a lens optical wrapper')
    if (material_name is None)==(refraction_index is None):
        raise ValueError('Choose one explicit refractive index or one installed material name')
    source=_plain(specification_source,'Material provenance',optional=not require_source)
    if material_name is not None:
        name=_plain(material_name,'Installed material name',128)
        row=next((row for row in catalog(module)['materials'] if row['name']==name),None)
        if row is None:
            raise ValueError('Choose a material reported by list_optics_materials on this target')
        if not row['evaluation_available']:
            raise ValueError('Installed material is undefined at its 580 nm reference wavelength')
        obj.Material=name
        obj.Sellmeier=row['coefficients']
        current=_definition(obj)
        if (current['material_name']!=name or current['sellmeier_coefficients']!=row['coefficients'] or
                not math.isclose(current['refraction_index_at_580_nm'],row['refraction_index'],rel_tol=1.e-10)):
            raise RuntimeError('Installed workbench did not retain the selected material model')
        mode='installed_sellmeier'
    else:
        index=_number(refraction_index,'Refractive index',1.e-6,100.)
        obj.RefractionIndex=index
        current=_definition(obj)
        if (current['material_name']!='?' or current['sellmeier_coefficients'] or
                not math.isclose(current['refraction_index_at_580_nm'],index,rel_tol=1.e-12)):
            raise RuntimeError('Installed workbench did not retain the constant refractive index')
        mode='constant_index'
    if not hasattr(obj,'MCPOpticsMaterialJson'):
        obj.addProperty('App::PropertyString','MCPOpticsMaterialJson','MCP Optics')
    obj.MCPOpticsMaterialJson=json.dumps(dict(policy=MATERIAL_POLICY,model=mode,
        specification_source=source,definition_digest=_digest(current)),allow_nan=False)
    return material_details(obj)


def _selected(source,names,App):
    # Share the physical-material geometry contract: cleaned owner-local solids,
    # bounded inventory and hashes that remain stable through save/reopen.
    from .cad_materials import _selection
    return _selection(source,names,App)


def _pose(source):
    return [float(value) for value in source.getGlobalPlacement().toMatrix().A]


def _token(document,source,row):
    return _digest(dict(policy=SOLID_POLICY,document=document.Name,source=source.Name,
        selection=row,world_placement=_pose(source)))


def solid_geometry(document,object_name,offset,limit,App):
    from .optics import _integer
    source=document.getObject(object_name)
    if source is None:
        raise ValueError('Choose an existing source object')
    offset=_integer(offset,'Solid offset',0,256)
    limit=_integer(limit,'Solid page limit',1,64)
    from .cad_materials import _local_solids
    local_solids=_local_solids(source,App)
    total=len(local_solids)
    names=['Solid'+str(index+1) for index in range(offset,min(offset+limit,total))]
    rows,_=_selected(source,names,App) if names else ([],total)
    result=[]
    for row in rows:
        shape=local_solids[int(row['name'][5:])-1].copy()
        shape.transformShape(source.getGlobalPlacement().toMatrix())
        box=shape.BoundBox
        result.append(dict(object_name=source.Name,solid_name=row['name'],geometry_sha256=row['geometry_sha256'],
            volume_mm3=row['volume_mm3'],reference_token=_token(document,source,row),
            center_of_mass_world_mm=list(shape.CenterOfMass),
            bounds_world_mm=[box.XMin,box.YMin,box.ZMin,box.XMax,box.YMax,box.ZMax]))
    return dict(document=document.Name,object_name=source.Name,total_solids=total,offset=offset,
        returned=len(rows),has_more=offset+len(rows)<total,
        next_offset=offset+len(rows) if offset+len(rows)<total else None,
        coordinate_system='model_world_mm',world_placement=_pose(source),solids=result)


def selected_references(document,base_names,references,App):
    if type(references) is not list or not 1<=len(references)<=MAX_SELECTIONS:
        raise ValueError('Choose 1..64 inspected solid references')
    rows=[];seen=set()
    for ref in references:
        if type(ref) is not dict or set(ref)!={'object_name','solid_name','reference_token'}:
            raise ValueError('Each selected solid requires object_name, solid_name and reference_token')
        source=document.getObject(ref['object_name'])
        if source is None:
            raise ValueError('Selected optical source no longer exists')
        selection,_=_selected(source,[ref['solid_name']],App)
        row=selection[0]
        if ref['reference_token']!=_token(document,source,row):
            raise ValueError('Selected optical solid changed; inspect it again')
        key=(source.Name,row['name'])
        if key in seen:raise ValueError('Optical solid references must be distinct')
        seen.add(key)
        rows.append(dict(source_name=source.Name,solid_name=row['name'],geometry_sha256=row['geometry_sha256']))
    if {row['source_name'] for row in rows}!=set(base_names):
        raise ValueError('base_names must match the source objects of the selected solids')
    return rows


def make_binders(document,bindings,App):
    from .optics import MAX_OBJECTS
    from .cad_materials import _snapshots,SNAPSHOT_POLICY
    if len(document.Objects)+len(bindings)+1>MAX_OBJECTS:
        raise ValueError('Optical solid helpers would exceed the document object limit')
    binders=[]
    for row in bindings:
        source=document.getObject(row['source_name'])
        binder=document.addObject('PartDesign::SubShapeBinder','OpticalSolid')
        binder.Support=[(source,[row['solid_name']])]
        binder.BindMode='Synchronized'
        # Native binders with Relative=True include the owner's placement but
        # omit enclosing App::Part transforms. Use owner-local geometry and an
        # explicit world placement, refreshed before tracing.
        binder.Relative=False
        binder.Placement=source.getGlobalPlacement()
        binder.addProperty('App::PropertyBool','MCPOpticsManagedSolid','MCP Optics')
        binder.MCPOpticsManagedSolid=True
        binder.addProperty('Part::PropertyTopoShapeList','MCPSolidSnapshots','MCP Optics')
        binder.MCPSolidSnapshots=_snapshots(source,[dict(name=row['solid_name'])],App)
        row['snapshot_policy']=SNAPSHOT_POLICY
        binder.Label=source.Label+' '+row['solid_name']
        binder.ViewObject.Visibility=False
        row['binder_name']=binder.Name
        binders.append(binder)
    document.recompute()
    return binders


def check_selection_overlap(document,bindings,App,exclude=None):
    requested={(row['source_name'],row['solid_name']) for row in bindings}
    for obj in document.Objects:
        if not hasattr(obj,'OpticalType'):continue
        if obj.Name==exclude:continue
        details=binding_details(document,obj,App)
        if not details['solid_bindings_current']:
            raise ValueError('Existing optical solid assignment is stale')
        if details['selection_scope']=='explicit_selected_solids':
            occupied={(row['source_name'],row['solid_name']) for row in details['solid_bindings']}
            overlap=bool(requested.intersection(occupied))
        else:
            overlap=any(source==base.Name for source,_ in requested for base in obj.Base)
        if overlap:
            raise ValueError('Selected solid already belongs to an optical wrapper; update that wrapper instead')


def bind_wrapper(obj,bindings):
    if not hasattr(obj,'MCPOpticsSolidBindingsJson'):
        obj.addProperty('App::PropertyString','MCPOpticsSolidBindingsJson','MCP Optics')
    obj.MCPOpticsSolidBindingsJson=json.dumps(dict(policy=SOLID_POLICY,bindings=bindings),allow_nan=False)


def rebind_wrapper(document,obj,references,App):
    names=[]
    if type(references) is list:
        names=list(dict.fromkeys(ref.get('object_name') for ref in references if type(ref) is dict))
    bindings=selected_references(document,names,references,App)
    check_selection_overlap(document,bindings,App,exclude=obj.Name)
    old=list(obj.Base)
    obj.Base=make_binders(document,bindings,App)
    bind_wrapper(obj,bindings)
    for binder in old:
        if (bool(getattr(binder,'MCPOpticsManagedSolid',False)) and
                binder.TypeId=='PartDesign::SubShapeBinder' and not binder.InList):
            document.removeObject(binder.Name)


def binding_details(document,obj,App):
    raw=getattr(obj,'MCPOpticsSolidBindingsJson','')
    if not raw:
        return dict(selection_scope='whole_base_objects',solid_bindings=[],solid_bindings_current=True,
            solid_placements_current=True)
    try:
        if type(raw) is not str or len(raw)>MAX_METADATA:raise ValueError('Unbounded solid bindings')
        data=json.loads(raw)
        bindings=data.get('bindings')
        if data.get('policy')!=SOLID_POLICY or type(bindings) is not list or not 1<=len(bindings)<=MAX_SELECTIONS:
            raise ValueError('Invalid solid bindings')
        if [base.Name for base in obj.Base]!=[row['binder_name'] for row in bindings]:
            raise ValueError('Optical wrapper base selection changed')
        poses_current=True; current_bindings=[]
        for row in bindings:
            source=document.getObject(row['source_name']);binder=document.getObject(row['binder_name'])
            if source is None or binder is None:raise ValueError('Optical solid source/binder is missing')
            selected,_=_selected(source,[row['solid_name']],App)
            from .cad_materials import _snapshot_matches
            snapshot_data=dict(solids=[dict(name=row['solid_name'],geometry_sha256=row['geometry_sha256'])])
            if row.get('snapshot_policy') is not None:snapshot_data['snapshot_policy']=row['snapshot_policy']
            if not _snapshot_matches(binder,snapshot_data,selected):
                raise ValueError('Optical solid geometry changed; refresh its material assignment')
            support=[(parent.Name,list(names)) for parent,names in binder.Support]
            if (support!=[(source.Name,[row['solid_name']])] or str(binder.BindMode)!='Synchronized' or
                    bool(binder.Relative)):
                raise ValueError('Optical solid binder no longer follows its selected source')
            poses_current=poses_current and _pose(binder)==_pose(source)
            current_bindings.append(dict(row,current_geometry_sha256=selected[0]['geometry_sha256']))
        return dict(selection_scope='explicit_selected_solids',solid_bindings=current_bindings,solid_bindings_current=True,
            solid_placements_current=poses_current)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError):
        return dict(selection_scope='explicit_selected_solids',solid_bindings=[],solid_bindings_current=False,
            reason='optical_solid_binding_stale_or_invalid')


def refresh_placements(document,objects,App):
    changed=False
    for obj in objects:
        details=binding_details(document,obj,App)
        if not details['solid_bindings_current']:
            raise ValueError('Optical solid assignment is stale; inspect its source again')
        if not details.get('solid_placements_current',True):
            for row in details['solid_bindings']:
                source=document.getObject(row['source_name'])
                document.getObject(row['binder_name']).Placement=source.getGlobalPlacement()
            changed=True
    if changed:document.recompute()


def scene_findings(document,objects,App):
    findings=[]
    for obj in objects:
        if not hasattr(obj,'OpticalType'):continue
        if str(obj.OpticalType)=='lens' and material_details(obj)['material_definition_current'] is False:
            findings.append(dict(element=obj.Name,check='optical_material_definition_changed'))
        if getattr(obj,'MCPOpticsSolidBindingsJson',''):
            details=binding_details(document,obj,App)
            if not details['solid_bindings_current']:
                findings.append(dict(element=obj.Name,check='optical_solid_binding_changed'))
            elif not details.get('solid_placements_current',True):
                findings.append(dict(element=obj.Name,check='optical_solid_placement_requires_refresh'))
    return findings
