"""Entrypoint for an isolated FreeCADCmd FEM meshing process."""

import json
import os
from pathlib import Path
import sys


def main():
    import resource
    import signal

    directory = Path(os.environ["MCPFREECAD_VOLUME_MESH_JOB"])
    request = json.loads((directory / 'request.json').read_text(encoding='utf-8'))
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(request['timeout_seconds'])
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_AS, (request['address_space_bytes'],) * 2)
    resource.setrlimit(resource.RLIMIT_FSIZE, (request['file_limit_bytes'],) * 2)
    # FreeCADCmd executes this installed script by filename.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from mcpfreecad.volume_mesh.export import boundary_sides, describe, write_calculix, write_native
    from mcpfreecad.volume_mesh.freecad_geometry import mesh_shape
    from mcpfreecad.volume_mesh.sweep import Limits, MeshError
    import Part

    try:
        if str(Part.OCC_VERSION) != request['occt_version']:
            raise MeshError("The mesh worker and FreeCAD use different OCCT versions.")
        limits = Limits(**request['limits'])
        shape = Part.Shape()
        shape.read(str(directory / 'solid.brep'))
        parameters = request['parameters'].copy()
        local_sizes = {}
        for name, size in parameters['local_sizes'].items():
            faces = request['source']['analysis_regions'].get(name, [name])
            for face in faces:
                local_sizes[face] = min(size, local_sizes.get(face, size))
        parameters['local_sizes'] = local_sizes
        mesh, details = mesh_shape(shape, Part, limits=limits, **parameters)
        groups = boundary_sides(mesh, limits)
        source = request['source'] | details
        metadata = (write_native(directory / 'mesh.zip', mesh, groups, source)
                    if 'native' in request['formats'] else describe(mesh, groups, source))
        result = {'mesh': metadata}
        if 'calculix' in request['formats']:
            result['calculix'] = write_calculix(directory / 'mesh.inp', mesh, groups, source)
        (directory / 'result.json').write_text(json.dumps(result, allow_nan=False), encoding='utf-8')
    except (MeshError, MemoryError, ValueError, RuntimeError) as error:
        message = str(error) if not isinstance(error, MemoryError) else 'Mesh worker exceeded available memory.'
        (directory / 'result.json').write_text(json.dumps({'error': message}), encoding='utf-8')


if __name__ in {'__main__', 'worker'}:
    try:
        main()
    except Exception:
        import traceback
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
