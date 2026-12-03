"""Optional classic OpticsWorkbench adapter, executed inside the target FreeCAD.

Discovery reads the target's installed module, never the MCP host's environment.
Tracing uses the installed workbench; it does not approximate optical physics.
"""
from __future__ import annotations

import ast
import base64
from contextlib import contextmanager
import hashlib
import importlib
import importlib.util
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory


COMMANDS = frozenset({"list_optics_objects", "create_optics_ray", "create_optics_element",
    "trace_optics_rays", "get_optics_hits", "render_optics_scene", "list_optics_materials",
    "set_optics_material", "get_optics_solid_geometry"})
MUTATIONS = frozenset({"create_optics_ray", "create_optics_element", "trace_optics_rays", "set_optics_material"})
MAX_OBJECTS = 4096
MAX_RAYS = 32
MAX_SEGMENTS = 8192
REQUIRED_API = {"makeRay", "makeMirror", "makeAbsorber", "makeLens", "isRay"}


def _named_materials_available(root):
    loaded=sys.modules.get('OpticalObject')
    if loaded is not None:
        return all(callable(getattr(loaded,name,None)) for name in
            ('getMaterials','refraction_index_from_sellmeier'))
    path=root/'OpticalObject.py'
    try:
        if path.stat().st_size>512*1024:return False
        tree=ast.parse(path.read_text(encoding='utf-8-sig'))
        functions={node.name for node in tree.body if isinstance(node,ast.FunctionDef)}
        return {'getMaterials','refraction_index_from_sellmeier'}<=functions
    except (OSError,UnicodeError,SyntaxError):
        return False


def _module_path(App):
    roots = []
    for method in ("getUserAppDataDir", "getResourceDir", "getHomePath"):
        value = getattr(App, method, None)
        if callable(value):
            roots.append(Path(value()) / "Mod" / "OpticsWorkbench")
    roots.extend(Path(item) / "OpticsWorkbench" for item in sys.path if item)
    roots.extend(Path(item) for item in sys.path if item and Path(item).name == "OpticsWorkbench")
    for root in roots:
        path = root / "OpticsWorkbench.py"
        if path.is_file() and (root / "Ray.py").is_file() and (root / "OpticalObject.py").is_file():
            return path.resolve()
    return None


def capabilities(App, Gui):
    """Bounded discovery without importing GUI/plotting code on an HTTP worker."""
    path = _module_path(App)
    result = dict(installed=path is not None, available=False, gui_required=True,
        implementation="classic-OpticsWorkbench", commands=[], module_dir=None)
    if path is None:
        return dict(result, reason="workbench_not_installed")
    result["module_dir"] = str(path.parent)
    if path.stat().st_size > 512 * 1024:
        return dict(result, reason="unsupported_module_size")
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, SyntaxError):
        return dict(result, reason="unsupported_module_source")
    functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    if not REQUIRED_API <= functions:
        return dict(result, reason="unsupported_workbench_api")
    for name in ("OpticsWorkbench", "Ray", "OpticalObject", "SunRay", "Plot"):
        module = sys.modules.get(name)
        if module is not None and Path(getattr(module,"__file__","")).parent.resolve() != path.parent:
            return dict(result, reason="module_name_conflict", conflicting_module=name)
    if Gui is None or not bool(getattr(App, "GuiUp", False)):
        return dict(result, reason="freecad_gui_required")
    missing = []
    for name in ("numpy", "matplotlib"):
        try:
            found = importlib.util.find_spec(name) is not None
        except (ValueError, ImportError):
            found = False
        if not found:
            missing.append(name)
    if missing:
        return dict(result, reason="missing_workbench_dependencies", missing_dependencies=missing)
    named_materials=_named_materials_available(path.parent)
    commands=COMMANDS if named_materials else COMMANDS-{'list_optics_materials'}
    return dict(result, available=True, commands=sorted(commands),
        optical_material_models=['constant_index']+(['installed_sellmeier'] if named_materials else []),
        solid_selection='inspected_native_SolidN_binders',
        limits=dict(max_rays=MAX_RAYS, max_trace_segments=MAX_SEGMENTS))


def _load(App, Gui):
    status = capabilities(App, Gui)
    if not status["available"]:
        raise RuntimeError("Optics Workbench unavailable on target: " + status["reason"])
    root = Path(status["module_dir"])
    for name in ("OpticsWorkbench", "Ray", "OpticalObject", "SunRay", "Plot"):
        module = sys.modules.get(name)
        if module is not None and Path(getattr(module, "__file__", "")).parent.resolve() != root:
            raise RuntimeError("Optics Workbench module name conflict: " + name)
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        return importlib.import_module("OpticsWorkbench")
    except Exception as exc:
        raise RuntimeError("Installed Optics Workbench could not be loaded: " + str(exc)) from exc


