"""Native FreeCAD FEM overlays derived from immutable numerical fields."""

from array import array
import json
import re
from math import hypot, isfinite
from pathlib import Path

from .inspection import scalar_values
from .quantities import ContractError
from .results import result_registry
from .surface_display import create_element_surface


_PALETTE = ((.267, .004, .329), (.230, .322, .546), (.128, .566, .551),
            (.369, .789, .383), (.993, .906, .144))
_TET_ORDER = {4: (1, 0, 2, 3), 10: (1, 0, 2, 3, 4, 6, 5, 8, 7, 9)}
_DISPLAY_UNITS = {'mechanics.displacement': 'mm', 'mechanics.stress': 'MPa',
                  'mechanics.von_mises_stress': 'MPa'}


def color_at(value, low, high):
    fraction = .5 if high == low else max(0., min(1., (value-low)/(high-low)))
    position = fraction * (len(_PALETTE)-1)
    index = min(int(position), len(_PALETTE)-2)
    weight = position-index
    return tuple(a+(b-a)*weight for a, b in zip(_PALETTE[index], _PALETTE[index+1]))


def _matching_mesh(field, mesh):
    if field['domain'].get('kind') != 'mesh' or field['domain'].get('sha256') != mesh.sha256:
        raise ContractError('Visualization requires the exact result mesh identity.')


def _display_samples(field, scalars, mesh):
    association = field['association']
    shape = field['shape']
    if association == 'node' and shape[:-1] == [mesh.node_count]:
        return scalars, 'node', 'original_nodal_samples'
    count = mesh.manifest['elements']['count']
    if association == 'element' and shape[:-1] == [count]:
        return scalars, 'element', 'original_element_samples'
    if association != 'integration_point' or len(shape) != 3 or shape[0] != count:
        raise ContractError('The selected field needs a nodal or element visualization mapping.')
    points = shape[1]
    weights = field['axes'][1].get('weights')
    if (not isinstance(weights, list) or len(weights) != points
            or any(type(w) not in (int, float) or not isfinite(w) or w <= 0 for w in weights)):
        raise ContractError('Integration-point display requires declared positive quadrature weights.')
    total = sum(weights)
    if not isfinite(total):
        raise ContractError('Quadrature weight sum must be finite.')
    means = array('d', (sum(scalars[element*points+i]*(weight/total) for i, weight in enumerate(weights))
                        for element in range(count)))
    return means, 'element', 'quadrature_weighted_element_mean'


