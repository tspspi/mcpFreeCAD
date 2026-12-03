"""Isolated native qualification of a rotated and scaled source-linked leader.

Run inside a separate FreeCAD GUI with MCPFREECAD_LEADER_FIXTURE_DIR and
MCPFREECAD_LEADER_FIXTURE_REPO set. Only this fixture's document is changed.
"""
import base64
import json
import math
import os
from pathlib import Path
import re
import sys
import traceback
import xml.etree.ElementTree as ET

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_LEADER_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_LEADER_FIXTURE_REPO']).resolve()))
from mcpfreecad.freecad import techdraw,techdraw_svg_overlap as svg_geometry


def run():
    try:
        import Part
        doc=App.newDocument('RotatedLeaderFixture')
        part=doc.addObject('Part::Feature','Plate')
        part.Shape=Part.makeBox(20.,40.,8.,App.Vector(-10.,-20.,0.))
        doc.recompute();volume=part.Shape.Volume
        def call(command,**params):
            return techdraw.execute(command,params,App,Gui,doc)
        call('create_techdraw_page',name='Sheet',preset='iso-a3-landscape',
            editable_texts={'title':'Rotated source leader'})
        call('create_techdraw_view',page_name='Sheet',name='Rotated',source_names=['Plate'],
            view_preset='top',x_mm=110.,y_mm=180.,scale=1.5)
        # Settle the initial asynchronous projection before changing a native
        # property; FreeCAD can defer a recompute while its old HLR runs.
        call('get_techdraw_view_geometry',page_name='Sheet',view_name='Rotated',limit=128)
        doc.Rotated.Rotation=90.;doc.recompute()
        rows=call('get_techdraw_view_geometry',page_name='Sheet',view_name='Rotated',limit=128)['geometry']
        row=max((row for row in rows if row.get('curve')=='Line' and math.isclose(row['length_mm'],20.)),
            key=lambda row:sum(point[0] for point in row['vertices_mm']))
        anchor=[sum(point[i] for point in row['vertices_mm'])/2 for i in (0,1)]
        expected=[[110.+anchor[0]*1.5,180.+anchor[1]*1.5],[170.,180.],[205.,150.],[240.,150.]]
        from mcpfreecad.freecad import techdraw_dimensions as dims
        original_reference=dims.reference
        def capture_reference(view,name):
            value=original_reference(view,name)
            with (ROOT/'source-inspections.jsonl').open('a') as log:
                log.write(json.dumps(dict(view=view.Name,rotation=float(view.Rotation),reference=value))+'\n')
            return value
        dims.reference=capture_reference
        result=call('create_techdraw_leader',page_name='Sheet',view_name='Rotated',
            reference={key:row[key] for key in ('name','reference_token')},anchor_mm=anchor,
            name='ScaledRotatedLeader',waypoints_mm=expected[1:])
        leader_name=result['leader']['name']
        assert result['leader']['native_route_verified']
        call('set_techdraw_view_frames',page_name='Sheet',enabled=False)
        path=ROOT/'rotated-leader.FCStd';doc.saveAs(str(path));App.closeDocument(doc.Name)
        doc=App.openDocument(str(path))
        checked=call('get_techdraw_leader',page_name='Sheet',leader_name=leader_name)
        assert checked['valid'] and checked['leader']['native_route_verified'],checked
        assert doc.Rotated.Rotation==90. and doc.Rotated.Scale==1.5
        assert math.isclose(doc.Plate.Shape.Volume,volume,rel_tol=1.e-12)
        exported=call('export_techdraw_drawing',page_name='Sheet',format='svg')
        data=base64.b64decode(exported['data_base64']);(ROOT/'sheet.svg').write_bytes(data)
        # Independently inspect real exported painter coordinates; do not call
        # the production native_route reconstruction for this assertion.
        root=ET.fromstring(data);box=[float(value) for value in root.get('viewBox').split()]
        height=float(root.get('height').removesuffix('mm'));units=box[3]/height
        routes=[];tips=[];stack=[(root,svg_geometry.IDENTITY)]
        while stack:
            node,parent=stack.pop()
            matrix=svg_geometry._multiply(parent,svg_geometry._parse_matrix(node.get('transform')))
            if node.tag.rsplit('}',1)[-1]=='path':
                path_data=node.get('d','')
                if re.fullmatch(r'[ML0-9eE+.,\s-]+',path_data):
                    values=[float(value) for value in re.findall(r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?',path_data)]
                    if len(values)%2==0:
                        points=[]
                        for x,y in zip(values[::2],values[1::2]):
                            sx=matrix[0]*x+matrix[2]*y+matrix[4]
                            sy=matrix[1]*x+matrix[3]*y+matrix[5]
                            points.append([sx/units,height-sy/units])
                        if len(points)==len(expected) and all(math.dist(a,b)<.002 for a,b in zip(points[1:],expected[1:])):
                            routes.append(points)
                        if len(points)==4 and math.dist(points[0],expected[0])<.002 and math.dist(points[-1],expected[0])<.002:
                            tips.append(points[0])
            stack.extend((child,matrix) for child in node)
        assert len(routes)==len(tips)==1,(expected,routes,tips)
        assert math.dist(routes[0][0],expected[0])<.2
        image=call('render_techdraw_page',page_name='Sheet',width=1800,height=1273)
        (ROOT/'sheet.png').write_bytes(base64.b64decode(image['data_base64']))
        (ROOT/'summary.json').write_text(json.dumps(dict(qualified=True,
            rotation_deg=90.,scale=1.5,save_reopen=True,source_preserved=True,
            exported_route_independently_verified=True,exported_arrow_tip_verified=True,
            requested_route_mm=expected,exported_route_mm=routes[0]),indent=2))
        App.closeDocument(doc.Name);os._exit(0)
    except BaseException:
        (ROOT/'error.txt').write_text(traceback.format_exc());os._exit(1)

QtCore.QTimer.singleShot(0,run)
