"""Explicit native material cards and source-linked per-solid CAD assignments.

Assignments preserve physical-property intent in the document. Analysis and
optical workbenches must explicitly consume the appropriate model properties.
"""
import hashlib
import json
import math
import re

from .brep_identity import canonical_brep,POLICY as SOLID_FINGERPRINT_POLICY


COMMANDS = frozenset({'create_cad_material','update_cad_material','list_cad_materials',
    'assign_cad_material','get_cad_material_assignments'})
CARD_POLICY = 'cad-material-card-v1'
ASSIGNMENT_POLICY = 'cad-solid-material-assignment-v1'
MAX_OBJECTS = 4096
MAX_SOLIDS = 256
MAX_METADATA = 65536
MAX_BREP = 4*1024*1024
MAX_SELECTION_BREP = 16*1024*1024
SNAPSHOT_POLICY = 'native-solid-snapshots-v1'
PROPERTIES = {
    'Density': ('kg/m^3', 'positive'),
    'YoungsModulus': ('MPa', 'positive'),
    'PoissonRatio': ('', 'isotropic_poisson'),
    'ThermalConductivity': ('W/(m*K)', 'positive'),
    'SpecificHeat': ('J/(kg*K)', 'positive'),
    'ThermalExpansionCoefficient': ('1/K', 'signed'),
    'YieldStrength': ('MPa', 'positive'),
    'UltimateTensileStrength': ('MPa', 'positive'),
}


def _plain(value, name, maximum=256):
    if (type(value) is not str or not value.strip() or len(value)>maximum or
            any(ord(character)<32 for character in value)):
        raise ValueError(name+' requires nonempty plain text within its length limit')
    return value.strip()


def _objects(document):
    objects=document.Objects
    if len(objects)>MAX_OBJECTS:
        raise ValueError('Material operations support at most 4096 document objects')
    return objects


def _digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def properties(values, App):
    """Validate supplied scalar properties with the target FreeCAD unit engine."""
    if type(values) is not dict or len(values)>len(PROPERTIES):
        raise ValueError('Supply a bounded property map using the advertised material keys')
    unknown=set(values)-set(PROPERTIES)
    if unknown:
        raise ValueError('Unsupported material properties: '+', '.join(sorted(map(str,unknown))))
    result={};numeric={}
    for key,text in values.items():
        if type(text) is not str or not text.strip() or len(text)>128:
            raise ValueError('Material property values must be explicit quantity strings')
        if any(ord(character)<32 for character in text):
            raise ValueError('Material quantities cannot contain control characters')
        unit,rule=PROPERTIES[key]
        try:
            quantity=App.Units.Quantity(text)
            expected=App.Units.Quantity('1 '+unit)
            value=float(quantity.Value)
            if quantity.Unit!=expected.Unit:
                raise ValueError('Unexpected physical dimension')
        except (ValueError,TypeError,RuntimeError,OverflowError) as exc:
            raise ValueError('Invalid unit or quantity for '+key) from exc
        if not math.isfinite(value) or abs(value)>1.e30:
            raise ValueError('Material quantities must be finite and within the supported numeric range')
        if rule=='positive' and value<=0:
            raise ValueError(key+' must be positive')
        if rule=='isotropic_poisson' and not -1.<value<.5:
            raise ValueError('Scalar isotropic PoissonRatio must be strictly between -1 and 0.5')
        result[key]=text.strip()
        numeric[key]=dict(value=value,unit=str(quantity.Unit),coordinate_system='FreeCAD_internal_units')
    return result,numeric


def _json(raw, policy):
    if type(raw) is not str or not raw or len(raw)>MAX_METADATA:
        raise ValueError('Material metadata is missing or exceeds its limit')
    value=json.loads(raw)
    if type(value) is not dict or value.get('policy')!=policy:
        raise ValueError('Unsupported material metadata')
    return value


def _card(document,name):
    card=document.getObject(name)
    if card is None or card.TypeId not in ('App::MaterialObject','App::MaterialObjectPython'):
        raise ValueError('Choose an existing native material card in this document')
    return card