def prepare_overlay(mesh, manifest, fields, values, field_id, *, component=None, display_unit=None,
                    complex_projection=None, value_range=None, deformation_scale=0., mode_amplitude_mm=None):
    """Prepare display coordinates and scalars without requiring a CAD process."""
    if manifest['status'] != 'completed':
        raise ContractError('Visualization requires a completed result.')
    if type(deformation_scale) not in (int, float) or not isfinite(deformation_scale):
        raise ContractError('Deformation scale must be finite.')
    field = fields[field_id]
    _matching_mesh(field, mesh)
    scalars, selected = scalar_values(field, values[field_id], component, complex_projection)
    scalars, association, method = _display_samples(field, scalars, mesh)
    registry = result_registry(manifest)
    quantity = registry.quantity(field['quantity'], field.get('quantity_revision', 1))
    unit = display_unit or _DISPLAY_UNITS.get(quantity.identifier, field['unit'])
    registry.compatible_unit(quantity, unit)
    if unit != field['unit']:
        scalars = array('d', (registry.convert(value, field['unit'], unit) for value in scalars))
    if not scalars or not all(map(isfinite, scalars)):
        raise ContractError('Display samples must be finite and nonempty.')
    actual = [min(scalars), max(scalars)]
    if value_range is None:
        value_range = actual[:]
    if (not isinstance(value_range, list) or len(value_range) != 2
            or any(type(v) not in (int, float) or not isfinite(v) for v in value_range)
            or value_range[0] > value_range[1]):
        raise ContractError('Display range must contain two ordered finite values.')
    points = mesh.points
    if mode_amplitude_mm is not None:
        if (type(mode_amplitude_mm) not in (int,float) or not isfinite(mode_amplitude_mm) or deformation_scale):
            raise ContractError('Choose either physical displacement scaling or finite illustrative mode amplitude.')
        mode=fields.get('mode_shape')
        if mode is None or mode['quantity']!='mechanics.mode_shape':
            raise ContractError('Modal deformation requires a normalized mode shape.')
        _matching_mesh(mode,mesh)
        if mode['shape']!=[mesh.node_count,3] or mode['frame']!='document_world':
            raise ContractError('Select one document-world nodal mode.')
        points=array('d',(coordinate+mode_amplitude_mm*v for coordinate,v in zip(mesh.points,values['mode_shape'])))
        if not all(map(isfinite,points)):
            raise ContractError('Mode deformation produced nonfinite coordinates.')
    elif deformation_scale:
        displacement = fields.get('displacement')
        if displacement is None or displacement['quantity'] != 'mechanics.displacement':
            raise ContractError('The result has no compatible displacement field.')
        _matching_mesh(displacement, mesh)
        if (displacement['association'] != 'node' or displacement['shape'] != [mesh.node_count, 3]
                or displacement['frame'] != 'document_world' or displacement['dtype'].startswith('c')):
            raise ContractError('Deformation requires a real document-world nodal displacement vector.')
        points = array('d', (coordinate + deformation_scale*registry.convert(value, displacement['unit'], 'mm')
                             for coordinate, value in zip(mesh.points, values['displacement'])))
        if not all(map(isfinite, points)):
            raise ContractError('Deformation produced nonfinite coordinates.')
    metadata = {'field_id': field_id, 'quantity': field['quantity'], 'display_unit': unit,
                'component': selected, 'complex_projection': complex_projection, 'frame': field['frame'],
                'display_association': association, 'display_method': method,
                'value_range': value_range, 'actual_display_range': actual,
                'deformation_scale': deformation_scale, 'mesh_sha256': mesh.sha256,
                'palette': 'viridis_linear',
                **({'mode_amplitude_mm':mode_amplitude_mm,'modal_deformation':'illustrative_not_physical'}
                   if mode_amplitude_mm is not None else {})}
    return points, scalars, metadata


def prepare_vectors(mesh, field, values, points, *, max_vectors=200, arrow_length_mm=1.,
                    vector_reference=None):
    """Sample document-world real vectors, with physically proportional glyph lengths."""
    _matching_mesh(field, mesh)
    if (field['components'] != ['x', 'y', 'z'] or field['frame'] != 'document_world'
            or field['dtype'].startswith('c')):
        raise ContractError('Vector glyphs require real document-world Cartesian vectors.')
    if type(max_vectors) is not int or not 1 <= max_vectors <= 5000:
        raise ContractError('Vector glyph count must be in 1..5000.')
    if type(arrow_length_mm) not in (int, float) or not isfinite(arrow_length_mm) or arrow_length_mm <= 0:
        raise ContractError('Arrow length must be positive and finite.')
    components = [_display_samples(field, values[i::3], mesh) for i in range(3)]
    axes = [component[0] for component in components]
    association, method = components[0][1:]
    count = len(axes[0])
    maximum = max(hypot(*vector) for vector in zip(*axes))
    if not isfinite(maximum):
        raise ContractError('Vector magnitudes must be finite.')
    reference = maximum if vector_reference is None else vector_reference
    if type(reference) not in (int, float) or not isfinite(reference) or reference < 0:
        raise ContractError('Vector reference magnitude must be finite and nonnegative.')
    if reference == 0 and maximum:
        raise ContractError('A nonzero vector field needs a positive reference magnitude.')
    # Deterministically sample nonzero vectors, spreading glyphs across entity order.
    nonzero = sum(any(vector) for vector in zip(*axes))
    arrows = []
    rank = 0
    selected = 0
    for i, vector in enumerate(zip(*axes)):
        if not any(vector):
            continue
        if rank == selected*nonzero//min(max_vectors, nonzero):
            if association == 'node':
                origin = tuple(points[3*i:3*i+3])
            else:
                cell = mesh.elements[i*mesh.element_width:i*mesh.element_width+4]
                origin = tuple(sum(points[3*n+j]/4 for n in cell) for j in range(3))
            delta = tuple((value/reference)*arrow_length_mm for value in vector)
            if not all(map(isfinite, delta)):
                raise ContractError('Vector glyph displacement is nonfinite.')
            if hypot(*delta) >= 1e-8:
                arrows.append((origin, delta))
            selected += 1
        rank += 1
    return arrows, {'count': len(arrows), 'reference_magnitude': reference,
                    'maximum_magnitude': maximum, 'unit': field['unit'],
                    'reference_arrow_length_mm': arrow_length_mm, 'display_method': method,
                    'association': association, 'sampling': 'uniform_nonzero_entity_order'}


