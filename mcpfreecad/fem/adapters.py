"""Registered solver capabilities and common input-port validation."""

from dataclasses import asdict, dataclass
from math import isfinite

from .contracts import CAPABILITIES_SCHEMA, identifier, validate_analysis
from .quantities import ContractError


@dataclass(frozen=True)
class InputPort:
    id: str
    quantity: str
    targets: tuple[str, ...]
    required: bool = False
    quantity_revision: int = 1
    representations: tuple[str, ...] = ('constant',)
    field_associations: tuple[str, ...] = ()
    field_frames: tuple[str, ...] = ()


@dataclass(frozen=True)
class OutputPort:
    id: str
    quantity: str
    association: str
    quantity_revision: int = 1


@dataclass(frozen=True)
class StudySetting:
    id: str
    value_type: str          # integer, real or choice, in the advertised unit
    unit: str
    required: bool = True
    minimum: float | None = None
    maximum: float | None = None
    minimum_exclusive: bool = False
    description: str = ''
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class StudyCapabilities:
    id: str
    element_types: tuple[str, ...]
    inputs: tuple[InputPort, ...]
    outputs: tuple[OutputPort, ...]
    execution_modes: tuple[str, ...] = ('stationary',)
    settings: tuple[StudySetting, ...] = ()


@dataclass(frozen=True)
class SolverCapabilities:
    id: str
    backend_version: str
    adapter_revision: str
    detected: bool
    execution_available: bool
    studies: tuple[StudyCapabilities, ...]

    def manifest(self):
        return {'schema': CAPABILITIES_SCHEMA, **asdict(self)}


