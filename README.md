# FreeCAD MCP Server `mcpfreecad`

`mcpfreecad` is an MCP server for driving a running FreeCAD session. It exposes document management, modeling, inspection, snapshot, and optional workbench operations to MCP clients over `stdio` or authenticated remote HTTP.

The server is designed around a small Python bridge that is loaded into FreeCAD's embedded interpreter. The MCP process then talks to that bridge over localhost.

## Features

- `stdio` and API-key authenticated `remotehttp` transports
- document lifecycle tools for opening, saving, closing, and enumerating FreeCAD documents
- explicit model inspection via document tree, topology, sketch status, and sketch details tools
- deferred bridge restart and listener recovery without recreating the GUI dispatcher
- modeling support for Part primitives, PartDesign bodies/pads/pockets, spreadsheets, Draft arrays, and snapshots
- dimensioned TechDraw sheets with section hatching, hole tables, thread callouts, datum and tolerance annotations, drawing validation, and inline PNG/SVG/PDF delivery
- compact topology summaries and non-destructive assembly pose/clearance validation
- reusable object library backed by BREP plus JSON metadata
- optional workbench integration for helpers such as `freecad.gears`, Fasteners, Curves sketch-on-surface workflows, and A2plus assembly operations when available
- optional OpticsWorkbench ray tracing, optical material models and inline viewport images
- native CAD material cards and per-solid assignments
- tetrahedral FEM volume meshes with named boundary regions, quality checks, and native ZIP/CalculiX export
- optional CalculiX and Elmer analyses for mechanical, thermal, electrical, magnetic, acoustic, flow and transport studies, numerical result inspection, native result overlays, adaptive refinement, and CAD parameter studies
- remote snapshot retrieval through authenticated URLs or tokenized snapshot download URLs

For LLM-facing operating guidance, see the [design](skill/freecad-mcp-design/SKILL.md),
[TechDraw](skill/freecad-mcp-techdraw/SKILL.md), [Optics](skill/freecad-mcp-optics/SKILL.md), and [FEM](skill/freecad-mcp-fem/SKILL.md) skills.

See [FEM volume meshes](docs/fem-volume-mesh.md), [Optics Workbench support](docs/optics.md) and [CAD material assignments](docs/materials.md) for tool details.

For FEM tool details and portable formats, see the [MCP API](docs/fem-mcp-api.md), [FEM contracts](docs/fem-contracts.md), and [solver domains](docs/fem-solvers.md).

## FEM parameter study demonstration

The following video shows how FreeCAD and CalculiX can work together to
explore a design. The study varies the dimensions of a simple test part,
rebuilds its geometry and mesh, and compares the resulting volume and stress.
The aim is to find a lighter design that stays within the chosen stress limit.

[![FEM optimization demonstration](docs/_media/fem-optimization-poster.png)](docs/_media/fem-optimization.mp4)

[Watch the FEM optimization demonstration (MP4)](docs/_media/fem-optimization.mp4)

The study runs multiple calculations across different parameter combinations
and keeps track of successful results, invalid geometry, and solver failures.
A promising design is then checked with a finer mesh to see how much the
results change. The animation uses a consistent view and color scale so the
different designs are easier to compare.