def _create_vector_object(document, arrows, parent):
    import FreeCAD as App
    import Part

    edges = []
    for origin, delta in arrows:
        start = App.Vector(*origin)
        direction = App.Vector(*delta)
        length = direction.Length
        if length < 1e-8:
            continue
        end = start + direction
        axis = direction / length
        tangent = axis.cross(App.Vector(1, 0, 0) if abs(axis.x) < .8 else App.Vector(0, 1, 0))
        tangent.normalize()
        tip = end - axis*(length*.25)
        edges.extend((Part.makeLine(start, end), Part.makeLine(end, tip+tangent*(length*.12)),
                      Part.makeLine(end, tip-tangent*(length*.12))))
    if not edges:
        return None
    obj = document.addObject('Part::Feature', 'FEMVectors')
    try:
        obj.Shape = Part.makeCompound(edges)
        obj.Label = 'FEM vector glyphs'
        obj.addProperty('App::PropertyLink', 'FEMVectorParent', 'FEM')
        obj.FEMVectorParent = parent
        obj.setEditorMode('FEMVectorParent', 1)
        obj.ViewObject.LineColor = (.15, .15, .15)
        obj.ViewObject.LineWidth = 2.
        return obj
    except Exception:
        document.removeObject(obj.Name)
        raise


def _metadata(obj, owner):
    if obj is None or 'FEMOverlayMetadata' not in getattr(obj, 'PropertiesList', ()):
        raise ContractError('Unknown FEM overlay.')
    metadata = json.loads(obj.FEMOverlayMetadata)
    if metadata.get('owner') != owner:
        raise ContractError('FEM overlay is unavailable for this owner.')
    return metadata