class SolverRegistry:
    """A solver registration supplies capabilities and an execution implementation."""

    def __init__(self, quantities):
        self.quantities = quantities
        self._adapters = {}

    def register(self, adapter):
        capabilities = adapter.capabilities()
        identifier(capabilities.id, 'Solver ID')
        identifier(capabilities.backend_version, 'Backend version')
        identifier(capabilities.adapter_revision, 'Adapter revision')
        if capabilities.id in self._adapters:
            raise ContractError(f'Solver {capabilities.id!r} is already registered.')
        if capabilities.execution_available and not capabilities.detected:
            raise ContractError('An unavailable solver cannot advertise execution readiness.')
        families = set()
        for study in capabilities.studies:
            identifier(study.id, 'Study family')
            if study.id in families or not study.element_types or not study.execution_modes:
                raise ContractError('Invalid or repeated solver study definition.')
            families.add(study.id)
            settings=set()
            for setting in study.settings:
                identifier(setting.id,'Study setting')
                self.quantities.unit(setting.unit)
                if (setting.id in settings or setting.value_type not in ('integer','real','choice')
                        or (setting.value_type=='choice' and (not setting.choices or
                            len(set(setting.choices))!=len(setting.choices) or any(not isinstance(c,str) or not c for c in setting.choices)))
                        or (setting.value_type!='choice' and setting.choices)
                        or any(v is not None and (type(v) not in (int,float) or not isfinite(v))
                               for v in (setting.minimum,setting.maximum))
                        or (setting.minimum is not None and setting.maximum is not None
                            and setting.minimum>setting.maximum)):
                    raise ContractError('Invalid or repeated solver setting.')
                settings.add(setting.id)
            for ports in (study.inputs, study.outputs):
                names = set()
                for port in ports:
                    identifier(port.id, 'Port ID')
                    if port.id in names:
                        raise ContractError(f'Duplicate solver port {port.id!r}.')
                    names.add(port.id)
                    self.quantities.quantity(port.quantity, port.quantity_revision)
            for port in study.inputs:
                if not port.targets or not port.representations:
                    raise ContractError('Input ports require supported targets and representations.')
                for item in (*port.targets,*port.representations,*port.field_associations,*port.field_frames):
                    identifier(item,'Input capability')
            for port in study.outputs:
                identifier(port.association,'Output association')
        self._adapters[capabilities.id] = adapter

    def discover(self):
        return [adapter.capabilities().manifest() for adapter in self._adapters.values()]

    def adapter(self, solver_id):
        try:
            return self._adapters[solver_id]
        except (KeyError, TypeError) as error:
            raise ContractError(f'Unknown solver {solver_id!r}.') from error

    def validate(self, solver_id, analysis, meshes):
        """Resolve typed ports and validate actual input mesh identities and groups."""
        analysis = validate_analysis(analysis, self.quantities)
        adapter = self.adapter(solver_id)
        capabilities = adapter.capabilities()
        if not capabilities.execution_available:
            raise ContractError(f'Solver {solver_id!r} is unavailable for execution.')
        study = next((item for item in capabilities.studies if item.id == analysis['study_family']), None)
        if study is None:
            raise ContractError('Solver does not support the requested study family.')
        settings=analysis.get('settings',{})
        definitions={s.id:s for s in study.settings}
        if set(settings)-set(definitions) or any(s.required and s.id not in settings for s in study.settings):
            raise ContractError('Missing or unsupported solver settings for this study.')
        for key,value in settings.items():
            spec=definitions[key]
            if spec.value_type=='choice':
                if not isinstance(value,str) or value not in spec.choices:
                    raise ContractError(f'Solver setting {key!r} is outside its declared choices.')
                continue
            if (type(value) not in ((int,) if spec.value_type=='integer' else (int,float))
                    or not isfinite(value)
                    or (spec.minimum is not None and (value<spec.minimum or
                         (value==spec.minimum and spec.minimum_exclusive)))
                    or (spec.maximum is not None and value>spec.maximum)):
                raise ContractError(f'Solver setting {key!r} is outside its declared type or bounds.')
        expected = {mesh['id']: mesh['sha256'] for mesh in analysis['meshes']}
        if set(meshes) != set(expected):
            raise ContractError('Resolved meshes do not match the analysis mesh references.')
        for name, mesh in meshes.items():
            if mesh.sha256 != expected[name]:
                raise ContractError(f'Input mesh identity differs for {name!r}.')
            if mesh.manifest['elements']['type'] not in study.element_types:
                raise ContractError('Solver does not support the mesh element type.')
        ports = {port.id: port for port in study.inputs}
        supplied = set()
        for binding in analysis['inputs']:
            port = ports.get(binding['port'])
            if port is None:
                raise ContractError(f'Unknown solver input port {binding["port"]!r}.')
            data = binding['data']
            target = binding['target']
            if (data['quantity'] != port.quantity or data.get('quantity_revision', 1) != port.quantity_revision
                    or data['kind'] not in port.representations or target['kind'] not in port.targets):
                raise ContractError(f'Incompatible quantity, representation or target for port {port.id!r}.')
            mesh = meshes[target['mesh']]
            if target['kind'] == 'material_region':
                regions = {region['name'] for region in mesh.manifest['material_regions']}
                if target['name'] not in regions:
                    raise ContractError(f'Unknown material region {target["name"]!r}.')
            if target['kind'] == 'boundary_region':
                if target['name'] not in mesh.boundary and target['name'] not in mesh.manifest.get('analysis_regions', {}):
                    raise ContractError(f'Unknown boundary region {target["name"]!r}.')
            supplied.add(port.id)
        missing = [port.id for port in study.inputs if port.required and port.id not in supplied]
        if missing:
            raise ContractError(f'Missing required solver inputs: {", ".join(missing)}.')
        return analysis, adapter

    def run(self, solver_id, analysis, meshes, directory, limits, *, cancelled=None, dependencies=None):
        analysis, adapter = self.validate(solver_id, analysis, meshes)
        fields = [binding for binding in analysis['inputs'] if binding['data']['kind']=='field']
        if not fields:
            return adapter.run(analysis, meshes, directory, self.quantities, limits, cancelled=cancelled)
        from .results import read_result
        from .inspection import field_descriptor
        if dependencies is None:
            raise ContractError('Field inputs require resolved dependency artifacts.')
        study=next(s for s in adapter.capabilities().studies if s.id==analysis['study_family'])
        ports={p.id:p for p in study.inputs}
        resolved={}
        for binding in fields:
            data=binding['data']
            identity=data['result_sha256']
            if identity not in dependencies:
                raise ContractError('Field input dependency is unavailable.')
            path=dependencies[identity]
            _,manifest,_=read_result(path,expected_sha256=identity,max_bytes=limits.file_mib*1024*1024)
            descriptor=field_descriptor(manifest,data['field'])
            port=ports[binding['port']]
            mesh=meshes[binding['target']['mesh']]
            if (manifest['status']!='completed' or descriptor['quantity']!=port.quantity
                    or descriptor.get('quantity_revision',1)!=port.quantity_revision
                    or descriptor['unit']!=data['unit']
                    or descriptor['domain'].get('kind')!='mesh' or descriptor['domain'].get('sha256')!=mesh.sha256
                    or (port.field_associations and descriptor['association'] not in port.field_associations)
                    or (port.field_frames and descriptor['frame'] not in port.field_frames)):
                raise ContractError('Resolved field input differs from its typed port or target discretization.')
            resolved[identity]=path
        return adapter.run(analysis,meshes,directory,self.quantities,limits,cancelled=cancelled,dependencies=resolved)
