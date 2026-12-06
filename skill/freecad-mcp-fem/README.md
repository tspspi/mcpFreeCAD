# FreeCAD MCP FEM Skill

This Codex skill teaches a repeatable workflow for FEM setup, meshing, solver execution, result inspection, and later design-correction loops through the `mcpfreecad` MCP server.

It is intentionally separate from general CAD modeling and CAM planning so solver, meshing, and result-interpretation guidance are only loaded when analysis work is actually needed.

## Installation

Global installation:

```sh
mkdir -p ~/.agents/skills
cp -R freecad-mcp-fem ~/.agents/skills/
```

Repository-local installation:

```sh
mkdir -p .agents/skills
cp -R freecad-mcp-fem .agents/skills/
```

Restart Codex if the skill does not appear automatically.

Invoke explicitly with:

```text
$freecad-mcp-fem Create, mesh, solve, and inspect FEM analyses ...
```

## Contents

- `SKILL.md`: compact FEM operating workflow
- `references/FEM_PLAN.md`: FEM operating reference
- `references/MCP_EXECUTION.md`: exact MCP procedures and example payloads
