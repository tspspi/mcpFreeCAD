"""Saved geometric selectors for named FEM boundary regions."""

import json
from math import hypot, isfinite
import re

from .sweep import MeshError


PROPERTY = 'MCPFEMRegionDefinitions'
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_.-]{0,63}')


def _vector(value, label, *, direction=False):
    if (not isinstance(value, (tuple, list)) or len(value) != 3
            or any(type(component) not in (int, float) or not isfinite(component) for component in value)):
        raise MeshError(f'{label} must contain three finite numbers.')
    if direction:
        length = hypot(*value)
        if not isfinite(length) or not length:
            raise MeshError(f'{label} must be a nonzero direction.')
        return [component / length for component in value]
    return list(value)


def validate_definitions(definitions):
    if not isinstance(definitions, dict) or len(definitions) > 64:
        raise MeshError('Specify at most 64 named FEM regions.')
    clean = {}
    for name, spec in definitions.items():
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise MeshError('Region names must begin with a letter and use up to 64 letters, digits, dots, dashes or underscores.')
        if re.fullmatch(r'Face[0-9]+', name):
            raise MeshError(f'{name}: A region name cannot be a CAD face identifier.')
        if not isinstance(spec, dict):
            raise MeshError(f'{name}: A geometric selector is required.')
        kind = spec.get('kind')
        expected = spec.get('expected_faces', 1)
        if type(expected) is not int or not 1 <= expected <= 64:
            raise MeshError(f'{name}: expected_faces must be from 1 to 64.')
        if kind == 'outer_plane' and set(spec) <= {'kind', 'direction', 'expected_faces'}:
            clean[name] = dict(kind=kind, direction=_vector(spec.get('direction'), name, direction=True),
                               expected_faces=expected)
        elif kind == 'cylinder' and set(spec) <= {'kind', 'origin', 'direction', 'radius', 'expected_faces'}:
            radius = spec.get('radius')
            if radius is not None and (type(radius) not in (int, float)
                                       or not isfinite(radius) or radius <= 0):
                raise MeshError(f'{name}: radius must be positive and finite.')
            clean[name] = dict(kind=kind, origin=_vector(spec.get('origin'), name),
                               direction=_vector(spec.get('direction'), name, direction=True),
                               expected_faces=expected)
            if radius is not None:
                clean[name]['radius'] = radius
        elif kind == 'inner_shell' and set(spec) <= {'kind', 'seed', 'expected_faces'}:
            clean[name] = dict(kind=kind, seed=_vector(spec.get('seed'), name), expected_faces=expected)
        else:
            raise MeshError(f'{name}: Use an outer_plane, cylinder or inner_shell selector with supported fields.')
    return clean


def _cad_faces(shape):
    solids = shape.Solids
    if len(solids) == 1:
        return [(f'Face{i}', face) for i, face in enumerate(shape.Faces, 1)]
    return [(f'Solid{s}/Face{i}', face) for s, solid in enumerate(solids, 1)
            for i, face in enumerate(solid.Faces, 1)]


def _match_faces(faces, spec, vector, tolerance):
    direction = vector(*spec['direction'])
    if spec['kind'] == 'outer_plane':
        candidates = [(name, face.CenterOfMass.dot(direction)) for name, face in faces
                      if type(face.Surface).__name__ == 'Plane'
                      and face.normalAt(0, 0).dot(direction) >= 1 - 1e-10]
        if not candidates:
            return []
        maximum = max(offset for _, offset in candidates)
        return [name for name, offset in candidates if maximum - offset <= tolerance]
    origin = vector(*spec['origin'])
    radius = spec.get('radius')
    matches = []
    for name, face in faces:
        surface = face.Surface
        if type(surface).__name__ != 'Cylinder':
            continue
        if abs(abs(surface.Axis.dot(direction)) - 1) > 1e-10:
            continue
        if (surface.Center - origin).cross(direction).Length > tolerance:
            continue
        if radius is None or abs(radius - surface.Radius) <= tolerance:
            matches.append(name)
    return matches


def _match_shell(shape, faces, seed, tolerance):
    import Part

    match = []
    for solid in shape.Solids:
        if len(solid.Shells) < 2 or solid.isInside(seed, tolerance, False):
            continue
        shells = sorted((Part.makeSolid(shell) for shell in solid.Shells),
                        key=lambda shell: shell.Volume, reverse=True)
        match.extend(face for shell in shells[1:] if shell.isInside(seed, tolerance, False)
                     for face in shell.Faces)
    return [name for name, face in faces if any(face.isSame(candidate) for candidate in match)]


def resolve_regions(obj, definitions, vector):
    if not definitions:
        return {}, {}
    shape = getattr(obj, 'Shape', None)
    if shape is None or shape.isNull() or not shape.Solids:
        raise MeshError('Select an object with a solid shape.')
    if hasattr(obj, 'Placement'):
        shape = shape.copy(False, False)
        shape.Placement = obj.Placement.inverse() * shape.Placement
    faces = _cad_faces(shape)
    tolerance = max(1e-7, 1e-9 * shape.BoundBox.DiagonalLength)
    resolved, issues = {}, {}
    for name, spec in definitions.items():
        if spec['kind'] == 'inner_shell':
            matches = _match_shell(shape, faces, vector(*spec['seed']), tolerance)
        else:
            matches = _match_faces(faces, spec, vector, tolerance)
        if len(matches) == spec['expected_faces']:
            resolved[name] = matches
        else:
            issues[name] = {'expected_faces': spec['expected_faces'], 'matches': matches}
    return resolved, issues


def _raise_unresolved(issues):
    if issues:
        name, issue = next(iter(issues.items()))
        count = len(issue['matches'])
        raise MeshError(f"FEM region {name!r} resolved to {count} faces; "
                        f"expected {issue['expected_faces']}. Review its saved selector.")


def saved_definitions(obj):
    raw = getattr(obj, PROPERTY, '')
    if not raw:
        return {}
    if not isinstance(raw, str) or len(raw) > 65_536:
        raise MeshError('Saved FEM region definitions exceed the supported size.')
    try:
        return validate_definitions(json.loads(raw))
    except (TypeError, ValueError) as exc:
        raise MeshError(f'Invalid saved FEM region definitions: {exc}') from exc


def snapshot_regions(obj, vector):
    definitions = saved_definitions(obj)
    if definitions and vector is None:
        from FreeCAD import Vector
        vector = Vector
    resolved, issues = resolve_regions(obj, definitions, vector)
    _raise_unresolved(issues)
    return resolved


def execute(command, document, object_name, definitions, vector):
    obj = document.getObject(object_name)
    if obj is None or getattr(obj, 'Shape', None) is None:
        raise MeshError('Select an object with a solid shape.')
    if command == 'set_fem_mesh_regions':
        definitions = validate_definitions(definitions)
        resolved, issues = resolve_regions(obj, definitions, vector)
        _raise_unresolved(issues)
        if PROPERTY not in obj.PropertiesList:
            obj.addProperty('App::PropertyString', PROPERTY, 'FEM Meshing',
                            'Named geometry selectors serialized for FEM meshing')
        setattr(obj, PROPERTY, json.dumps(definitions, sort_keys=True))
    else:
        definitions = saved_definitions(obj)
        resolved, issues = resolve_regions(obj, definitions, vector)
    return {'object': obj.Name, 'definitions': definitions, 'resolved': resolved, 'unresolved': issues}