def create_overlay(document, mesh, points, scalars, metadata, owner, run_id, result_sha256,
                   *, hide_source=False, wireframe=False, arrows=None, vector_only=False):
    """Create a native FEM mesh display, preserving the original CAD geometry."""
    import Fem

    source = mesh.manifest.get('source', {})
    source_object = None
    if hide_source and source.get('document') == document.Name and source.get('object'):
        source_object = document.getObject(source['object'])
    if source_object is not None:
        for other in document.Objects:
            if 'FEMOverlayMetadata' in getattr(other, 'PropertiesList', ()):
                if json.loads(other.FEMOverlayMetadata).get('hidden_source') == source_object.Name:
                    raise ContractError('A FEM overlay already manages this source visibility.')
    native = Fem.FemMesh()
    for index in range(mesh.node_count):
        native.addNode(*points[3*index:3*index+3], index+1)
    width = mesh.element_width
    for index in range(mesh.manifest['elements']['count']):
        cell = mesh.elements[index*width:(index+1)*width]
        if width == 3:
            native.addFace([node+1 for node in cell], index+1)
        else:
            native.addVolume([cell[i]+1 for i in _TET_ORDER[width]], index+1)
    if (native.NodeCount != mesh.node_count or
            (native.FaceCount if width == 3 else native.VolumeCount) != mesh.manifest['elements']['count']):
        raise ContractError('FreeCAD did not reproduce the required display mesh.')
    obj = document.addObject('Fem::FemMeshObject', 'FEMOverlay')
    previous_visibility = source_object.ViewObject.Visibility if source_object is not None else None
    metadata = {**metadata, 'overlay_id': obj.Name, 'run_id': run_id, 'result_sha256': result_sha256,
                'document': document.Name, 'owner': owner,
                'hidden_source': source_object.Name if source_object is not None else None,
                'previous_visibility': previous_visibility}
    vector_obj = None
    surface_obj = None
    try:
        obj.FemMesh = native
        obj.Label = f'FEM {metadata["field_id"]} ({metadata["display_unit"]})'
        obj.addProperty('App::PropertyString', 'FEMOverlayMetadata', 'FEM')
        obj.FEMOverlayMetadata = json.dumps(metadata, allow_nan=False)
        obj.setEditorMode('FEMOverlayMetadata', 1)
        document.recompute()
        view = obj.ViewObject
        if view is None:
            raise ContractError('FEM overlay rendering requires the FreeCAD GUI.')
        view.DisplayMode = 'Faces & Wireframe' if wireframe else 'Faces'
        if width==3 and 'BackfaceCulling' in view.PropertiesList:
            # A planar section is observable from either side. Native FEM
            # triangle winding must not hide the complete section.
            view.BackfaceCulling=False
        if width==3:
            # Unlike a shaded 3D object, a scalar section is a color plot.
            # A headlight/specular highlight must not wash out its palette.
            try:
                material=view.ShapeAppearance[0]
                material.AmbientColor=(0.,0.,0.)
                material.SpecularColor=(0.,0.,0.)
                material.EmissiveColor=(0.,0.,0.)
                material.Shininess=0.
                view.ShapeAppearance=[material]
                metadata['slice_lighting']='non_specular_palette'
            except (AttributeError,RuntimeError,TypeError,IndexError,ValueError):
                metadata['slice_lighting']='native_shaded'
            obj.FEMOverlayMetadata=json.dumps(metadata,allow_nan=False)

        low, high = metadata['value_range']
        colors = {index+1: color_at(value, low, high) for index, value in enumerate(scalars)}
        if metadata['display_association'] == 'node':
            view.ColorMode = 'ByNode'
            view.NodeColor = colors
        else:
            view.ColorMode = 'ByElement'
            view.ElementColor = colors
            if width in (4,10):
                # Native volume display can leave exterior tessellation
                # faces with unrelated default colors. Explicit boundary
                # triangles carry the exact incident-cell display scalar.
                surface_obj=create_element_surface(document,mesh,points,obj,colors,wireframe)
                metadata['surface_object']=surface_obj.Name
                metadata['surface_face_count']=surface_obj.FemMesh.FaceCount
                metadata['surface_display']='explicit_incident_cell_triangles'
                obj.FEMOverlayMetadata=json.dumps(metadata,allow_nan=False)
        if arrows is not None:
            vector_obj = _create_vector_object(document, arrows, obj)
            metadata['vector_object'] = vector_obj.Name if vector_obj else None
            metadata['vector_only'] = vector_only
            obj.FEMOverlayMetadata = json.dumps(metadata, allow_nan=False)
        view.Visibility = not vector_only and surface_obj is None
        if surface_obj is not None:
            surface_obj.ViewObject.Visibility=not vector_only
        if source_object is not None:
            source_object.ViewObject.Visibility = False
        return {key: value for key, value in metadata.items() if key != 'owner'}
    except Exception:
        if surface_obj is not None:
            document.removeObject(surface_obj.Name)
        if vector_obj is not None:
            document.removeObject(vector_obj.Name)
        document.removeObject(obj.Name)
        if source_object is not None:
            source_object.ViewObject.Visibility = previous_visibility
        document.recompute()
        raise


def overlay_info(document, overlay_id, owner):
    return {key: value for key, value in _metadata(document.getObject(overlay_id), owner).items() if key != 'owner'}


def clear_overlay(document, overlay_id, owner):
    obj = document.getObject(overlay_id)
    metadata = _metadata(obj, owner)
    source = document.getObject(metadata['hidden_source']) if metadata.get('hidden_source') else None
    vector_obj = document.getObject(metadata['vector_object']) if metadata.get('vector_object') else None
    if vector_obj is not None and getattr(vector_obj, 'FEMVectorParent', None) == obj:
        document.removeObject(vector_obj.Name)
    surface_obj=document.getObject(metadata['surface_object']) if metadata.get('surface_object') else None
    if surface_obj is not None and getattr(surface_obj,'FEMSurfaceParent',None)==obj:
        document.removeObject(surface_obj.Name)
    document.removeObject(obj.Name)
    if source is not None:
        source.ViewObject.Visibility = metadata['previous_visibility']
    document.recompute()
    return {'overlay_id': overlay_id, 'cleared': True}


_CAMERA_FIELDS = {'position': 3, 'orientation': 4, 'focalDistance': 1,
                  'height': 1, 'heightAngle': 1, 'nearDistance': 1, 'farDistance': 1,
                  'aspectRatio': 1}