def material_details(card,App):
    data=_json(getattr(card,'MCPMaterialJson',''),CARD_POLICY)
    actual=dict(card.Material)
    label=actual.pop('Name',None)
    values,numeric=properties(actual,App)
    current=_digest(dict(name=label,properties=values))
    valid=type(label) is str and bool(label.strip()) and current==data['definition_digest']
    return dict(name=card.Name,label=card.Label,material_name=label,properties=values,
        numeric_properties=numeric,specification_source=data['specification_source'],
        definition_digest=current,definition_current=valid,
        property_model='explicit_scalar_properties',solver_assignment_performed=False,
        optical_material_assignment_performed=False,visual_appearance_changed=False)


def _local_solids(source,App):
    if not hasattr(source,'Shape') or source.Shape.isNull():
        raise ValueError('Material source must contain solid geometry')
    shape=source.Shape.copy(False,False)
    # A rigid placement does not change a solid's physical material. Remove
    # only the owning shape placement from a copy, preserving subsolid geometry.
    shape.Placement=App.Placement()
    solids=shape.Solids
    if not 1<=len(solids)<=MAX_SOLIDS:
        raise ValueError('Choose a source containing 1..256 solids')
    return solids


def _selection(source,names,App,legacy=False):
    solids=_local_solids(source,App)
    if names is None:names=['Solid'+str(index+1) for index in range(len(solids))]
    if (type(names) is not list or not 1<=len(names)<=MAX_SOLIDS or
            any(type(name) is not str or re.fullmatch(r'Solid[1-9][0-9]{0,5}',name) is None for name in names) or
            len(set(names))!=len(names)):
        raise ValueError('Select distinct SolidN names from the source object')
    result=[];total_bytes=0
    for name in names:
        index=int(name[5:])-1
        if index>=len(solids):raise ValueError('Unknown source solid: '+name)
        solid=solids[index]
        if not solid.isValid() or solid.Volume<=0:
            raise ValueError('Material assignment requires valid positive-volume solids')
        text=canonical_brep(solid.cleaned().exportBrepToString(),normalize_signed_zero=not legacy)
        total_bytes+=len(text)
        if total_bytes>MAX_SELECTION_BREP:
            raise ValueError('Selected solids exceed the total material fingerprint budget')
        result.append(dict(name=name,geometry_sha256=hashlib.sha256(text.encode()).hexdigest(),
            volume_mm3=float(solid.Volume)))
    return result,len(solids)


def _snapshots(source,rows,App):
    solids=_local_solids(source,App)
    return [solids[int(row['name'][5:])-1].copy(True,False) for row in rows]


def _snapshot_matches(assignment,data,rows):
    """Compare native paired geometry after both undergo FCStd serialization."""
    policy=data.get('snapshot_policy')
    if policy is None:
        return [(row['name'],row['geometry_sha256']) for row in rows] == [
            (row['name'],row['geometry_sha256']) for row in data['solids']]
    if policy!=SNAPSHOT_POLICY:
        raise ValueError('Unsupported native solid snapshot policy')
    snapshots=list(assignment.MCPSolidSnapshots)
    if len(snapshots)!=len(rows):
        raise ValueError('Material solid snapshots differ from the selected population')
    if any(type(row.get('geometry_sha256')) is not str or
            re.fullmatch('[0-9a-f]{64}',row['geometry_sha256']) is None for row in data['solids']):
        raise ValueError('Original material geometry provenance is invalid')
    for row,snapshot in zip(rows,snapshots):
        if snapshot.isNull() or snapshot.ShapeType!='Solid':
            raise ValueError('Material assignment snapshot is not a solid')
        text=canonical_brep(snapshot.cleaned().exportBrepToString())
        if hashlib.sha256(text.encode()).hexdigest()!=row['geometry_sha256']:
            return False
    return [row['name'] for row in rows]==[row['name'] for row in data['solids']]


def _assignment_objects(document):
    return [obj for obj in _objects(document) if hasattr(obj,'MCPMaterialAssignmentJson')]