**Numerical software demonstration only.** The idealized static hole loading,
elastic material assumptions, and recovery indicator do not establish
equipment safety. Physical qualification of climbing equipment requires
the applicable prescribed tests and material and manufacturing evidence.
The reference context includes [DIN EN 15151-2](https://www.dinmedia.de/en/standard/din-en-15151-2/143548057),
[UIAA 129](https://www.theuiaa.org/documents/safety-standards/129_BreakingDevice_UIAA_V9_2018.pdf),
and [Hydro's EN AW-6060 extrusion material data](https://www.hydro.com/globalassets/08-about-hydro/hydro-worldwide/germany/extrusion-germany/alloy-data-sheets/hydro-en-aw-6060.pdf).

## FEM electrostatic voltage sweep

The following video shows an Elmer electrostatic study of an idealized Einzel
lens. The central electrode voltage is increased from 0 to 300 V and then
reduced to 0 V. The potential and electric-field sections are calculated for
each voltage setting using the same mesh, camera and color scales.

[![Einzel lens electrostatic voltage sweep](docs/_media/fem-einzel-lens-poster.png)](docs/_media/fem-einzel-lens.mp4)

[Watch the electrostatic voltage sweep (MP4)](docs/_media/fem-einzel-lens.mp4)

The sequence contains 101 stationary calculations. It shows the field in the
modeled vacuum domain; particle trajectories and fields beyond that domain
are outside the example. The electric-field contour uses element averages,
while the separately labeled peak is taken from the original numerical samples.

## Further Information

There is an accompanying [blog article](https://www.tspi.at/2026/08/06/llmfreecad.html) that describes some of the usage and motivation behind this project.

![Obligatory comic drawing](https://raw.githubusercontent.com/tspspi/mcpFreeCAD/refs/heads/master/docs/_media/llmcad001.png)

## Installation

The server uses the MCP Python SDK 2 API and requires Python 3.11 or newer.

Install from PyPI:

```sh
pip install mcpfreecad
```

To enable remote HTTP mode:

```sh
pip install "mcpfreecad[remote]"
```

For local development:

```sh
git clone <repository-url>
cd mcpFreeCAD
pip install -e .
pip install -e ".[remote]"
```

## Quick Start

1. Start FreeCAD.
2. Load the bridge module inside the FreeCAD Python console.
3. Start `mcpfreecad` in `stdio` mode or `remotehttp` mode.
4. Connect your MCP client and call `bridge_status`.

Example bridge loading from a checkout:

```python
exec(open("/path/to/mcpFreeCAD/examples/freecad_bridge_loader.py").read(), globals(), globals())
```

By default, the loader starts the bridge on `127.0.0.1:48111` with token `change-me`. Set `MCPFREECAD_CONFIG` to read explicit bridge settings from a configuration file, or call `start_bridge_server(...)` directly. `restart_bridge_server` requires code-execution permission and schedules the restart after the current response.

## Configuration

The default configuration path is `~/.config/mcpfreecad.conf`.

Example configuration:

```json
{
  "mode": "remotehttp",
  "logging": {
    "level": "INFO"
  },
  "bridge": {
    "host": "127.0.0.1",
    "port": 48111,
    "token": "change-me",
    "timeout_seconds": 30.0
  },
  "remote_server": {
    "transport": {
      "uds": "/var/run/mcpfreecad.sock"
    },
    "url_prefix": "https://mcp.example.com/freecad/"
  },
  "stdio": {
    "library_root": "/srv/mcpfreecad/stdio-library",
    "allow_code_execution": true,
    "allow_library_write": true,
    "allow_snapshots": true
  },
  "api_keys": [
    {
      "id": "cad-agent",
      "kdf": {
        "algorithm": "argon2id",
        "salt": "BASE64",
        "time_cost": 3,
        "memory_cost": 65536,
        "parallelism": 1,
        "hash_len": 32,
        "hash": "BASE64"
      },
      "library_root": "/srv/mcpfreecad/cad-agent-library",
      "allow_code_execution": true,
      "allow_library_write": true,
      "allow_snapshots": true
    }
  ]
}
```

Generate or rotate a remote API key:

```sh
mcpfreecad --config ~/.config/mcpfreecad.conf --genkey cad-agent
```

## Running

StdIO mode:

```sh
mcpfreecad --config ~/.config/mcpfreecad.conf
```

Remote HTTP mode:

```sh
mcpfreecad --config ~/.config/mcpfreecad.conf --transport remotehttp
```

The remote HTTP wrapper accepts:

- `Authorization: Bearer <token>`
- `X-API-Key: <token>`
- `?mcp=<token>`
- legacy `?api_key=<token>`

`/status` is intentionally public so it can be used for health checks.

## Reverse Proxy Notes

The MCP 2 SDK Streamable HTTP application is created with:

```python
server.streamable_http_app(
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
```

That is intentional for reverse-proxy deployments.

Example Apache layout:

```apache
ProxyPass        /freecad/status      http://127.0.0.1:18080/status
ProxyPassReverse /freecad/status      http://127.0.0.1:18080/status

ProxyPass        /freecad/mcp/        http://127.0.0.1:18080/mcp/
ProxyPassReverse /freecad/mcp/        http://127.0.0.1:18080/mcp/

ProxyPass        /freecad/snapshots/  http://127.0.0.1:18080/snapshots/
ProxyPassReverse /freecad/snapshots/  http://127.0.0.1:18080/snapshots/
```

When `remote_server.url_prefix` is configured, snapshot download URLs are returned as absolute URLs rooted there. Otherwise they fall back to relative `../snapshots/...` paths.

## Snapshot Retrieval

`capture_snapshot(...)` returns:

- `snapshot_id`
- `download_url`
- `download_url_with_token`

`download_url` requires normal MCP auth again.

`download_url_with_token` is an easier direct-fetch URL for clients that cannot conveniently resend MCP auth. It contains a random in-memory token and returns `image/png`.

You can also retrieve a registered snapshot inline through:

```text
get_snapshot_base64(snapshot_id="...")
```

Snapshots are exposed only if they were created through `capture_snapshot(...)`. Arbitrary server files are not downloadable through the snapshot route.

## FreeBSD rc.d Service

A sample rc.d script is included at `freebsd/rc.d/mcpfreecad`.

Install it as:

```sh
install -m 0555 freebsd/rc.d/mcpfreecad /usr/local/etc/rc.d/mcpfreecad
```

Default `rc.conf` settings:

```sh
mcpfreecad_enable="YES"
mcpfreecad_config="/usr/local/etc/mcpfreecad.conf"
```

Optional overrides:

```sh
mcpfreecad_daemon_user="mcpfreecad"
mcpfreecad_command="/usr/local/bin/mcpfreecad"
mcpfreecad_transport="remotehttp"
mcpfreecad_flags=""
mcpfreecad_pidfile="/var/run/mcpfreecad.pid"
```

## Technical Drawings

After CAD geometry is validated, the recommended workflow includes dimensioned
TechDraw documentation before manufacturing preparation. The tools support
metric A4..A0 sheet presets, orthographic and isometric views, sections, details,
measured dimensions, annotations and inspected hole pitch circles.

`render_techdraw_page` returns an inline MCP image, so a client can inspect the
drawing without access to FreeCAD's files. `export_techdraw_drawing` delivers
SVG or PDF bytes with size and SHA-256 metadata. Rendering and exports require
snapshot permission and the FreeCAD GUI.

Run `check_techdraw_conformance`, read its findings and coverage gaps, then
inspect the MCP image. Save/reopen and recheck the measurements before delivery.
Disable editing frames with `set_techdraw_view_frames(enabled=false)` when edits
are finished. These checks assist review; they do not certify a complete
manufacturing specification or standards conformance.

See [TechDraw tools and limitations](docs/techdraw.md) and the
[TechDraw skill](skill/freecad-mcp-techdraw/SKILL.md).

## Optional Workbenches

`mcpfreecad` only surfaces optional workbench tools when the corresponding workbench is available on the host. This currently includes support for areas such as:

- `freecad.gears`
- Fasteners
- Curves
- A2plus

## Repository Layout

- `mcpfreecad/`: package source
- `examples/`: bridge loader and smoke examples
- `freebsd/`: FreeBSD service helper
- `tests/`: automated test suite
- `skill/`: Codex skill material

## Testing

Run the Python test suite with:

```sh
pytest -q
```

For bridge-side smoke testing from a checkout:

```sh
python3 examples/freecad_bridge_smoke.py
python3 examples/freecad_bridge_smoke.py --with-fasteners
```

