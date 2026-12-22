# bitwig-core-mcp — core Python MCP server for Bitwig Studio

Standalone stdio `FastMCP` server and reusable Python client implementing the generic
[`bitwig-mcp-core/v0`](https://github.com/Vanuan/daw-mcp-specification) subset over the frozen
DrumsMCP Bitwig extension HTTP API (`127.0.0.1:8182`).

This repository is intentionally free of drum-machine, clip-grid, snapshot, DSP, warp, and async
job semantics. Those belong to profile/DSP servers such as `drum-mcp` and `voice-mcp`, which can
reuse this package's bridge client and core helpers.

## Tools

| Tool | Behavior |
| --- | --- |
| `capabilities` | Advertise `bitwig-mcp-core/v0`, server name/version, capabilities `health`, `session`, `transport`, `tracks`, `clip-slots`, empty profiles/extensions. |
| `bridge_health` | Raw bridge diagnostic: host/app/API version, importer extension, transport state. |
| `server_status` | Canonical structured health envelope (`ok`, `backend`, `verification`, `data` with `connected`). |
| `get_session` | Formatted session snapshot: transport, tracks (DRUM flag, mute/solo/armed), scenes, occupied clip slots. |
| `list_tracks` | Canonical structured track list (index, name, type, `hasDrumPads`, mute, solo, normalized volume). |
| `list_scenes` | Canonical structured scene list (index, name, `occupied`, `occupiedTrackCount`). Read-only; `launch_scene` is not exposed by the frozen v1 bridge. |
| `launch_clip` | Canonical Clip Launcher launch by track selector + slot. **May start transport playback.** |
| `transport` | `play`, `continue`, `stop`, `togglePlay`, `undo`, `redo`, `setTempo` (20..999), `setPosition` (`beats >= 0`), `arrangerRecord` (`enabled`), `returnToArrangement` (optional track), `launchClip` (track + `slot`). Transport writes are not always undoable. |

Canonical tools return:

```json
{"ok": true, "backend": "bitwig", "verification": "verified", "data": {}}
```

and structured failures:

```json
{"ok": false, "backend": "bitwig", "error": "bad_request", "message": "..."}
```

`get_session` and `bridge_health` preserve their existing text/raw wire output for compatibility.
The bridge remains the source of truth; `setStep` grid writes (in `drum-mcp`) bypass Bitwig Undo,
while clip imports/deletes are undoable.

## Environment / bootstrap

```sh
cd bitwig-core-mcp
uv sync --frozen        # Python 3.12 venv at .venv from pyproject.toml + uv.lock
./run.sh                # runs server.py over stdio
```

| Variable | Default |
| --- | --- |
| `BITWIG_MCP_BASE_URL` | fallback `DRUMSMCP_BASE_URL`, then `http://127.0.0.1:8182` |
| `BITWIG_MCP_DEFAULT_TRACK` | fallback `DRUMSMCP_DEFAULT_TRACK`; optional default track name when selectors are omitted |

## Reusable package

Install as a path dependency from a sibling server:

```toml
[project]
dependencies = [
  "bitwig-core-mcp",
]

[tool.uv.sources]
bitwig-core-mcp = { path = "../bitwig-core-mcp" }
```

Useful imports:

```python
from bitwig_core_mcp.bridge import (
    BridgeError,
    bridge_request,
    bridge_health,
    project_tempo,
    bridge_track,
    resolve_track,
)
from bitwig_core_mcp.core import (
    canonical_ok,
    canonical_error,
    capabilities_payload,
    format_session,
    server_status,
    get_session,
    list_tracks,
    list_scenes,
    transport,
    launch_clip,
)
```

`bridge_request` sends `Connection: close` for clean Bitwig extension reloads and accepts an
optional `base_url` override. `resolve_track` supports index, exact/unique substring name,
optional `default_track`, and `require_drum_pads` (with profile-compatible `no_drum_device` /
`no_drum_track` errors).

## Tests

```sh
.venv/bin/python test/smoke.py
```

The shared `bitwig-core-mcp` package is developed alongside `drum-mcp`, `voice-mcp`, and the
`extension/` Java bridge.