def assignment_details(document,obj,App):
    findings=[];geometry_current=False
    try:
        data=_json(obj.MCPMaterialAssignmentJson,ASSIGNMENT_POLICY)
        source=document.getObject(data['source'])
        if source is None:raise ValueError('Material source no longer exists')
        rows,total=_selection(source,[row['name'] for row in data['solids']],App,
            legacy=data.get('snapshot_policy') is None)
        native=[dict(source=owner.Name,solids=list(names)) for owner,names in obj.References]
        expected=[dict(source=source.Name,solids=[row['name'] for row in data['solids']])]
        if native!=expected or not _snapshot_matches(obj,data,rows):
            raise ValueError('Assigned solid references or geometry changed')
        geometry_current=True
        card=_card(document,data['material'])
        if obj.Material is None or obj.Material.Name!=card.Name:
            raise ValueError('Native material link changed')
        material=material_details(card,App)
        if not material['definition_current']:
            raise ValueError('Material definition changed outside the validated card update')
        return dict(name=obj.Name,label=obj.Label,valid=True,source=source.Name,solids=rows,
            source_solid_count=total,material=material,
            binding_mode='native_paired_solid_snapshots' if data.get('snapshot_policy') else 'legacy_serialized_digest',
            original_geometry_provenance=data['solids'],
            original_fingerprint_policy=data.get('fingerprint_policy','occt-brep-without-transient-flags-v1'),
            material_changed_since_assignment=material['definition_digest']!=data['material_digest'],
            geometry_current=True,findings=findings)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError) as exc:
        findings.append(dict(check='cad_material_assignment_stale_or_invalid',severity='error',
            message=str(exc)[:512]))
        return dict(name=obj.Name,label=obj.Label,valid=False,geometry_current=geometry_current,findings=findings)


def _transaction(document,label):
    from contextlib import contextmanager
    @contextmanager
    def transaction():
        document.openTransaction(label)
        try:
            yield
            document.recompute()
        except BaseException:
            document.abortTransaction();raise
        else:document.commitTransaction()
    return transaction()