def camera_state(view):
    """Extract numeric camera fields from the native Inventor camera description."""
    kind = view.getCameraType()
    text = view.getCamera()
    state = {'type': kind}
    for name, count in _CAMERA_FIELDS.items():
        match = re.search(r'^\s*'+name+r'\s+([^\n\r}]+)', text, re.MULTILINE)
        if match:
            values = [float(value) for value in match.group(1).split()]
            if len(values) != count or not all(map(isfinite, values)):
                raise ContractError('Invalid native camera field.')
            state[name] = values if count > 1 else values[0]
    _camera_description(state)
    return state


def _camera_description(camera):
    """Construct a camera from validated numeric fields; never accept scene text."""
    if not isinstance(camera, dict) or camera.get('type') not in ('Orthographic', 'Perspective'):
        raise ContractError('Invalid FEM camera type.')
    kind = camera['type']
    extent = 'height' if kind == 'Orthographic' else 'heightAngle'
    required = ('position', 'orientation', 'focalDistance', extent)
    if any(name not in camera for name in required):
        raise ContractError('Incomplete FEM camera pose.')
    if set(camera)-{'type', *_CAMERA_FIELDS}:
        raise ContractError('Unknown FEM camera property.')
    lines = ['#Inventor V2.1 ascii', kind+'Camera {']
    for name, count in _CAMERA_FIELDS.items():
        if name not in camera:
            continue
        value = camera[name]
        values = [value] if count == 1 else value
        if (not isinstance(values, list) or len(values) != count
                or any(type(v) not in (int, float) or not isfinite(v) for v in values)):
            raise ContractError('Invalid FEM camera '+name+'.')
        if name in ('focalDistance', 'height', 'heightAngle', 'aspectRatio') and value <= 0:
            raise ContractError('Invalid FEM camera '+name+'.')
        lines.append('  '+name+' '+' '.join(format(v, '.17g') for v in values))
    return '\n'.join(lines+['}'])


def apply_camera(view, camera):
    """Restore a previously captured pose, without fitting to new geometry."""
    description = _camera_description(camera)
    if view.getCameraType() != camera['type']:
        view.setCameraType(camera['type'])
    view.setCamera(description)


