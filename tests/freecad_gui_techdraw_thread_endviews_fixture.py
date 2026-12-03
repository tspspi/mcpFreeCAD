"""Private native thread specification proof, with saved/reopened drawing export.

Run in an isolated FreeCAD GUI with MCPFREECAD_THREAD_ENDVIEW_FIXTURE_DIR and
MCPFREECAD_THREAD_ENDVIEW_FIXTURE_REPO set to its output and source directories.
"""
import base64
import json
import math
import os
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_THREAD_ENDVIEW_FIXTURE_DIR']).resolve()
for filename in ('thread-endview-error.txt','thread-endview-summary.json'):
    path=ROOT/filename
    if path.exists():path.unlink()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_THREAD_ENDVIEW_FIXTURE_REPO']).resolve()))
from mcpfreecad.freecad import techdraw as sheets,techdraw_dimensions as dims,techdraw_thread_callouts as threads,techdraw_thread_endviews as ends


def run():
    try:
        import Part
        doc=App.newDocument('ThreadSpecifications')
        source=doc.addObject('Part::Feature','Plate')
        blank=Part.makeBox(50.,30.,12.,App.Vector(-25.,-15.,0.))
        def plate(radius):
            shape=blank
            for x in (-15.,15.):
                shape=shape.cut(Part.makeCylinder(radius,10.,App.Vector(x,0.,2.)))
            return shape
        source.Shape=plate(3.4);original=source.Shape.copy();volume=source.Shape.Volume
        shaft=doc.addObject('Part::Feature','Shaft')
        shaft.Shape=Part.makeCylinder(6.,20.,App.Vector(70.,0.,0.))
        doc.recompute()
        def call(command,**params):
            module=ends if command in ends.COMMANDS else threads if command in threads.COMMANDS else sheets
            result=module.execute(command,params,App,Gui,doc)
            with (ROOT/'thread-native-calls.jsonl').open('a') as out:
                out.write(json.dumps(dict(command=command,result={key:value for key,value in result.items() if key!='data_base64'}))+'\n')
            return result
        call('create_techdraw_page',name='Sheet',preset='iso-a3-landscape',
            editable_texts={'title':'Explicit thread specifications'})
        call('create_techdraw_view',page_name='Sheet',name='PlateTop',source_names=[source.Name],
            view_preset='top',x_mm=85.,y_mm=185.,line_width_mm=.5)
        call('create_techdraw_section_view',page_name='Sheet',base_view_name='PlateTop',name='PlateSection',
            section_normal=[0.,1.,0.],section_origin=[0.,0.,6.],symbol='A',x_mm=175.,y_mm=245.)
        def geometry(view):
            return call('get_techdraw_view_geometry',page_name='Sheet',view_name=view,limit=256)['geometry']
        def ref(row):return {key:row[key] for key in ('name','reference_token')}
        circles=[row for row in geometry('PlateTop') if row.get('curve')=='Circle' and math.isclose(row['radius_mm'],3.4)]
        distinct={tuple(row['center_mm']):row for row in circles}
        assert len(distinct)==2
        section=geometry('PlateSection')
        (ROOT/'section-frame.json').write_text(json.dumps(dict(direction=list(doc.PlateSection.Direction),x_direction=list(doc.PlateSection.XDirection),methods=[name for name in dir(doc.PlateSection) if any(word in name.lower() for word in ('project','axis','direction','vector','coordinate','cs'))]),indent=2))
        edge=next(row for row in section if row.get('curve')=='Line' and
            math.isclose(row['length_mm'],10.,abs_tol=1.e-6) and
            abs(row['vertices_mm'][1][0]-row['vertices_mm'][0][0])>9.9)
        call('create_techdraw_dimension',page_name='Sheet',view_name='PlateSection',name='DrillDepth',
            references=[ref(edge)],dimension_type='DistanceX',x_mm=0.,y_mm=35.)
        internal=call('create_techdraw_thread_callout',page_name='Sheet',view_name='PlateTop',
            references=[ref(row) for row in distinct.values()],name='TappedHoles',designation='M8',pitch_mm=1.25,
            tolerance_class='6H',thread_kind='internal',handedness='right',circle_role='tap_drill',
            extent='blind',thread_depth_mm=8.,depth_dimension_name='DrillDepth',entry_face='Top face',
            specification_source='Fixture interface specification: two M8x1.25-6H threads, full thread depth8 from top',
            x_mm=170.,y_mm=150.)
        assert internal['valid'] and internal['callout']['nominal_diameter_mm']==8.
        assert internal['callout']['diameter_mm']==6.8 and internal['callout']['available_depth_mm']==10.
        assert doc.TappedHoles.TypeId=='TechDraw::DrawViewAnnotation'
        assert not hasattr(doc.TappedHoles,'Arbitrary')
        call('create_techdraw_view',page_name='Sheet',name='ShaftTop',source_names=[shaft.Name],
            view_preset='top',x_mm=250.,y_mm=185.,line_width_mm=.5)
        call('create_techdraw_view',page_name='Sheet',name='ShaftSide',source_names=[shaft.Name],
            view_preset='front',x_mm=250.,y_mm=235.)
        edge=next(row for row in geometry('ShaftSide') if row.get('curve')=='Line' and
            math.isclose(row['length_mm'],20.,abs_tol=1.e-6) and
            abs(row['vertices_mm'][1][1]-row['vertices_mm'][0][1])>19.9)
        call('create_techdraw_dimension',page_name='Sheet',view_name='ShaftSide',name='AvailableShaftLength',
            references=[ref(edge)],dimension_type='DistanceY',x_mm=20.,y_mm=0.)
        circle=next(row for row in geometry('ShaftTop') if row.get('curve')=='Circle' and math.isclose(row['radius_mm'],6.))
        external=call('create_techdraw_thread_callout',page_name='Sheet',view_name='ShaftTop',
            references=[ref(circle)],name='ShaftThread',designation='M12',pitch_mm=1.,tolerance_class='6g',
            thread_kind='external',handedness='left',circle_role='nominal_envelope',extent='specified_length',
            thread_depth_mm=15.,depth_dimension_name='AvailableShaftLength',entry_face='Upper end',
            specification_source='Fixture shaft requirement: M12x1-6g-LH, length15 from upper end',x_mm=305.,y_mm=185.)
        assert external['valid'] and external['callout']['handedness']=='left'
        doc.PlateTop.ScaleType='Custom';doc.PlateTop.Scale=2.
        doc.recompute()
        for annotation,crest,root in (('TappedHoles',6.8,8.),('ShaftThread',12.,10.)):
            end=call('create_techdraw_thread_endview',page_name='Sheet',annotation_name=annotation,
                crest_diameter_mm=crest,root_diameter_mm=root,thin_width_mm=.25,
                specification_source='Fixture approved conventional crest/root diameters')
            assert end['valid']
        data=doc.PlateTop.CosmeticEdges
        assert data
        info=call('get_techdraw_page',page_name='Sheet')
        assert any(view['name']=='PlateTop' and view['line_width_mm']==.5 for view in info['views'])
        call('update_techdraw_view',page_name='Sheet',view_name='PlateTop',line_width_mm=.7)
        assert not call('get_techdraw_thread_endview',page_name='Sheet',annotation_name='TappedHoles')['valid']
        call('update_techdraw_view',page_name='Sheet',view_name='PlateTop',line_width_mm=.5)
        # Changing the effective paper scale must retire the representation.
        doc.PlateTop.Scale=1.;doc.recompute()
        assert not call('get_techdraw_thread_endview',page_name='Sheet',annotation_name='TappedHoles')['valid']
        doc.PlateTop.Scale=2.;doc.recompute()
        saved_text=list(doc.TappedHoles.Text)
        doc.TappedHoles.Text=['M10x1.5-6H']
        assert not call('get_techdraw_thread_callout',page_name='Sheet',annotation_name='TappedHoles')['valid']
        doc.TappedHoles.Text=saved_text
        source.Shape=plate(3.6);doc.recompute()
        assert not call('get_techdraw_thread_callout',page_name='Sheet',annotation_name='TappedHoles')['valid']
        source.Shape=original;doc.recompute()
        assert call('get_techdraw_thread_callout',page_name='Sheet',annotation_name='TappedHoles')['valid']
        assert math.isclose(source.Shape.Volume,volume,abs_tol=1.e-8)
        call('set_techdraw_view_frames',page_name='Sheet',enabled=False)
        path=ROOT/'thread-endviews.FCStd';doc.saveAs(str(path));name=doc.Name
        App.closeDocument(name);doc=App.openDocument(str(path))
        for annotation in ('TappedHoles','ShaftThread'):
            assert call('get_techdraw_thread_callout',page_name='Sheet',annotation_name=annotation)['valid']
            assert call('get_techdraw_thread_endview',page_name='Sheet',annotation_name=annotation)['valid']
        for fmt in ('svg','pdf'):
            data=call('export_techdraw_drawing',page_name='Sheet',format=fmt)
            exported=base64.b64decode(data['data_base64'])
            (ROOT/('thread-endviews.'+fmt)).write_bytes(exported)
            if fmt=='svg':
                import xml.etree.ElementTree as ET
                tree=ET.fromstring(exported)
                root_groups=[node for node in tree.iter() if node.tag.endswith('g') and
                    node.attrib.get('stroke')=='#000000' and node.attrib.get('stroke-width')=='2.5' and
                    any(child.tag.endswith('path') for child in node)]
                assert len(root_groups)==3, 'Expected exactly three exported cosmetic root arcs'
                assert all('stroke-dasharray' not in group.attrib for group in root_groups)

        image=call('render_techdraw_page',page_name='Sheet',width=1800,height=1273)
        (ROOT/'thread-endviews.png').write_bytes(base64.b64decode(image['data_base64']))
        (ROOT/'thread-endview-summary.json').write_text(json.dumps(dict(qualified=True,
            nominal_thread_separate_from_drill=True,quantity_verified=True,
            internal_blind_depth_bound=True,external_left_hand_length=True,
            text_tamper_refused=True,geometry_change_refused=True,saved_reopen=True,
            model_preserved=True,svg_pdf_png=True,visible_endview_root_arcs=True,continuous_svg_linework=True,
            endview_scale_change_refused=True,typed_visible_line_width=True,
            endview_line_width_change_refused=True),indent=2))
        if os.environ.get('MCPFREECAD_THREAD_ENDVIEW_TRANSPORT')=='1':
            import secrets,threading,time
            from mcpfreecad.freecad import bridge_server
            checked=ends.check(doc,doc.Sheet,doc.TappedHoles,lambda finding:None)
            for edge in checked['root_arcs']:
                doc.PlateTop.removeCosmeticEdge(doc.PlateTop.getCosmeticEdgeBySelection(edge).Tag)
            doc.TappedHoles.removeProperty('MCPThreadEndviewJson');doc.recompute()
            bridge_server._require_freecad_modules()
            server=bridge_server._BridgeHTTPServer(('127.0.0.1',0),bridge_server._BridgeHandler)
            server.bridge_token=secrets.token_urlsafe(24)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            bridge_server._bridge_state.update(server=server,thread=worker,
                dispatcher=bridge_server._BridgeDispatcher(),host='127.0.0.1',
                port=server.server_address[1],token=server.bridge_token)
            worker.start()
            (ROOT/'bridge-ready.json').write_text(json.dumps(dict(port=server.server_address[1],
                token=server.bridge_token,document=doc.Name)))
            deadline=time.monotonic()+120.
            def finish():
                receipt=ROOT/'client-done.json'
                if not receipt.exists() and time.monotonic()<deadline:
                    QtCore.QTimer.singleShot(100,finish);return
                status=1
                try:
                    assert receipt.exists() and json.loads(receipt.read_text()).get('qualified')
                    summary=json.loads((ROOT/'thread-endview-summary.json').read_text())
                    summary['serialized_mcp_http_gui_dispatch']=True
                    (ROOT/'thread-endview-summary.json').write_text(json.dumps(summary,indent=2));status=0
                except BaseException:
                    (ROOT/'thread-endview-error.txt').write_text(traceback.format_exc())
                finally:
                    bridge_server.stop_bridge_server()
                    for name in list(App.listDocuments()):App.closeDocument(name)
                    os._exit(status)
            QtCore.QTimer.singleShot(100,finish)
        else:
            App.closeDocument(doc.Name);os._exit(0)
    except BaseException:
        (ROOT/'thread-endview-error.txt').write_text(traceback.format_exc());os._exit(1)


QtCore.QTimer.singleShot(0,run)
