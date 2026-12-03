"""Private native GUI qualification for measured roles and semantic callouts.

Run inside a separate FreeCAD process with MCPFREECAD_TECHDRAW_FIXTURE_DIR and
MCPFREECAD_TECHDRAW_FIXTURE_REPO set. Produces a saved/reopened FCStd, real PNG
and SVG, and a summary; no user documents or bridge listener are touched.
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

ROOT=Path(os.environ['MCPFREECAD_TECHDRAW_FIXTURE_DIR']).resolve()
sys.path.insert(0,os.environ['MCPFREECAD_TECHDRAW_FIXTURE_REPO'])
from mcpfreecad.freecad import techdraw


def run():
    try:
        import Part
        doc=App.newDocument('MeasuredCallouts')
        part=doc.addObject('Part::Feature','ExistingPart')
        def shape(shift=0.,depth=6.):
            value=Part.makeBox(60,40,12,App.Vector(-30,-20,0))
            for x in (-15.,15.+shift):
                value=value.cut(Part.makeCylinder(3,12,App.Vector(x,0,0)))
            return value.cut(Part.makeCylinder(4,depth,App.Vector(0,8,12-depth)))
        part.Shape=shape();doc.recompute()
        original=part.Shape.Volume
        def call(command,**params):
            return techdraw.execute(command,params,App,Gui,doc)
        call('create_techdraw_page',name='Sheet',preset='iso-a3-landscape',editable_texts={'title':'Measured hole callouts'})
        call('create_techdraw_view',page_name='Sheet',name='Top',source_names=['ExistingPart'],view_preset='top',x_mm=95,y_mm=160)
        call('create_techdraw_section_view',page_name='Sheet',base_view_name='Top',name='Section',section_normal=[1,0,0],section_origin=[0,8,6],symbol='A',x_mm=280,y_mm=170)
        call('create_techdraw_annotation',page_name='Sheet',name='SectionLabel',text='Temporary section caption',x_mm=280,y_mm=220)
        call('update_techdraw_annotation',page_name='Sheet',annotation_name='SectionLabel',text='SECTION A-A')
        assert list(doc.SectionLabel.Text)==['SECTION A-A']
        edges=call('get_techdraw_view_geometry',page_name='Sheet',view_name='Top',limit=256)['geometry']
        ref=lambda e:dict(name=e['name'],reference_token=e['reference_token'])
        width=next(e for e in edges if e.get('curve')=='Line' and math.isclose(e.get('length_mm',0),60.))
        base=dict(page_name='Sheet',view_name='Top',references=[ref(width)],dimension_type='DistanceX')
        call('create_techdraw_dimension',**base,name='Width',x_mm=0,y_mm=-35,precision=0)
        aux=call('create_techdraw_dimension',**base,name='AuxWidth',dimension_role='auxiliary',x_mm=0,y_mm=75,precision=0)
        assert aux['dimension']['value']==60 and aux['dimension']['format_spec']=='(%.0f)'
        call('update_techdraw_dimension',page_name='Sheet',dimension_name='AuxWidth',precision=1)
        assert doc.AuxWidth.FormatSpec=='(%.1f)' and not doc.AuxWidth.Arbitrary
        call('update_techdraw_dimension',page_name='Sheet',dimension_name='AuxWidth',precision=0)
        vertical=next(e for e in edges if e.get('curve')=='Line' and math.isclose(e.get('length_mm',0),40.))
        exact=call('create_techdraw_dimension',page_name='Sheet',view_name='Top',references=[ref(vertical)],dimension_type='DistanceY',name='ExactHeight',dimension_role='theoretically_exact',x_mm=55,y_mm=0,precision=0)
        assert exact['dimension']['theoretical_exact'] and doc.ExactHeight.TheoreticalExact
        try:call('update_techdraw_dimension',page_name='Sheet',dimension_name='ExactHeight',upper_tolerance=.1)
        except ValueError:pass
        else:raise AssertionError('TED with +/- tolerances accepted')
        holes=[e for e in edges if e.get('curve')=='Circle' and math.isclose(e.get('radius_mm',0),3.)]
        assert len(holes)==2
        repeated=call('create_techdraw_hole_callout',page_name='Sheet',view_name='Top',references=[ref(e) for e in holes],name='MountingHoles',termination='through',specification_source='Fixture design: two through mounting holes',x_mm=-45,y_mm=-15,precision=0)
        assert repeated['callout']['quantity']==2 and repeated['dimension']['value']==6.
        assert doc.MountingHoles.FormatSpec=='2× ⌀%.0f THRU'
        section=call('get_techdraw_view_geometry',page_name='Sheet',view_name='Section',limit=256)['geometry']
        depth=next(e for e in section if e.get('curve')=='Line' and math.isclose(e.get('length_mm',0),6.,abs_tol=1e-8))
        measured=call('create_techdraw_dimension',page_name='Sheet',view_name='Section',references=[ref(depth)],dimension_type='Distance',name='BlindDepth',x_mm=25,y_mm=0,precision=0)
        assert math.isclose(measured['dimension']['value'],6.,abs_tol=1e-8)
        blind=next(e for e in edges if e.get('curve')=='Circle' and math.isclose(e.get('radius_mm',0),4.))
        transverse=next(e for e in section if e.get('curve')=='Line' and math.isclose(e.get('length_mm',0),8.,abs_tol=1e-8))
        call('create_techdraw_dimension',page_name='Sheet',view_name='Section',references=[ref(transverse)],dimension_type='Distance',name='TransverseWidth',x_mm=0,y_mm=25,precision=0)
        try:
            call('create_techdraw_hole_callout',page_name='Sheet',view_name='Top',references=[ref(blind)],name='WrongAxisDepth',termination='blind',depth_dimension_name='TransverseWidth',specification_source='Deliberately invalid transverse depth requirement',x_mm=50,y_mm=50,precision=0)
        except ValueError as error:
            assert 'must follow the hole/thread axis' in str(error),str(error)
        else:raise AssertionError('Transverse same-part dimension accepted as blind depth')
        assert doc.getObject('WrongAxisDepth') is None
        blind_result=call('create_techdraw_hole_callout',page_name='Sheet',view_name='Top',references=[ref(blind)],name='BlindHole',termination='blind',depth_dimension_name='BlindDepth',specification_source='Fixture design: flat-bottom blind hole from top face',x_mm=50,y_mm=50,precision=0)
        assert blind_result['callout']['depth_axis_verified']
        assert doc.BlindHole.FormatSpec=='⌀%.0f ↧6'
        call('set_techdraw_view_frames',page_name='Sheet',enabled=False)
        file=ROOT/'measured-callouts.FCStd'
        doc.saveAs(str(file));App.closeDocument(doc.Name)
        doc=App.openDocument(str(file))
        for name in ('MountingHoles','BlindHole'):
            result=call('get_techdraw_hole_callout',page_name='Sheet',dimension_name=name)
            assert result['valid'],result
            assert result['callout']['depth_axis_verified']==(name=='BlindHole')
        assert call('get_techdraw_dimension',page_name='Sheet',dimension_name='AuxWidth')['dimension']['dimension_role']=='auxiliary'
        assert call('get_techdraw_dimension',page_name='Sheet',dimension_name='ExactHeight')['dimension']['theoretical_exact']
        image=call('render_techdraw_page',page_name='Sheet',width=1800,height=1273)
        (ROOT/'sheet.png').write_bytes(base64.b64decode(image['data_base64']))
        detail=call('render_techdraw_page',page_name='Sheet',width=1400,height=1000,region_mm=[25.,115.,145.,145.])
        assert detail['region_mm']==[25.,115.,145.,145.]
        from PySide import QtGui
        pixels=QtGui.QImage.fromData(base64.b64decode(detail['data_base64']))
        assert all(pixels.pixelColor(x,y).name()=='#ffffff'
            for x in range(0,200,4) for y in range(0,1000,4)), 'Crop leaked outside its letterbox'
        (ROOT/'detail.png').write_bytes(base64.b64decode(detail['data_base64']))
        svg=call('export_techdraw_drawing',page_name='Sheet',format='svg')
        (ROOT/'sheet.svg').write_bytes(base64.b64decode(svg['data_base64']))
        report=call('check_techdraw_conformance',page_name='Sheet',check_rendered_text=True)
        (ROOT/'review.json').write_text(json.dumps(report,indent=2))
        assert len(report['hole_callouts'])==2
        assert not any(f['check']=='hole_callout_stale_or_invalid' for f in report['findings'])
        original_format=doc.MountingHoles.FormatSpec
        doc.MountingHoles.FormatSpec='3× ⌀%.0f THRU'
        assert not call('get_techdraw_hole_callout',page_name='Sheet',dimension_name='MountingHoles')['valid']
        doc.MountingHoles.FormatSpec=original_format
        doc.ExistingPart.Shape=shape(shift=2.);doc.recompute()
        result=call('get_techdraw_hole_callout',page_name='Sheet',dimension_name='MountingHoles')
        assert not result['valid'],result
        doc.ExistingPart.Shape=shape(depth=5.);doc.recompute()
        result=call('get_techdraw_hole_callout',page_name='Sheet',dimension_name='BlindHole')
        assert not result['valid'],result
        doc.ExistingPart.Shape=shape();doc.recompute()
        assert math.isclose(doc.ExistingPart.Shape.Volume,original,rel_tol=1e-10)
        summary=dict(qualified=True,source_preserved=True,auxiliary_measured_and_persisted=True,
            native_theoretical_exact_frame_persisted=True,individual_ted_tolerances_refused=True,
            selected_hole_quantity_and_measured_diameter=True,measured_depth_binding=True,
            transverse_same_part_depth_binding_refused=True,
            save_reopen_rechecked=True,modified_text_rejected=True,moved_secondary_hole_rejected=True,
            modified_depth_rejected=True,png_and_svg_exported=True,detail_region_rendered=True)
        if os.environ.get('MCPFREECAD_TECHDRAW_SERIALIZED')=='1':
            import secrets, threading, time
            from http.server import ThreadingHTTPServer
            from mcpfreecad.freecad import bridge_server
            bridge_server._require_freecad_modules()
            bridge_server._bridge_state['dispatcher']=bridge_server._BridgeDispatcher()
            http=bridge_server._BridgeHTTPServer(('127.0.0.1',0),bridge_server._BridgeHandler)
            http.bridge_token=secrets.token_urlsafe(24)
            worker=threading.Thread(target=http.serve_forever,daemon=True)
            bridge_server._bridge_state.update(server=http,thread=worker,host='127.0.0.1',port=http.server_address[1],token=http.bridge_token)
            worker.start()
            (ROOT/'bridge-ready.json').write_text(json.dumps(dict(port=http.server_address[1],
                token=http.bridge_token,document=doc.Name)))
            deadline=time.monotonic()+180.
            def finish():
                done=ROOT/'client-done.json'
                if not done.exists() and time.monotonic()<deadline:
                    QtCore.QTimer.singleShot(100,finish);return
                status=1
                try:
                    assert done.exists() and json.loads(done.read_text())['qualified']
                    summary['serialized_mcp_http_gui_dispatch']=True
                    (ROOT/'summary.json').write_text(json.dumps(summary,indent=2));status=0
                except BaseException:
                    (ROOT/'error.txt').write_text(traceback.format_exc())
                finally:
                    http.shutdown();http.server_close();worker.join(2)
                    App.closeDocument(doc.Name);os._exit(status)
            QtCore.QTimer.singleShot(100,finish)
        else:
            (ROOT/'summary.json').write_text(json.dumps(summary,indent=2))
            App.closeDocument(doc.Name)
            os._exit(0)
    except BaseException:
        (ROOT/'error.txt').write_text(traceback.format_exc())
        os._exit(1)

QtCore.QTimer.singleShot(0,run)
