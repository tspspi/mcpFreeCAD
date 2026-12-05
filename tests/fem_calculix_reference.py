"""Generate small exported tet4 and tet10 fixtures with optional CalculiX verification.

Run from the checkout with:
    PYTHONPATH=. python3 tests/fem_calculix_reference.py output-directory [--ccx /path/to/ccx]
"""

import argparse
import json
from pathlib import Path
import re
import subprocess

from mcpfreecad.volume_mesh.export import boundary_sides, write_calculix, write_native
from mcpfreecad.volume_mesh.sweep import Segment, sweep


SECTION = (0, 0, 0, 3, 0, 0, 3, 2, 0, 0, 2, 0)
TRIANGLES = (0, 1, 2, 0, 2, 3)
BOUNDARY = {(0, 1): "front", (1, 2): "right", (2, 3): "back", (0, 3): "left"}


def generate_fixture(directory, order):
    mesh = sweep(SECTION, TRIANGLES, BOUNDARY, (0, 0, 2),
                 caps=("bottom", "top"), material_region="reference",
                 order=order, layers=3)
    sides = boundary_sides(mesh)
    write_native(directory / "mesh.zip", mesh, sides, {"fixture": "rectangular block"})
    mappings = write_calculix(directory / "mesh.inp", mesh, sides)
    (directory / "mesh-groups.json").write_text(json.dumps(mappings, indent=2) + "\n")
    region = mappings["material_regions"]["reference"]
    bottom = mappings["boundary_groups"]["bottom"]["node_set"]
    top = mappings["boundary_groups"]["top"]["node_set"]
    load_surface = mappings["boundary_groups"]["top"]["surface"]
    preamble = (f"*INCLUDE,INPUT=mesh.inp\n*NSET,NSET=AllNodes,GENERATE\n1,{mesh.node_count},1\n"
                f"*SOLID SECTION,ELSET={region},MATERIAL=Reference\n"
                "*MATERIAL,NAME=Reference\n")
    mechanical = (preamble + "*ELASTIC\n2000.,0.\n*STEP\n*STATIC,SOLVER=ITERATIVE SCALING\n"
                  f"*BOUNDARY\n{bottom},1,3,0.\n*DLOAD\n")
    lines = (directory / "mesh.inp").read_text().splitlines()
    start = lines.index(f"*SURFACE,NAME={load_surface},TYPE=ELEMENT") + 1
    for line in lines[start:]:
        if line.startswith("*"):
            break
        element, side = line.split(",")
        mechanical += f"{element},P{side[1:]},5.\n"
    mechanical += "*NODE PRINT,NSET=AllNodes\nU\n*END STEP\n"
    thermal = (preamble + "*CONDUCTIVITY\n2.\n*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,0.\n"
               "*STEP\n*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE SCALING\n"
               f"*BOUNDARY\n{bottom},11,11,0.\n{top},11,11,100.\n"
               "*NODE PRINT,NSET=AllNodes\nNT\n*END STEP\n")
    (directory / "compression.inp").write_text(mechanical)
    (directory / "conduction.inp").write_text(thermal)
    return mesh


def solve(ccx, directory, name, columns):
    with (directory / (name + ".log")).open('w') as log:
        subprocess.run([ccx, name], cwd=directory, stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=30)
    text = (directory / (name + ".dat")).read_text()
    rows = {}
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == columns + 1 and re.fullmatch(r"[0-9]+", fields[0]):
            rows[int(fields[0]) - 1] = tuple(float(value) for value in fields[1:])
    return rows


def generate_layered_fixture(directory, order):
    directory.mkdir(exist_ok=True)
    segments = (Segment(0.5, 2, "Layer1", ("bottom", "interface_low"), {}),
                Segment(1.0, 2, "Layer2", ("interface_high", "top"), {}))
    mesh = sweep(SECTION, TRIANGLES, BOUNDARY, (0, 0, 2), caps=("bottom", "top"),
                 material_region="reference", segments=segments, order=order)
    sides = boundary_sides(mesh)
    write_native(directory / "mesh.zip", mesh, sides, {"fixture": "layered block"})
    mapping = write_calculix(directory / "mesh.inp", mesh, sides)
    low = mapping["boundary_groups"]["bottom"]["node_set"]
    high = mapping["boundary_groups"]["top"]["node_set"]
    materials = mapping["material_regions"]
    (directory / "conduction.inp").write_text(
        f"*INCLUDE,INPUT=mesh.inp\n*NSET,NSET=AllNodes,GENERATE\n1,{mesh.node_count},1\n"
        f"*SOLID SECTION,ELSET={materials['Layer1']},MATERIAL=Layer1\n"
        f"*SOLID SECTION,ELSET={materials['Layer2']},MATERIAL=Layer2\n"
        "*MATERIAL,NAME=Layer1\n*CONDUCTIVITY\n1.\n"
        "*MATERIAL,NAME=Layer2\n*CONDUCTIVITY\n2.\n"
        "*INITIAL CONDITIONS,TYPE=TEMPERATURE\nAllNodes,0.\n"
        "*STEP\n*HEAT TRANSFER,STEADY STATE,SOLVER=ITERATIVE SCALING\n"
        f"*BOUNDARY\n{low},11,11,0.\n{high},11,11,100.\n"
        "*NODE PRINT,NSET=AllNodes\nNT\n*END STEP\n")
    return mesh


def verify_layered_conduction(values, mesh):
    if values.keys() != set(range(mesh.node_count)):
        raise RuntimeError("The layered solve must report values at every exported node.")
    error = 0.0
    for node in range(mesh.node_count):
        z = mesh.points[3 * node + 2]
        exact = 100 * (min(z, 1) + max(z - 1, 0) / 2) / 1.5
        error = max(error, abs(values[node][0] - exact))
    if error > 0.01:
        raise RuntimeError(f"Layered conduction tolerance exceeded: {error}")
    return error


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ccx", type=Path)
    args = parser.parse_args()
    for order in (1, 2):
        directory = args.output / f"tet{4 if order == 1 else 10}"
        directory.mkdir(parents=True, exist_ok=True)
        mesh = generate_fixture(directory, order)
        layered_directory = directory / "layered"
        layered = generate_layered_fixture(layered_directory, order)
        if args.ccx is None:
            continue
        ccx = args.ccx.resolve()
        displacements = solve(ccx, directory, "compression", 3)
        temperatures = solve(ccx, directory, "conduction", 1)
        if displacements.keys() != set(range(mesh.node_count)) or temperatures.keys() != displacements.keys():
            raise RuntimeError("The reference solve must report values at every exported node.")
        displacement_error = 0.0
        temperature_error = 0.0
        for node in range(mesh.node_count):
            z = mesh.points[3 * node + 2]
            x_disp, y_disp, z_disp = displacements[node]
            displacement_error = max(displacement_error, abs(x_disp), abs(y_disp), abs(z_disp + z * 5 / 2000))
            temperature_error = max(temperature_error, abs(temperatures[node][0] - z * 50))
        if displacement_error > 1e-5 or temperature_error > 0.01:
            raise RuntimeError(f"Reference tolerances exceeded: {displacement_error}, {temperature_error}")
        layered_error = verify_layered_conduction(solve(ccx, layered_directory, "conduction", 1), layered)
        print(json.dumps({"order": order, "nodes": mesh.node_count, "elements": mesh.element_count,
                          "displacement_error_mm": displacement_error, "temperature_error": temperature_error,
                          "layered_temperature_error": layered_error}))


if __name__ == "__main__":
    main()
