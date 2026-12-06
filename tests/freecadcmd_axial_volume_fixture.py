"""Isolated native CAD recognition and stable axial boundary selectors."""

import json
import os
from pathlib import Path
import sys

import FreeCAD as App
import Part

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mcpfreecad.volume_mesh.freecad_geometry import mesh_shape
from mcpfreecad.volume_mesh.freecad_regions import execute
from mcpfreecad.volume_mesh.export import boundary_sides,write_native
from mcpfreecad.volume_mesh.handoff import read_native
from mcpfreecad.volume_mesh.sweep import Limits,MeshError

root=Path(os.environ['MCPFREECAD_FEM_TEST_DIRECTORY'])
doc=App.newDocument('SteppedVolume')
obj=doc.addObject('Part::Feature','Solid')
shape=Part.makeCylinder(2,2).fuse(Part.makeCylinder(3,2,App.Vector(0,0,2)))
shape=shape.fuse(Part.makeCylinder(2,2,App.Vector(0,0,4))).removeSplitter()
obj.Shape=shape
obj.Placement=App.Placement(App.Vector(4,-2,9),App.Rotation(App.Vector(1,1,0),42))
doc.recompute()
saved=execute('set_fem_mesh_regions',doc,'Solid',{
    'middle':{'kind':'union','expected_faces':3,'members':[
        {'kind':'cylinder','origin':[0,0,0],'direction':[0,0,1],'radius':3,'axial_interval':[2,4]},
        {'kind':'plane','origin':[0,0,2],'direction':[0,0,-1]},
        {'kind':'plane','origin':[0,0,4],'direction':[0,0,1]}]},
    'lower':{'kind':'cylinder','origin':[0,0,0],'direction':[0,0,1],'radius':2,'axial_interval':[0,2]},
},App.Vector)
assert len(saved['resolved']['middle'])==3
assert len(saved['resolved']['lower'])==1
snapshot=obj.Shape.copy()
mesh,details=mesh_shape(snapshot,Part,deflection=.1,material_region='Solid',order=2,
                        size=1.5,layer_size=1,limits=Limits(max_bytes=32<<20))
assert details['meshing_method']=='stepped_axial_sweep',details
assert mesh.minimum_mean_ratio>.1
groups=boundary_sides(mesh)
assert len(groups)==7
path=root/'axial.zip'
write_native(path,mesh,groups,{**details,'analysis_regions':saved['resolved']})
native=read_native(path)
assert native.manifest['analysis_regions']==saved['resolved']
# Narrowing a selector until its full CAD cylinder no longer fits must fail.
bad={'bad':{'kind':'cylinder','origin':[0,0,0],'direction':[0,0,1],'radius':2,'axial_interval':[.1,1.9]}}
try:
    execute('set_fem_mesh_regions',doc,'Solid',bad,App.Vector)
except MeshError:
    pass
else:
    raise AssertionError('An incomplete cylindrical region was accepted.')
(root/'receipt.json').write_text(json.dumps({'details':details,'regions':saved,'count':mesh.element_count},indent=2))
App.closeDocument(doc.Name)
os._exit(0)
