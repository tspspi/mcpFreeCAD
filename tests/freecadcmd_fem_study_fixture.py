"""Headless CAD/CalculiX parameter study qualification."""

import json
import os
from pathlib import Path
import sys
import shutil
import traceback

import FreeCAD as App
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mcpfreecad.fem.cad_study import run_cad_study
from mcpfreecad.volume_mesh.freecad_regions import execute

root=Path(os.environ['MCPFREECAD_FEM_TEST_DIRECTORY'])


def main():
    document=App.newDocument('StudyReference')
    box=document.addObject('Part::Box','Beam')
    box.Length=3
    box.Width=2
    box.Height=2
    params=document.addObject('App::FeaturePython','Parameters')
    params.addProperty('App::PropertyLength','Width')
    params.Width=2
    linked=document.addObject('Part::Box','ParametricBox')
    linked.Length,linked.Height=3,2
    linked.setExpression('Width','Parameters.Width')
    unrestored=document.addObject('Part::FeaturePython','UnrestoredShape')
    unrestored.addProperty('App::PropertyLength','Width')
    unrestored.Width=2
    unrestored.Shape=Part.makeBox(3,2,2)
    document.recompute()
    execute('set_fem_mesh_regions', document, 'Beam', {
        'support':{'kind':'outer_plane','direction':[0,0,-1]},
        'load':{'kind':'outer_plane','direction':[0,0,1]}}, App.Vector)
    document.recompute()
    document.saveAs(str(root/'model.FCStd'))
    (root/'property-mode.json').write_text(json.dumps({'mode':box.getEditorMode('Width')}))
    App.closeDocument(document.Name)
    params={'library_root':str(root/'library'),'mesh_owner':'a'*64}
    spec=json.loads((root/'spec.json').read_text())
    result=run_cad_study(spec,root,params,App,Part,os.environ['MCPFREECAD_FEM_TEST_CCX'])
    (root/'done.json').write_text(json.dumps(result))
    if result['selected']:
        reproduction=root/'reproduction'
        reproduction.mkdir()
        shutil.copyfile(root/'model.FCStd',reproduction/'model.FCStd')
        spec['generation']={'method':'explicit','candidates':[result['selected']['parameters']]}
        spec['limits']['max_evaluations']=1
        replay=run_cad_study(spec,reproduction,params,App,Part,os.environ['MCPFREECAD_FEM_TEST_CCX'])
        (root/'reproduced.json').write_text(json.dumps(replay))
    original=App.openDocument(str(root/'model.FCStd'))
    assert original.getObject('Beam').Width.Value == 2
    assert original.getObject('Beam').Height.Value == 2
    App.closeDocument(original.Name)


try:
    main()
except BaseException:
    (root/'error.txt').write_text(traceback.format_exc())
    os._exit(1)
os._exit(0)