def capture_overlay(document, gui, overlay_id, owner, destination, *, width=1200, height=900,
                    orientation=None, fit_view=True, camera=None, annotation=None):
    """Capture an isolated native FEM view, with an explicit scalar legend."""
    from PySide import QtCore, QtGui

    if (type(width) is not int or type(height) is not int or width < 320 or height < 240
            or width*height > 4_194_304 or width > 4096 or height > 4096):
        raise ContractError('FEM frame dimensions are outside the rendering budget.')
    obj = document.getObject(overlay_id)
    metadata = _metadata(obj, owner)
    gui_document = gui.getDocument(document.Name)
    view = gui_document.activeView()
    methods = {'isometric': 'viewAxonometric', 'front': 'viewFront', 'back': 'viewRear',
               'top': 'viewTop', 'bottom': 'viewBottom', 'left': 'viewLeft', 'right': 'viewRight'}
    if orientation is not None and orientation not in methods:
        raise ContractError('Unknown FEM view orientation.')
    if camera is not None and orientation is not None:
        raise ContractError('Choose either a camera pose or a view orientation.')
    if camera is not None:
        fit_view = False
    visible = [(item, item.ViewObject.Visibility) for item in document.Objects if item.ViewObject is not None]
    destination = Path(destination)
    raw = destination.with_suffix('.raw.png')
    get_animation = getattr(view, 'isAnimationEnabled', None)
    set_animation = getattr(view, 'setAnimationEnabled', None)
    animated = bool(get_animation()) if callable(get_animation) and callable(set_animation) else None
    # Keep the rendered viewport constant across scalar and vector frames.
    band = 92
    try:
        if animated is not None:
            set_animation(False)
        for item, _ in visible:
            item.ViewObject.Visibility = (((item.Name == (metadata.get('surface_object') or obj.Name))
                                           and not metadata.get('vector_only'))
                                          or item.Name == metadata.get('vector_object'))
        if camera is not None:
            apply_camera(view, camera)
        if orientation:
            getattr(view, methods[orientation])()
        if fit_view:
            view.fitAll()
        gui.updateGui()
        captured_camera = camera_state(view)
        view.saveImage(str(raw), width, height-band, 'White')
        source = QtGui.QImage(str(raw))
        if source.isNull():
            raise ContractError('FreeCAD returned an empty FEM frame.')
        output = QtGui.QImage(width, height, QtGui.QImage.Format_RGB32)
        output.fill(QtGui.QColor('white'))
        painter = QtGui.QPainter(output)
        try:
            painter.drawImage(0, 0, source)
            painter.setFont(QtGui.QFont('Sans Serif', 10))
            painter.setPen(QtGui.QColor('#203040'))
            y = height-band
            deform=(f'illustrative mode amplitude {metadata["mode_amplitude_mm"]:g} mm'
                    if 'mode_amplitude_mm' in metadata else f'deformation ×{metadata["deformation_scale"]:g}')
            sample='  '.join(f'{name}={item.get("value",item["index"]):g} {item.get("unit","")}'
                            for name,item in metadata.get('axis_selection',{}).items())
            title=f'{metadata["field_id"]} / {metadata["component"]} [{metadata["display_unit"]}]  |  {deform}'
            if sample: title+='  |  '+sample
            painter.drawText(16,y+16,painter.fontMetrics().elidedText(title,QtCore.Qt.ElideRight,width-32))
            if annotation:
                painter.drawText(16,y+33,painter.fontMetrics().elidedText(str(annotation),QtCore.Qt.ElideRight,width-32))
                y += 20
            if 'slice' in metadata:
                plane = metadata['slice']
                origin = ', '.join(f'{v:.5g}' for v in plane['origin_mm'])
                normal = ', '.join(f'{v:.5g}' for v in plane['normal'])
                painter.drawText(16, y+33, f'Slice: ({origin}) mm, normal ({normal})')
                y += 20
            if 'vectors' in metadata:
                vectors = metadata['vectors']
                painter.drawText(16, y+33, f'Arrow: {vectors["reference_arrow_length_mm"]:g} mm = '
                                 f'{vectors["reference_magnitude"]:g} {vectors["unit"]}')
                y += 20
            if not metadata.get('vector_only'):
                left, span = 16, width-32
                low, high = metadata['value_range']
                for index in range(span):
                    color = color_at(low+(high-low)*index/max(1, span-1), low, high)
                    painter.setPen(QtGui.QColor.fromRgbF(*color))
                    painter.drawLine(left+index, y+24, left+index, y+38)
                painter.setPen(QtGui.QColor('#203040'))
                painter.drawText(QtCore.QRect(left, y+40, span, 24), QtCore.Qt.AlignLeft, f'{low:.6g}')
                painter.drawText(QtCore.QRect(left, y+40, span, 24), QtCore.Qt.AlignRight, f'{high:.6g}')
        finally:
            painter.end()
        if not output.save(str(destination), 'PNG'):
            raise ContractError('Could not write FEM frame.')
    finally:
        if animated is not None:
            set_animation(animated)
        raw.unlink(missing_ok=True)
        for item, was_visible in visible:
            item.ViewObject.Visibility = was_visible
        gui.updateGui()
    return {'overlay_id': overlay_id, 'run_id': metadata['run_id'], 'result_sha256': metadata['result_sha256'],
            'mesh_sha256': metadata['mesh_sha256'], 'width': width, 'height': height,
            'orientation': orientation, 'fit_view': fit_view, 'camera': captured_camera, 'field_id': metadata['field_id'],
            'component': metadata['component'], 'display_unit': metadata['display_unit'],
            'display_method': metadata['display_method'],
            'value_range': metadata['value_range'], 'deformation_scale': metadata['deformation_scale'],
            **({'surface_display':metadata['surface_display'],'surface_face_count':metadata['surface_face_count']}
               if 'surface_display' in metadata else {}),
            **({'slice': metadata['slice'],'slice_lighting':metadata.get('slice_lighting','native_shaded')}
               if 'slice' in metadata else {}),
            **({'axis_selection':metadata['axis_selection']} if 'axis_selection' in metadata else {}),
            **({'mode_amplitude_mm':metadata['mode_amplitude_mm'],'modal_deformation':metadata['modal_deformation']}
               if 'mode_amplitude_mm' in metadata else {}),
            **({'vectors': metadata['vectors'], 'vector_only': metadata.get('vector_only', False)}
               if 'vectors' in metadata else {})}
