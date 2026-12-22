# bitwig-core-mcp — core Python MCP server for Bitwig Studio

Standalone stdio `FastMCP` server and reusable Python client implementing the generic
[`bitwig-mcp-core/v0`](https://github.com/Vanuan/daw-mcp-specification) subset over the DrumsMCP
Bitwig extension HTTP API (`127.0.0.1:8182`, bridge 1.2.0+).

This repository is intentionally free of drum-machine kit/pad, snapshot, DSP, warp, and async-job
semantics. Those belong to profile/DSP servers such as `drum-mcp` and `voice-mcp`, which can reuse
this package's bridge client and core helpers. Generic clip notes use the bridge's `/v1/clip/grid`
endpoint; generic device access uses `/v1/devices` and `/v1/device/param`.

## Tools

| Tool | Behavior |
| --- | --- |
| `capabilities` | Advertise `bitwig-mcp-core/v0`, server name/version, all eight capabilities: `health`, `session`, `transport`, `tracks`, `scenes`, `clip-slots`, `clip-notes`, `devices`. |
| `bridge_health` | Raw bridge diagnostic: host/app/API version, importer extension, transport state. |
| `server_status` | Canonical structured health envelope (`ok`, `backend`, `verification`, `data` with `connected`). |
| `get_session` | Formatted session snapshot: transport, tracks (DRUM flag, mute/solo/armed), scenes, occupied clip slots. |
| `get_project` | Current opened project: `name`, `modified`, resolved `.bwproject` `path`, `projectDir`, `recordingsDir`, `samplesDir` (with existence flags). Read-only; path resolution combines the host project name with recent-project state and the project root. |
| `list_tracks` | Canonical structured track list (index, name, type, `hasDrumPads`, mute, solo, normalized volume). Bounded to the 64-track bank. |
| `list_scenes` | Canonical structured scene list (index, name, `occupied`, `occupiedTrackCount`). Read-only. |
| `launch_clip` | Canonical Clip Launcher launch by track selector + slot. **May start transport playback.** |
| `launch_scene` | Launch a scene by `scene_index` or `scene_name` (if both, they must resolve to the same scene). **May start transport playback and affects every track in the scene**; empty scenes are valid. |
| `read_clip` | Read clip metadata and MIDI notes from a slot. Read-only; may change track/clip selection and cursor focus. Empty slots return `occupied=false`, `contentType="unknown"`, `clip=null`, `notes=[]`. Note starts use `step_size` (default `0.0625` beats; max 1024 scanned steps). |
| `write_clip` | Write MIDI notes (`pitch`, `startBeats`, `durationBeats`, `velocity` 1..127 or normalized 0..1, optional `channel`). `overwrite=false` default -> `slot_occupied`; `mode="replace"|"merge"`; full-batch validation before mutation; duplicate pitch/start/channel rejected; `noteCount` = notes written in this call; starts quantized to a fine bridge grid (1/256 beat when the clip fits). **Grid writes are not in Bitwig's Undo stack.** |
| `list_devices` | List devices on a track or the selected track (no selection -> `precondition_failed`). Bounded to the first 8 devices per track and 64-track bank. `include_parameters=true` reads the active remote-control page (up to 8 params) and may change selected track/device/page focus. |
| `set_device_param` | Set one normalized device remote-control parameter (0..1) after resolving track/device/param. Device omitted -> first instrument/device on the resolved track. Optional `expected_current` guard (tolerance `1e-4`) -> `precondition_failed` with no write. Returns observed value; `verification="verified"` when readback is within `1e-3`, otherwise `acknowledged`. May change selection/focus. |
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
The bridge remains the source of truth. Grid `setStep` writes (`read_clip`/`write_clip` and
`drum-mcp`) bypass Bitwig Undo, while clip imports/deletes are undoable. Scene launches and device
operations share Bitwig's selection, cursor/device focus, remote-control page, and transport state
with other controllers.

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
    bridge_project,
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
    get_project,
    get_session,
    list_tracks,
    list_scenes,
    launch_clip,
    launch_scene,
    read_clip,
    write_clip,
    list_devices,
    set_device_param,
    transport,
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
