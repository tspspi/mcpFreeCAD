"""Native material-card and per-solid persistence qualification.

Run with FreeCAD's Python modules available and
MCPFREECAD_MATERIAL_FIXTURE_DIR/MCPFREECAD_MATERIAL_FIXTURE_REPO set.
This fixture owns its document; it does not connect to a user's GUI session.
"""
import json
import math
import os
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import Part

ROOT=Path(os.environ['MCPFREECAD_MATERIAL_FIXTURE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_MATERIAL_FIXTURE_REPO']).resolve()))
from mcpfreecad.freecad import cad_materials as mats


def run():
    doc=None
    try:
        doc=App.newDocument('PerSolidMaterials')
        part=doc.addObject('Part::Feature','Compound')
        def geometry(length=10.):
            return Part.makeCompound([Part.makeBox(length,20,3),Part.makeBox(5,5,5,App.Vector(30,0,0))])
        part.Shape=geometry();doc.recompute()
        original=part.Shape.Volume
        def call(command,**params):
            return mats.execute(command,params,App,None,doc)
        steel=call('create_cad_material',name='Steel example',properties={'Density':'7800 kg/m^3','YoungsModulus':'200 GPa','PoissonRatio':'0.3'},specification_source='Explicit fixture data')['material']['name']
        copper=call('create_cad_material',name='Copper example',properties={'Density':'8960 kg/m^3'},specification_source='Explicit fixture data')['material']['name']
        first=call('assign_cad_material',material_name=steel,source_name=part.Name)
        assert len(first['assignment']['solids'])==2
        try:call('assign_cad_material',material_name=copper,source_name=part.Name,solid_names=['Solid2'])
        except ValueError:pass
        else:raise AssertionError('Conflicting assignment accepted without explicit replacement')
        call('assign_cad_material',material_name=copper,source_name=part.Name,solid_names=['Solid2'],replace_existing=True)
        result=call('get_cad_material_assignments',source_name=part.Name)
        assert result['valid'] and result['unassigned_solids']==[] and len(result['assignments'])==2
        by_solid={solid['name']:row['material']['name'] for row in result['assignments'] for solid in row['solids']}
        assert by_solid=={'Solid1':steel,'Solid2':copper}
        part.Placement.Base=App.Vector(20,30,40);doc.recompute()
        assert call('get_cad_material_assignments',source_name=part.Name)['valid']
        part.Shape.tessellate(.1)
        assert call('get_cad_material_assignments',source_name=part.Name)['valid']
        path=ROOT/'per-solid-materials.FCStd';doc.saveAs(str(path));App.closeDocument(doc.Name)
        doc=App.openDocument(str(path));part=doc.getObject('Compound')
        restored=call('get_cad_material_assignments',source_name=part.Name)
        assert restored['valid'] and restored['unassigned_solids']==[]
        assert math.isclose(part.Shape.Volume,original,rel_tol=1.e-10)
        cards=call('list_cad_materials')['materials'];assert len(cards)==2
        density=next(row for row in cards if row['name']==steel)['numeric_properties']['Density']['value']
        assert math.isclose(density,7.8e-6,rel_tol=1.e-12)
        call('update_cad_material',material_name=steel,properties={'YoungsModulus':'210 GPa'},specification_source='Explicit revised fixture data')
        updated=call('get_cad_material_assignments',source_name=part.Name)
        assert updated['valid']
        assert next(row for row in updated['assignments'] if row['material']['name']==steel)['material_changed_since_assignment']
        part.Shape=geometry(length=11.);doc.recompute()
        stale=call('get_cad_material_assignments',source_name=part.Name)
        assert not stale['valid'] and any(not row['valid'] for row in stale['assignments'])
        assert any(row['valid'] and row['solids'][0]['name']=='Solid2' for row in stale['assignments'])
        summary=dict(qualified=True,
            distinct_materials_on_compound_solids=True,overlap_refused=True,partial_replacement_preserves_other_solid=True,
            rigid_placement_preserved=True,tessellation_cache_ignored=True,save_reopen_verified=True,
            supplied_units_read_back=True,material_change_digest_reported=True,changed_geometry_rejected=True,
            physical_simulation_performed=False)
        part.Shape=geometry();doc.recompute()
        assert call('get_cad_material_assignments',source_name=part.Name)['valid']
        # Fresh curved/cut geometry can be quantized during FCStd writing.
        # Native snapshots undergo the same serialization as their sources.
        curved={
            'CurvedLens':Part.makeSphere(20.,App.Vector(0,0,18.5)).common(
                Part.makeSphere(20.,App.Vector(0,0,-18.5))).common(
                Part.makeCylinder(6.,3.,App.Vector(0,0,-1.5))),
            'HoledPlate':Part.makeBox(80.,50.,12.,App.Vector(-40.,-25.,0.)).cut(
                Part.makeCylinder(3.4,12.,App.Vector(-20.,0.,0.))).cut(
                Part.makeCylinder(3.4,12.,App.Vector(20.,0.,0.))),
            'OffsetCylinder':Part.makeCylinder(3.4,12.,App.Vector(-20.,0.,0.)),
        }
        for name,shape in curved.items():
            obj=doc.addObject('Part::Feature',name);obj.Shape=shape;doc.recompute()
            call('assign_cad_material',material_name=steel,source_name=name)
            obj.Shape.tessellate(.1)
        curved_path=ROOT/'curved-materials.FCStd';doc.saveAs(str(curved_path));App.closeDocument(doc.Name)
        doc=App.openDocument(str(curved_path));part=doc.getObject('Compound')
        for name in curved:
            current=call('get_cad_material_assignments',source_name=name)
            assert current['valid'],current
            assert current['assignments'][0]['binding_mode']=='native_paired_solid_snapshots'
        lens_record=call('get_cad_material_assignments',source_name='CurvedLens')['assignments'][0]
        lens_assignment=doc.getObject(lens_record['name'])
        retained=list(lens_assignment.MCPSolidSnapshots)
        lens_assignment.MCPSolidSnapshots=[Part.makeBox(1.,1.,1.)];doc.recompute()
        assert not call('get_cad_material_assignments',source_name='CurvedLens')['valid']
        lens_assignment.MCPSolidSnapshots=retained;doc.recompute()
        assert call('get_cad_material_assignments',source_name='CurvedLens')['valid']
        summary.update(curved_boolean_save_reopen_verified=True,native_snapshot_tamper_rejected=True)
        if os.environ.get('MCPFREECAD_MATERIAL_TRANSPORT')=='1':
            import secrets,threading,time
            from PySide import QtCore
            from mcpfreecad.freecad import bridge_server
            bridge_server._require_freecad_modules()
            server=bridge_server._BridgeHTTPServer(('127.0.0.1',0),bridge_server._BridgeHandler)
            server.bridge_token=secrets.token_urlsafe(24)
            worker=threading.Thread(target=server.serve_forever,daemon=True)
            bridge_server._bridge_state.update(server=server,thread=worker,
                dispatcher=bridge_server._BridgeDispatcher(),host='127.0.0.1',
                port=server.server_address[1],token=server.bridge_token)
            worker.start()
            (ROOT/'bridge-ready.json').write_text(json.dumps(dict(port=server.server_address[1],
                token=server.bridge_token,document=doc.Name,source=part.Name)))
            deadline=time.monotonic()+120.
            def finish():
                receipt=ROOT/'client-done.json'
                if not receipt.exists() and time.monotonic()<deadline:
                    QtCore.QTimer.singleShot(100,finish);return
                status=1
                try:
                    assert receipt.exists() and json.loads(receipt.read_text()).get('qualified')
                    summary['serialized_mcp_http_gui_dispatch']=True
                    (ROOT/'summary.json').write_text(json.dumps(summary,indent=2));status=0
                except BaseException:
                    (ROOT/'error.txt').write_text(traceback.format_exc())
                finally:
                    bridge_server.stop_bridge_server();App.closeDocument(doc.Name);os._exit(status)
            QtCore.QTimer.singleShot(100,finish)
        else:
            (ROOT/'summary.json').write_text(json.dumps(summary,indent=2))
            App.closeDocument(doc.Name)
    except BaseException:
        (ROOT/'error.txt').write_text(traceback.format_exc())
        if doc is not None:
            try:App.closeDocument(doc.Name)
            except Exception:pass
        raise


if App.GuiUp and os.environ.get('MCPFREECAD_MATERIAL_TRANSPORT')=='1':
    from PySide import QtCore
    QtCore.QTimer.singleShot(0,run)
else:
    run()
