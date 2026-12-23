# bitwig-core-mcp — core Python MCP server for Bitwig Studio

Standalone stdio `FastMCP` server and reusable Python client implementing the generic
[`bitwig-mcp-core/v0`](https://github.com/Vanuan/daw-mcp-specification) subset over the DrumsMCP
Bitwig extension HTTP API (`127.0.0.1:8182`, bridge 1.15.0+; the generic core tools work from 1.2.0).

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
| `get_project` | Current opened project: `name`, `modified`, `projectBinding` (`file`/`untitled`/`ambiguous`/`unknown`), resolved `.bwproject` `path`, `projectDir`, `recordingsDir`, `samplesDir`, `managedSamplesDir`, and discovered `bitwigRoots` (`projects`/`libraries`/`soundContent`). Read-only; live project name is read from `GET /v1/project` on every call and re-resolved immediately when it changes. |
| `list_project_audio_references` | Read the saved `.bwproject` and list existing audio references (project-relative `recordings/`/`samples/` plus external paths dragged into Bitwig) with `fileId` handles and header-only `soundfile.info` metadata. Warns when the project is modified so you can press Ctrl+S to flush new clips. Read-only. |
| `list_tracks` | Canonical structured track list (index, name, type, `hasDrumPads`, mute, solo, normalized volume). Bounded to the 64-track bank. |
| `create_track` | Create an `instrument`, `audio`, or `effect` track via the public `Application` API. `position=-1` appends; optional `name` renames the new track. Returns `track` + counts. |
| `duplicate_track` | Duplicate a track (devices, clip slots, Arrangement clips) via `Track.duplicate()`. Supports `expected_name` guard and optional `name` rename; returns `source`, new `track`, and counts. Inserting shifts later indices. |
| `remove_track` | Remove a track via `Track.deleteObject()`. Supports `expected_name` guard; Master is protected and groups require `allow_group=true`. Returns `deleted` + counts. Removing shifts later indices. |
| `set_track_state` | Set track `mute`/`solo`/`armed` via the public API. Resolve by `track_name` or `track_index`; optional `expected_name` guard. Provide at least one flag. Returns updated `track` state, `requested` flags, and verification. Bitwig may record one Undo step per changed flag. |
| `list_scenes` | Canonical structured scene list (index, name, `occupied`, `occupiedTrackCount`). Read-only. |
| `launch_clip` | Canonical Clip Launcher launch by track selector + slot. **May start transport playback.** |
| `launch_scene` | Launch a scene by `scene_index` or `scene_name` (if both, they must resolve to the same scene). **May start transport playback and affects every track in the scene**; empty scenes are valid. |
| `read_clip` | Read clip metadata and MIDI notes from a slot. Read-only; may change track/clip selection and cursor focus. Empty slots return `occupied=false`, `contentType="unknown"`, `clip=null`, `notes=[]`. Note starts use `step_size` (default `0.0625` beats; max 1024 scanned steps). |
| `write_clip` | Write MIDI notes (`pitch`, `startBeats`, `durationBeats`, `velocity` 1..127 or normalized 0..1, optional `channel`). `overwrite=false` default -> `slot_occupied`; `mode="replace"|"merge"`; full-batch validation before mutation; duplicate pitch/start/channel rejected; `noteCount` = notes written in this call; starts quantized to a fine bridge grid (1/256 beat when the clip fits). **Grid writes are not in Bitwig's Undo stack.** |
| `list_devices` | List devices on a track or the selected track (no selection -> `precondition_failed`). Bounded to the first 8 devices per track and 64-track bank. `include_parameters=true` reads the active remote-control page (up to 8 params) and may change selected track/device/page focus. |
| `set_device_param` | Set one normalized device remote-control parameter (0..1) after resolving track/device/param. Device omitted -> first instrument/device on the resolved track. Optional `expected_current` guard (tolerance `1e-4`) -> `precondition_failed` with no write. Returns observed value; `verification="verified"` when readback is within `1e-3`, otherwise `acknowledged`. May change selection/focus. |
| `analyze_clip_lengths` | Read-only reconciliation of clip length sources for a Launcher slot, unselected Arrangement clip (`track_index` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Decodes each event's `sourceFilePath` to true PCM EOF and finds the last audible 50 ms windowed-RMS frame above `silence_threshold_db` (plus `tail_margin_sec`, ignoring incomplete EOF partial frames so an EOF pop cannot mask a silent tail), projecting both through the event's `warps[{beat, seconds}]` map (or project BPM in RAW mode, clamped by `sampleStopTime`) into clip-local and Arrangement timeline beats. Returns `project_bpm`, `time_signature`, `track_end_beat`, `container` bounds, `lengths` (`container`, `model_events`, `true_decoded`, `audible`, each with effective + unclamped fields), per-event breakdown (`declaredSourceDurationSec`, `trueDecodedDurationSec`, `lastAudibleSec`, `headerDurationMismatch`), `safe_to_trim`/`unsafe_reasons` (`clip_is_looped`, `events_empty`, `missing_source_path`, `unreadable_source_path`), `recommended_trim` (`exact` and `snap_beats`-rounded-up for `audible` and `decoded_eof`, plus `overhang_beats`), `warnings` (includes `header_duration_mismatch`), and a fresh `expected_*` `guard`. Decoded stats are cached in memory by `(path, mtime, size, threshold)`. |
| `trim_arranger_clip_to_audio` | Dry-run-first overhang trim for an unlooped Arrangement clip (`track_index` + `clip_index`). Runs `analyze_clip_lengths`; fails closed with `unsafe_reasons` if `safe_to_trim=false`, and refuses cleanly with `no_overhang` when the target is `>=` the current container length (never extends). `mode="audible"` or `"decoded_eof"`; `snap_beats` rounds up to the next grid multiple (`null` for exact); `dry_run=true` default returns the before/after plan. With `dry_run=false` it calls `edit_clip_container` with `timeline_length_beats` and the fresh guard (caller `expected_*` values override) and returns verified readback, Undo note, and single-step Undo. |
| `transport` | `play`, `continue`, `stop`, `togglePlay`, `undo`, `redo`, `setTempo` (20..999), `setPosition` (`beats >= 0`), `arrangerRecord` (`enabled`), `returnToArrangement` (optional track), `launchClip` (track + `slot`). Transport writes are not always undoable. |
| `list_arranger_clips` | Experimental Bitwig 5.2 only, SHA-256-gated reflection: flattened Arrangement clip list with `trackIndex`/`trackName`, `trackEndBeat` (max clip end on the track), `clipIndex`, `name` (real UI clip name via `CxV.rPn()`), `sampleName`, `sourceFilePath`, `displayName`, timeline bounds (`startBeat`/`endBeat`/`lengthBeats`), `playStartBeat`/`playStopBeat`, loop region (`loopStartBeat`/`loopEndBeat`/`loopLengthBeats`/`loopEnabled`), `eventCount`, `mode`, `tempo`, `warpPoints`, `raw`, `reverse`, and a compact `guard` object for write tools. `clip_index` is read-time only; re-query after edits that add/remove/reorder clips. Optional `track_name`/`track_index` filter and `include_events`. Read-only. |
| `inspect_audio_events` | Experimental 5.2 reflection read for a Launcher slot, unselected Arrangement clip (`track` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Returns event details, clip-local `startBeat`/`endBeat`, `sampleName`, `sourceFilePath` (absolute on-disk source path, null if unavailable), and a compact `guard` object. Read-only. |
| `set_audio_stretch_and_tempo` | Experimental 5.2 reflection: `mode`, `tempo`, `keep_end`, and common warp flags (`preserve_formants`, `preserve_transients_mode`, `onset_threshold`); `mode` + `tempo` is atomic in one Undo step (e.g. RAW → `STRETCH_SUBBANDS_24` @ 72.5 BPM). Accepts `expected_*` guards from the read tools (missing ones are auto-filled from a prior read). `event_index`/`all_events` for multi-event clips, `allow_warp_collapse` for >2 warp markers, `dry_run=true` for read-only preview. Native single-step Undo; returns `guard`, before/after, undo, verification, and top-level `warnings`. |
| `edit_audio_event_mix_and_fades` | Experimental 5.2 reflection: `gain_db`, `transpose`, `pan`, `reverse`, `fade_in_beats`, `fade_out_beats`, fade shapes, timing, and RAW trim. Accepts `expected_*` guards; `event_index`/`all_events`; `overwrite_curves` for multi-point expression curves; `dry_run=true`. Native single-step Undo; top-level `warnings`. Stretch/tempo edits use `set_audio_stretch_and_tempo`. |
| `inspect_clip_container` | Unified clip-container read for a Launcher slot, unselected Arrangement clip (`track` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Unselected Arrangement clips require 5.2 SHA-gated reflection; Launcher/selected targets try reflection for full bounds and fall back to the public Extension API when reflection is unavailable. Returns `clipIndex`, `clipClass`, `name`, `sampleName`, `displayName`, timeline bounds (null on public fallback), play/loop fields, audio-event summary, and a `guard` object. Read-only. |
| `edit_clip_container` | Unified clip-container write. Launcher slots and the selected Arrangement clip use the public-API endpoints when only `play_start_beat`, `play_stop_beat`, `loop_start_beat`, `loop_length_beats`, `loop_enabled`, and `name` are requested (works without the 5.2 SHA gate). Unselected Arrangement clips, `timeline_start_beat` (moves the clip), `timeline_length_beats`/`timeline_end_beat` (resize), `allow_overlap`, or full `expected_*` guards route to 5.2 reflection (single-step Undo, overlap protection). Moving/resizing across a sibling clip returns `409 clip_overlap` unless `allow_overlap=true`; `clipIndex` is refreshed after a move reorders the lane. `dry_run=true` previews. Bitwig ignores `play_stop` while `loop_enabled=true`; readback returns `verified=false` plus a warning instead of toggling loop state. `content_start_beat` (audio-event offset) remains separate in `edit_audio_event_mix_and_fades`. |

Canonical tools return:

```json
{"ok": true, "backend": "bitwig", "verification": "verified", "data": {}}
```

and structured failures:

```json
{"ok": false, "backend": "bitwig", "error": "bad_request", "message": "..."}
```

`get_session` and `bridge_health` preserve their existing text/raw wire output for compatibility.
The 5.2 reflection tools expose a compact `guard` object from `list_arranger_clips` and
`inspect_audio_events`; pass its `expected_*` keys back to the write tools. Caller-supplied
`expected_*` values take precedence and catch stale reads; pass them when targeting Arrangement
clips. Any omitted guard falls back to the server's immediate pre-write snapshot (server-side race
protection only, not stale-read detection). Write tools never
silently bypass 409 safety rails (`precondition_failed`, `multi_event_clip`,
`warp_points_collapse`, `curve_overwrite_required`, `clip_overlap`): they return explicit messages and require the
corresponding opt-in flags. `dry_run=true` maps to `apply=false`, `warnings` is surfaced at the top
level of the tool response, and `reflection_unavailable`/`native_unavailable` explains the SHA-256
gate on non-5.2 builds instead of leaking a raw HTTP error. The bridge remains the source of truth. Grid `setStep` writes (`read_clip`/`write_clip` and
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
| `BITWIG_PROJECTS_ROOTS` | optional override; default discovers project roots from Bitwig `*.prefs` (legacy `BITWIG_MCP_PROJECTS_ROOT` / `DRUMSMCP_PROJECTS_ROOT` also accepted) |
| `BITWIG_ASSET_ROOTS` | optional read-only override; default uses discovered Bitwig library/sound-content roots |
| `BITWIG_PROJECT_OVERRIDE` | unset (headless project dir or `.bwproject`; never set in Zed) |
| `BITWIG_CONFIG_DIR` | OS-standard Bitwig config dir (Linux `~/.BitwigStudio`, macOS/Windows platform equivalents) |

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
from bitwig_core_mcp.audio_events import (
    edit_audio_event_mix_and_fades,
    inspect_audio_events,
    list_arranger_clips,
    set_audio_stretch_and_tempo,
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
`bitwig-mcp-backend/` Java bridge.