def execute(command,params,App,Gui,document):
    objects=_objects(document)
    if command=='list_cad_materials':
        entries=[]
        for obj in objects:
            if obj.TypeId not in ('App::MaterialObject','App::MaterialObjectPython'):continue
            try:entries.append(dict(managed=True,**material_details(obj,App)))
            except (ValueError,TypeError,KeyError,AttributeError,RuntimeError):
                entries.append(dict(name=obj.Name,label=obj.Label,managed=False,definition_current=False,
                    reason='Native material card lacks a supported validated definition'))
        return dict(document=document.Name,materials=entries,
            limits=dict(max_document_objects=MAX_OBJECTS,max_source_solids=MAX_SOLIDS,
                max_brep_per_solid_bytes=MAX_BREP,max_selection_brep_bytes=MAX_SELECTION_BREP),
            supported_properties={key:dict(unit=value[0] or 'dimensionless',constraint=value[1]) for key,value in PROPERTIES.items()})
    if command in ('create_cad_material','update_cad_material'):
        source=_plain(params.get('specification_source'),'Material specification source',1024)
        supplied=params.get('properties')
        values,numeric=properties({} if supplied is None else supplied,App)
        if command=='create_cad_material':
            name=_plain(params.get('name'),'Material name')
            if any(obj.Label==name for obj in objects):raise ValueError('Material label already exists')
            card=None
        else:
            card=_card(document,params.get('material_name'))
            old=material_details(card,App)
            if not old['definition_current']:
                raise ValueError('Inspect and recreate an externally modified material card before updating')
            name=old['material_name'];values=dict(old['properties'],**values)
        record=dict(policy=CARD_POLICY,specification_source=source,
            definition_digest=_digest(dict(name=name,properties=values)))
        with _transaction(document,'Create CAD material' if card is None else 'Update CAD material'):
            if card is None:
                card=document.addObject('App::MaterialObject','Material')
                card.Label=name
                card.addProperty('App::PropertyString','MCPMaterialJson','MCP Material')
            card.Material=dict(Name=name,**values)
            card.MCPMaterialJson=json.dumps(record,allow_nan=False)
        return dict(document=document.Name,material=material_details(card,App))
    if command=='get_cad_material_assignments':
        source_name=params.get('source_name')
        entries=[]
        for obj in _assignment_objects(document):
            if source_name is not None:
                refs=getattr(obj,'References',[])
                try:declared=_json(obj.MCPMaterialAssignmentJson,ASSIGNMENT_POLICY).get('source')
                except (ValueError,TypeError):declared=None
                if declared!=source_name and not any(owner is not None and owner.Name==source_name for owner,names in refs):continue
            entries.append(assignment_details(document,obj,App))
        occupancy={}
        for entry in entries:
            if entry['valid']:
                for solid in entry['solids']:
                    occupancy.setdefault((entry['source'],solid['name']),[]).append(entry['name'])
        conflicts=[dict(source=source,solid=solid,assignments=names) for (source,solid),names in occupancy.items() if len(names)>1]
        result=dict(document=document.Name,assignments=entries,
            valid=all(row['valid'] for row in entries) and not conflicts,conflicts=conflicts,solver_assignment_performed=False,
            optical_material_assignment_performed=False)
        if source_name is not None:
            source=document.getObject(source_name)
            if source is None:raise ValueError('Unknown material source object')
            count=len(_local_solids(source,App))
            assigned={solid['name'] for row in entries if row['valid'] for solid in row['solids']}
            result['unassigned_solids']=['Solid'+str(index+1) for index in range(count) if 'Solid'+str(index+1) not in assigned]
        return result
    if command!='assign_cad_material':raise ValueError('Unknown CAD material operation')
    material=_card(document,params.get('material_name'))
    card_data=material_details(material,App)
    if not card_data['definition_current']:raise ValueError('Material definition is stale or unvalidated')
    source=document.getObject(params.get('source_name'))
    if source is None:raise ValueError('Choose an existing source object')
    rows,total=_selection(source,params.get('solid_names'),App)
    selected={row['name'] for row in rows}
    replace=params.get('replace_existing',False)
    if type(replace) is not bool:raise ValueError('replace_existing must be boolean')
    replacements=[]
    for previous in _assignment_objects(document):
        native=getattr(previous,'References',[])
        if not any(owner is not None and owner.Name==source.Name and selected.intersection(names) for owner,names in native):continue
        if not replace:raise ValueError('Selected solid already has a material; explicitly request replacement')
        old=_json(previous.MCPMaterialAssignmentJson,ASSIGNMENT_POLICY)
        if old.get('source')!=source.Name:raise ValueError('Existing assignment metadata disagrees with native source')
        kept=[index for index,row in enumerate(old['solids']) if row['name'] not in selected]
        remaining=[old['solids'][index] for index in kept]
        snapshots=None
        if old.get('snapshot_policy') is not None:
            if old['snapshot_policy']!=SNAPSHOT_POLICY:
                raise ValueError('Unsupported existing solid snapshot policy')
            native_snapshots=list(previous.MCPSolidSnapshots)
            if len(native_snapshots)!=len(old['solids']):
                raise ValueError('Existing material snapshot population is inconsistent')
            snapshots=[native_snapshots[index] for index in kept]
        replacements.append((previous,old,remaining,snapshots))
    label=_plain(params.get('name','Material assignment'),'Assignment label')
    record=dict(policy=ASSIGNMENT_POLICY,source=source.Name,solids=rows,
        material=material.Name,material_digest=card_data['definition_digest'],snapshot_policy=SNAPSHOT_POLICY,
        fingerprint_policy=SOLID_FINGERPRINT_POLICY)
    snapshots=_snapshots(source,rows,App)
    with _transaction(document,'Assign material to selected solids'):
        for previous,old,remaining,kept_snapshots in replacements:
            if not remaining:document.removeObject(previous.Name)
            else:
                previous.References=[(source,[row['name'] for row in remaining])]
                previous.MCPMaterialAssignmentJson=json.dumps(dict(old,solids=remaining),allow_nan=False)
                if kept_snapshots is not None:previous.MCPSolidSnapshots=kept_snapshots
        assignment=document.addObject('App::FeaturePython','MaterialAssignment')
        assignment.Label=label
        assignment.addProperty('App::PropertyLinkSubList','References','MCP Material')
        assignment.addProperty('App::PropertyLink','Material','MCP Material')
        assignment.addProperty('App::PropertyString','MCPMaterialAssignmentJson','MCP Material')
        assignment.addProperty('Part::PropertyTopoShapeList','MCPSolidSnapshots','MCP Material')
        assignment.References=[(source,[row['name'] for row in rows])]
        assignment.Material=material
        assignment.MCPMaterialAssignmentJson=json.dumps(record,allow_nan=False)
        assignment.MCPSolidSnapshots=snapshots
    return dict(document=document.Name,assignment=assignment_details(document,assignment,App))
