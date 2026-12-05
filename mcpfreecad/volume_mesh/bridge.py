"""Adapt mesh commands to the FreeCAD bridge's CAD-thread dispatch."""

COMMANDS = frozenset({
    "get_fem_mesh_capabilities", "generate_fem_volume_mesh", "read_fem_mesh_chunk",
    "set_fem_mesh_regions", "get_fem_mesh_regions",
})


def execute_bridge(command, params, app, part, dispatcher, get_document):
    from . import freecad_regions
    from .runtime import capabilities, execute

    def run_on_gui(callback):
        if dispatcher is not None and bool(getattr(app, "GuiUp", False)):
            return dispatcher.call(callback, {})
        return callback()

    if command == "get_fem_mesh_capabilities":
        return run_on_gui(lambda: capabilities(app))
    if command in {"set_fem_mesh_regions", "get_fem_mesh_regions"}:
        def manage_regions():
            return freecad_regions.execute(
                command, get_document(params.get("document_name")), params.get("object_name"),
                params.get("definitions"), app.Vector)

        return run_on_gui(manage_regions)
    return execute(command, params, get_document, part, run_on_gui, app=app)
