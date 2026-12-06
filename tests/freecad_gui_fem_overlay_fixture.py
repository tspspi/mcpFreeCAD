"""Isolated FreeCAD GUI bridge for the native FEM overlay qualification."""

import json
import os
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui
import Part
from PySide import QtCore

root = Path(os.environ['MCPFREECAD_FEM_GUI_TEST_DIRECTORY'])
sys.path.insert(0, os.environ['MCPFREECAD_FEM_GUI_TEST_REPO'])
from mcpfreecad.freecad import bridge_server


def main():
    document = App.newDocument('FEMOverlayFixture')
    beam = document.addObject('Part::Feature', 'ReferenceBeam')
    beam.Shape = Part.makeBox(3, 2, 2)
    study_beam = document.addObject('Part::Box', 'Beam')
    study_beam.Length, study_beam.Width, study_beam.Height = 3, 2, 2
    document.recompute()
    study_beam.ViewObject.Visibility = False
    Gui.activeDocument().activeView().viewAxonometric()
    preferences = App.ParamGet('User parameter:BaseApp/Preferences/Mod/Fem/Ccx')
    preferences.SetBool('UseStandardCcxLocation', False)
    preferences.SetString('ccxBinaryPath', os.environ['MCPFREECAD_FEM_TEST_CCX'])
    token = os.environ['MCPFREECAD_FEM_GUI_TEST_TOKEN']
    receipt = bridge_server.start_bridge_server(port=0, token=token,
                                               dispatcher_override=bridge_server._BridgeDispatcher())
    (root/'ready.tmp').write_text(json.dumps(receipt), encoding='utf-8')
    (root/'ready.tmp').replace(root/'ready.json')

    def poll():
        try:
            if (root/'stop').exists():
                assert beam.ViewObject.Visibility
                assert not study_beam.ViewObject.Visibility
                assert study_beam.Width.Value == 2 and study_beam.Height.Value == 2
                assert len(App.listDocuments()) == 1
                assert not any('FEMOverlayMetadata' in obj.PropertiesList or 'FEMVectorParent' in obj.PropertiesList or 'FEMSurfaceParent' in obj.PropertiesList
                               for obj in document.Objects)
                (root/'native-done.json').write_text(json.dumps({'source_restored': True}))
                bridge_server.stop_bridge_server()
                App.closeDocument(document.Name)
                os._exit(0)
            request = root/'check.json'
            answer = root/'check-result.json'
            if request.exists() and not answer.exists():
                query = json.loads(request.read_text())
                obj = document.getObject(query['overlay_id'])
                native = obj.FemMesh
                metadata = json.loads(obj.FEMOverlayMetadata)
                glyph = document.getObject(metadata['vector_object']) if metadata.get('vector_object') else None
                surface=document.getObject(metadata['surface_object']) if metadata.get('surface_object') else None
                result = {'backface_culling':bool(obj.ViewObject.BackfaceCulling),
                          'surface_faces':surface.FemMesh.FaceCount if surface else 0,
                          'surface_color_mode':surface.ViewObject.ColorMode if surface else None,
                          'glyph_edges': len(glyph.Shape.Edges) if glyph else 0,
                          'nodes': native.NodeCount, 'elements': native.VolumeCount, 'faces': native.FaceCount,
                          'maximum_z': max(vec.z for vec in native.Nodes.values()),
                          'color_mode': obj.ViewObject.ColorMode,
                          'source_visible': beam.ViewObject.Visibility}
                (root/'check-result.tmp').write_text(json.dumps(result), encoding='utf-8')
                (root/'check-result.tmp').replace(answer)
            QtCore.QTimer.singleShot(50, poll)
        except BaseException:
            (root/'gui-error.txt').write_text(traceback.format_exc())
            os._exit(1)

    QtCore.QTimer.singleShot(50, poll)


try:
    main()
except BaseException:
    (root/'gui-error.txt').write_text(traceback.format_exc())
    os._exit(1)