def _number(value, name, minimum=0., maximum=1.e6):
    if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be finite and in {minimum}..{maximum}")
    return float(value)


def _integer(value, name, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be an integer in {minimum}..{maximum}")
    return value


def _vector(value, name, nonzero=False):
    if type(value) not in (list, tuple) or len(value) != 3:
        raise ValueError(name + " requires three coordinates")
    values = [_number(item, name, -1.e6, 1.e6) for item in value]
    if nonzero and math.hypot(*values) < 1.e-12:
        raise ValueError(name + " must be nonzero")
    return values


def _name(document, name):
    if type(name) is not str or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", name) is None:
        raise ValueError("Use an object name of 1..80 ASCII letters, digits or underscores")
    if document.getObject(name) is not None or any(obj.Label == name for obj in document.Objects):
        raise ValueError("Object name already exists: " + name)
    return name


@contextmanager
def _active_document(App, document):
    previous = App.ActiveDocument
    App.setActiveDocument(document.Name)
    try:
        yield
    finally:
        App.setActiveDocument(previous.Name if previous is not None else "")


def _objects(document):
    objects = document.Objects
    if len(objects) > MAX_OBJECTS:
        raise ValueError("Optics document exceeds the 4096-object inspection limit")
    return [obj for obj in objects if hasattr(obj, "OpticalType") or _is_ray(obj)]


def _is_ray(obj):
    return hasattr(obj, "Power") and hasattr(obj, "BeamNrColumns") and hasattr(obj, "BeamNrRows")


def _ray_budget(obj):
    if getattr(obj, "Base", None):
        raise ValueError("Shape-based optical emitters require a separate work-budget adapter")
    columns = _integer(int(obj.BeamNrColumns), "beam columns", 1, 128)
    rows = _integer(int(obj.BeamNrRows), "beam rows", 1, 128)
    reflections = _integer(int(obj.MaxNrReflections), "maximum reflections", 1, 64)
    return columns * rows * (reflections + 1)


@contextmanager
def _trace_guard(rays):
    """The installed workbench catches trace exceptions; retain them explicitly.

    Wrap only these document-owned Python workers for the duration of this call.
    No workbench class or unrelated document is modified.
    """
    restore, errors = [], []
    try:
        for ray in rays:
            proxy = ray.Proxy
            original = getattr(proxy, "traceRay", None)
            if not callable(original) or not hasattr(proxy, "__dict__"):
                raise RuntimeError("Unsupported OpticsWorkbench ray worker")
            previous = proxy.__dict__.get("traceRay")
            existed = "traceRay" in proxy.__dict__
            def observed(*args, _original=original, _name=ray.Name, **kwargs):
                try:
                    return _original(*args, **kwargs)
                except Exception as exc:
                    if len(errors)<8:
                        errors.append((_name, str(exc)[:512]))
                    raise
            restore.append((proxy, existed, previous))
            proxy.traceRay = observed
            if hasattr(ray, "MCPOpticsTraceSignature"):
                ray.MCPOpticsTraceSignature = ""
        yield
        if errors:
            raise RuntimeError("OpticsWorkbench ray tracing failed: " + repr(errors[:8]))
    finally:
        for proxy, existed, previous in reversed(restore):
            if existed:
                proxy.traceRay = previous
            else:
                del proxy.traceRay


def _signature(document):
    items = []
    for obj in _objects(document):
        if _is_ray(obj):
            item = dict(name=obj.Name, label=obj.Label, kind="ray",
                placement=list(obj.getGlobalPlacement().toMatrix().A),
                settings=[getattr(obj, name, None) for name in
                    ("Power", "BeamNrColumns", "BeamNrRows", "BeamDistance", "MaxRayLength",
                     "MaxNrReflections", "Wavelength", "RayBundleType", "ConeAngle", "Order", "HideFirstPart")],
                ignored=[item.Name for item in getattr(obj,"IgnoredOpticalElements",[])],
                focal_point=list(getattr(obj,"FocalPoint",[])))
        else:
            bases = list(obj.Base)
            item = dict(name=obj.Name, label=obj.Label, kind=str(obj.OpticalType),
                placement=list(obj.getGlobalPlacement().toMatrix().A),
                settings=[getattr(obj, name, None) for name in
                    ("RefractionIndex", "Material", "Transparency", "collectStatistics",
                     "lpm", "GratingType", "order", "ray_order_override")],
                sellmeier=list(getattr(obj,"Sellmeier",[])),
                grating_plane=list(getattr(obj,"GratingLinesPlane",[])),
                geometry=[(base.Name, int(base.Shape.hashCode())) for base in bases],
                material_assignment=getattr(obj,"MCPOpticsMaterialJson",None),
                solid_bindings=getattr(obj,"MCPOpticsSolidBindingsJson",None))
        items.append(item)
    return hashlib.sha256(json.dumps(items, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _details(obj,document=None,App=None):
    result = dict(name=obj.Name, label=obj.Label, state=list(obj.State),
        kind="ray" if _is_ray(obj) else str(obj.OpticalType))
    if _is_ray(obj):
        result.update(power=bool(obj.Power), wavelength_nm=float(obj.Wavelength),
            beam_columns=int(obj.BeamNrColumns), beam_rows=int(obj.BeamNrRows),
            max_reflections=int(obj.MaxNrReflections), max_length_mm=float(obj.MaxRayLength),
            position_mm=list(obj.Placement.Base))
    else:
        result.update(base_names=[base.Name for base in obj.Base],
            collect_statistics=bool(obj.collectStatistics), transparency_percent=float(obj.Transparency))
        if hasattr(obj, "RefractionIndex"):
            from . import optics_materials
            result.update(refraction_index=float(obj.RefractionIndex), material=str(obj.Material))
            result['optical_material']=optics_materials.material_details(obj)
        if document is not None and App is not None:
            from . import optics_materials
            result.update(optics_materials.binding_details(document,obj,App))
    return result


def execute(command, params, App, Gui, document):
    if command not in COMMANDS:
        raise ValueError("Unknown optics command")
    module = _load(App, Gui)
    from . import optics_materials
    if command == 'list_optics_materials':
        return optics_materials.catalog(module,params.get('wavelength_nm',580.))
    objects = _objects(document)
    if command == 'get_optics_solid_geometry':
        return optics_materials.solid_geometry(document,params.get('object_name'),
            params.get('offset',0),params.get('limit',64),App)
    if command == "render_optics_scene":
        return _render(document, params, Gui)
    if command in MUTATIONS:
        rays = [obj for obj in objects if _is_ray(obj)]
        if len(rays) > MAX_RAYS or sum(_ray_budget(obj) for obj in rays) > MAX_SEGMENTS:
            raise ValueError("Document rays exceed the bounded optics trace budget")
    if command == "list_optics_objects":
        return dict(document=document.Name, objects=[_details(obj,document,App) for obj in objects],
            capabilities=capabilities(App, Gui))
    if command == "get_optics_hits":
        return _hits(document, params,App=App)
    if command == 'set_optics_material':
        obj=document.getObject(params.get('element_name'))
        if obj is None or str(getattr(obj,'OpticalType',''))!='lens':
            raise ValueError('Choose an existing lens optical wrapper')
        document.openTransaction('Set optical material')
        try:
            with _active_document(App,document), _trace_guard([ray for ray in objects if _is_ray(ray)]):
                if params.get('solid_references') is not None:
                    optics_materials.rebind_wrapper(document,obj,params['solid_references'],App)
                optics_materials.set_material(module,obj,material_name=params.get('material_name'),
                    refraction_index=params.get('refraction_index'),
                    specification_source=params.get('specification_source'))
                document.recompute()
            document.commitTransaction()
        except BaseException:
            document.abortTransaction();raise
        return dict(document=document.Name,object=_details(obj,document,App),trace_required=True)
    if command == "trace_optics_rays":
        names = params.get("ray_names")
        rays = [obj for obj in objects if _is_ray(obj)]
        if (type(names) is not list or not 1 <= len(names) <= MAX_RAYS or
                any(type(name) is not str for name in names) or len(set(names)) != len(names)):
            raise ValueError("Choose 1..32 distinct ray object names")
        by_name = {obj.Name: obj for obj in rays}
        if any(name not in by_name for name in names):
            raise ValueError("Choose existing ray object names in this document")
        labels = [obj.Label for obj in rays]
        if len(set(labels)) != len(labels):
            raise ValueError("Ray labels must be unique for reliable workbench hit attribution")
        # Recompute can execute other touched rays too; preflight the complete document.
        if len(rays) > MAX_RAYS or sum(_ray_budget(obj) for obj in rays) > MAX_SEGMENTS:
            raise ValueError("Document rays exceed the bounded optics trace budget")
        with _active_document(App, document), _trace_guard(rays):
            optics_materials.refresh_placements(document,[obj for obj in objects if hasattr(obj,'OpticalType')],App)
            if optics_materials.scene_findings(document,objects,App):
                raise ValueError('Optical material or solid assignment changed; inspect and reassign before tracing')
            for name in names:
                ray = by_name[name]
                ray.Power = True
                ray.touch()
            document.recompute()
        if any("Invalid" in obj.State or "Error" in obj.State for obj in objects):
            raise RuntimeError("Optics recompute reports invalid objects; inspect the document")
        if any(by_name[name].Shape.isNull() for name in names):
            raise RuntimeError("Optics tracing produced an empty ray shape")
        signature = _signature(document)
        for name in names:
            ray = by_name[name]
            if not hasattr(ray, "MCPOpticsTraceSignature"):
                ray.addProperty("App::PropertyString", "MCPOpticsTraceSignature", "MCP Optics")
            ray.MCPOpticsTraceSignature = signature
        return dict(document=document.Name, traced_rays=names, scene_signature=signature,
            objects=[_details(by_name[name]) for name in names],
            physical_validation_performed=False)
    name = _name(document, params.get("name", "OpticalRay" if command == "create_optics_ray" else "OpticalElement"))
    document.openTransaction("MCP create optics object")
    try:
        with _active_document(App, document), _trace_guard([obj for obj in objects if _is_ray(obj)]):
            if command == "create_optics_ray":
                obj = _create_ray(module, App, document, params)
            else:
                obj = _create_element(module, document, params, App=App)
            # Classic workbench hit properties use ray labels. Keep names stable/unique.
            obj.Label = name
            document.recompute()
        document.commitTransaction()
    except BaseException:
        document.abortTransaction()
        raise
    return dict(document=document.Name, object=_details(obj,document,App))


def _create_ray(module, App, document, params):
    columns = _integer(params.get("beam_columns", 1), "beam columns", 1, 128)
    rows = _integer(params.get("beam_rows", 1), "beam rows", 1, 128)
    reflections = _integer(params.get("max_reflections", 16), "maximum reflections", 1, 64)
    if columns * rows * (reflections + 1) > MAX_SEGMENTS:
        raise ValueError("Ray exceeds the bounded optics trace budget")
    rays = [obj for obj in _objects(document) if _is_ray(obj)]
    if len(rays) >= MAX_RAYS or sum(_ray_budget(obj) for obj in rays) + columns * rows * (reflections + 1) > MAX_SEGMENTS:
        raise ValueError("Document rays exceed the bounded optics trace budget")
    return module.makeRay(position=App.Vector(*_vector(params.get("position_mm", [0, 0, 0]), "position")),
        direction=App.Vector(*_vector(params.get("direction", [1, 0, 0]), "direction", True)),
        power=False, beamNrColumns=columns, beamNrRows=rows,
        beamDistance=_number(params.get("beam_spacing_mm", 1.), "beam spacing", 1.e-6, 1.e5),
        maxRayLength=_number(params.get("max_length_mm", 1000.), "maximum length", 1.e-6, 1.e6),
        maxNrReflections=reflections,
        wavelength=_number(params.get("wavelength_nm", 580.), "wavelength", 1., 1.e6))


def _create_element(module, document, params,App=None):
    from . import optics_materials
    kind = params.get("kind")
    if kind not in ("mirror", "absorber", "lens"):
        raise ValueError("Optical element kind must be mirror, absorber or lens")
    names = params.get("base_names")
    if (type(names) is not list or not 1 <= len(names) <= 64 or
            any(type(name) is not str for name in names) or len(set(names)) != len(names)):
        raise ValueError("Choose 1..64 distinct existing base object names")
    base = [document.getObject(name) for name in names]
    if any(obj is None or not hasattr(obj, "Shape") or obj.Shape.isNull() for obj in base):
        raise ValueError("Every optical base needs a nonempty shape")
    collect = params.get("collect_statistics", True)
    if type(collect) is not bool:
        raise ValueError("collect_statistics must be boolean")
    transparency = _number(params.get("transparency_percent", 100. if kind == "lens" else 0.), "transparency", 0., 100.)
    if not transparency.is_integer():
        raise ValueError("Installed workbench transparency requires an integer percent")
    options = dict(base=base, collectStatistics=collect, transparency=int(transparency))
    bindings=None
    if params.get('solid_references') is not None:
        if App is None:raise ValueError('Solid selection requires target FreeCAD context')
        bindings=optics_materials.selected_references(document,names,params['solid_references'],App)
        optics_materials.check_selection_overlap(document,bindings,App)
        base=optics_materials.make_binders(document,bindings,App)
        options['base']=base
    if kind == "lens":
        material_name=params.get('material_name')
        index=params.get('refraction_index')
        if material_name is None:
            index=_number(index,'refraction index',1.e-6,100.)
        elif index is not None:
            raise ValueError('Choose one installed material or one explicit refractive index')
        options.update(RefractionIndex=index if material_name is None else 0.,
            material='?' if material_name is None else material_name)
        obj = module.makeLens(**options)
        optics_materials.set_material(module,obj,material_name=material_name,refraction_index=index,
            specification_source=params.get('material_source'),require_source=False)
        if bindings is not None:optics_materials.bind_wrapper(obj,bindings)
        return obj
    if params.get('material_name') is not None or params.get('refraction_index') is not None:
        raise ValueError('Refractive material models require a lens wrapper')
    obj=(module.makeMirror if kind == "mirror" else module.makeAbsorber)(**options)
    if bindings is not None:optics_materials.bind_wrapper(obj,bindings)
    return obj


def _hits(document, params,App=None):
    obj = document.getObject(params.get("element_name"))
    if obj is None or not hasattr(obj, "OpticalType"):
        raise ValueError("Choose an existing optical element")
    offset = _integer(params.get("offset", 0), "hit offset", 0, 1000000)
    limit = _integer(params.get("limit", 128), "hit limit", 1, 256)
    rays = [ray for ray in _objects(document) if _is_ray(ray)]
    if len({ray.Label for ray in rays}) != len(rays):
        raise ValueError("Ray labels must be unique for reliable workbench hit attribution")
    signature = _signature(document)
    rows, total, current = [], 0, True
    for ray in rays:
        coordinates = getattr(obj, "HitCoordsFrom" + ray.Label, [])
        energies = getattr(obj, "EnergyFrom" + ray.Label, [])
        if len(coordinates) != len(energies):
            raise ValueError("Workbench hit coordinates and energies have different lengths")
        current = current and getattr(ray, "MCPOpticsTraceSignature", "") == signature
        start = max(0, offset - total)
        stop = min(len(coordinates), offset + limit - total)
        for index in range(start, max(start, stop)):
            point = _vector(list(coordinates[index]), "hit coordinate")
            energy = _number(energies[index], "hit energy percentage", 0., 100.)
            rows.append(dict(ray_name=ray.Name, point_mm=point, energy_percent=energy))
        total += len(coordinates)
    from . import optics_materials
    findings=optics_materials.scene_findings(document,_objects(document),App) if App is not None else []
    return dict(document=document.Name, element=obj.Name, offset=offset, returned=len(rows),
        total_hits=total, has_more=offset + len(rows) < total,
        next_offset=offset + len(rows) if offset + len(rows) < total else None,
        results_current=bool(rays) and current and not findings, scene_signature=signature, hits=rows,
        scene_findings=findings,
        physical_validation_performed=False)


def _render(document, params, Gui):
    """Deliver a target-rendered viewport image without shared filesystem access."""
    from .techdraw import image_size, MAX_PNG_BYTES
    from .bridge_server import _set_view_orientation
    width,height=image_size(params.get("width",1600),params.get("height",1200))
    fit=params.get("fit_view",True)
    if type(fit) is not bool:
        raise ValueError("fit_view must be boolean")
    view=Gui.getDocument(document.Name).activeView()
    orientation=params.get("orientation")
    if orientation is not None:
        _set_view_orientation(view,orientation)
    if fit:
        view.fitAll()
    Gui.updateGui()
    with TemporaryDirectory(prefix="mcpfreecad-optics-") as folder:
        path=Path(folder)/"scene.png"
        view.saveImage(str(path),width,height,"White")
        if not path.is_file() or not 0<path.stat().st_size<=MAX_PNG_BYTES:
            raise RuntimeError("Optics PNG is missing or exceeds the preview limit")
        png=path.read_bytes()
    return dict(document=document.Name,mime_type="image/png",width=width,height=height,
        byte_length=len(png),sha256=hashlib.sha256(png).hexdigest(),
        data_base64=base64.b64encode(png).decode("ascii"),orientation=orientation,
        fit_view=fit,scene_signature=_signature(document))
