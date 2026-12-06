"""Start a headless loopback bridge with a rotated plate and a blind pocket."""

import json
import os
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import Part
from PySide import QtCore

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcpfreecad.freecad import bridge_server


class EventLoopApp:
    """Use the real CAD module with the same bridge dispatch used by the GUI."""

    GuiUp = True

    def __getattr__(self, name):
        return getattr(App, name)


def main():
    directory = Path(os.environ["MCPFREECAD_FEM_TEST_DIRECTORY"])
    document = App.newDocument("VolumeMeshFixture")
    parent = document.addObject("App::Part", "Assembly")
    parent.Placement = App.Placement(App.Vector(10, -5, 20), App.Rotation(App.Vector(1, 0, 0), 90))
    plate = document.addObject("Part::Feature", "Plate")
    parent.addObject(plate)
    box = Part.makeBox(12, 8, 3)
    plate.Shape = box.cut(Part.makeCylinder(2, 3, App.Vector(6, 4, 0)))
    pocket = document.addObject("Part::Feature", "Pocket")
    pocket.Shape = box.cut(Part.makeCylinder(2, 2, App.Vector(6, 4, 1)))
    layered = document.addObject("Part::Feature", "LayeredPlate")
    second = Part.makeBox(12, 8, 2, App.Vector(0, 0, 3)).cut(
        Part.makeCylinder(2, 2, App.Vector(6, 4, 3)))
    layered.Shape = Part.makeCompound([plate.Shape, second])
    curved = document.addObject("Part::Feature", "CurvedCavity")
    transform = App.Matrix()
    transform.scale(1.0, 1.35, 0.72)
    enclosure = Part.makeBox(20, 18, 14, App.Vector(-10, -9, -7))
    curved.Shape = enclosure.cut(Part.makeSphere(4).transformGeometry(transform))
    rounded = document.addObject("Part::Feature", "CurvedEnclosure")
    rounded.Shape = Part.makeSphere(4).cut(Part.makeSphere(2).transformGeometry(transform))
    beam = document.addObject("Part::Feature", "ReferenceBeam")
    beam.Shape = Part.makeBox(3, 2, 2)
    study_beam = document.addObject('Part::Box', 'Beam')
    study_beam.Length, study_beam.Width, study_beam.Height = 3, 2, 2
    document.recompute()
    if ccx := os.environ.get("MCPFREECAD_FEM_TEST_CCX"):
        preferences = App.ParamGet("User parameter:BaseApp/Preferences/Mod/Fem/Ccx")
        preferences.SetBool("UseStandardCcxLocation", False)
        preferences.SetString("ccxBinaryPath", ccx)
    qt = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    _, gui, part, sketcher = bridge_server._require_freecad_modules()
    bridge_server._require_freecad_modules = lambda: (EventLoopApp(), gui, part, sketcher)
    receipt = bridge_server.start_bridge_server(
        port=0, token='fem-fixture', dispatcher_override=bridge_server._BridgeDispatcher())
    (directory / "ready.tmp").write_text(json.dumps(receipt), encoding="utf-8")
    (directory / "ready.tmp").rename(directory / "ready.json")
    ticks = 0

    def pulse():
        nonlocal ticks
        ticks += 1
        if (directory / "stop").exists() or ticks > 3600:
            qt.quit()
            return
        (directory / "pulse.tmp").write_text(str(ticks), encoding="ascii")
        (directory / "pulse.tmp").replace(directory / "pulse")

    timer = QtCore.QTimer()
    timer.timeout.connect(pulse)
    timer.start(50)
    try:
        qt.exec()
    finally:
        bridge_server.stop_bridge_server()
        App.closeDocument(document.Name)


try:
    main()
except BaseException:
    traceback.print_exc()
    sys.stderr.flush()
    os._exit(1)
sys.stdout.flush()
os._exit(0)
