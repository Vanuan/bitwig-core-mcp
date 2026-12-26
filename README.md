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
| `capabilities` | Advertise `bitwig-mcp-core/v0`, server name/version, all eight required capabilities (`health`, `session`, `transport`, `tracks`, `scenes`, `clip-slots`, `clip-notes`, `devices`), optional `track-edit`, and the extension-scoped `media` tag. |
| `bridge_health` | Raw bridge diagnostic: host/app/API version, importer extension, transport state. |
| `server_status` | Canonical structured health envelope (`ok`, `backend`, `verification`, `data` with `connected`). |
| `get_session` | Formatted session snapshot: transport, tracks (DRUM flag, mute/solo/armed), scenes, occupied clip slots. |
| `get_project` | Current opened project: `name`, `modified`, `projectBinding` (`file`/`untitled`/`ambiguous`/`unknown`), resolved `.bwproject` `path`, `projectDir`, `recordingsDir`, `samplesDir`, `managedSamplesDir`, and discovered `bitwigRoots` (`projects`/`libraries`/`soundContent`). Read-only; live project name is read from `GET /v1/project` on every call and re-resolved immediately when it changes. |
| `list_project_audio_references` | Read the saved `.bwproject` and list existing audio references (project-relative `recordings/`/`samples/` plus external paths dragged into Bitwig) with `fileId` handles and header-only `soundfile.info` metadata. Warns when the project is modified so you can press Ctrl+S to flush new clips. Read-only. |
| `list_tracks` | Canonical structured track list (index, name, type, `hasDrumPads`, mute, solo, normalized volume, `volumeDisplayed`, `pan`, `panDisplayed`, `parentGroupIndex`, `parentGroupName`). Bounded to the 64-track bank. |
| `create_track` | Create an `instrument`, `audio`, or `effect` track via the public `Application` API. `position=-1` appends; optional `name` renames the new track. Returns `track` + counts. |
| `duplicate_track` | Duplicate a track (devices, clip slots, Arrangement clips) via `Track.duplicate()`. Supports `expected_name` guard and optional `name` rename; returns `source`, new `track`, and counts. Inserting shifts later indices. |
| `remove_track` | Remove a track via `Track.deleteObject()`. Supports `expected_name` guard; Master is protected and groups require `allow_group=true`. Returns `deleted` + counts. Removing shifts later indices. |
| `mixer_get_track` | Canonical mixing read. Read one track's state via `GET /v1/track/state`: mute, solo, armed, normalized `volume` + `volumeDisplayed` (dB), `pan` (-1..1) + `panDisplayed`, and group membership. Resolve by `track_name`/`track_index`. |
| `set_track_state` | Set track `mute`/`solo`/`armed` and/or normalized `volume` (0..1) and/or `pan` (-1..1, 0 = center) via the public `Channel` API. Resolve by `track_name` or `track_index`; optional `expected_name` guard. Provide at least one field. Returns updated `track` state, `requested` values, and verification. Bitwig may record one Undo step per changed flag. |
| `mixer_group_tracks` | Canonical `bitwig-mcp-ext-mixing/v0` tool. Group tracks into a new Group track (bridge 1.23.0 reflection on 5.2/6.1.10; public API has no grouping mutation). Select with `track_name`/`track_index` or lists via `track_names`/`track_indexes`; optional `name` renames the new group. Rejects Master and tracks with different parents. Returns `group`, `grouped`, counts, and verified readback. Inserts a group track and shifts indices. |
| `mixer_ungroup_tracks` | Canonical mixing tool. Ungroup one Group track, moving its children to the parent group and removing the group track. Resolve by `track_name`/`track_index`. Requires a Group target. Returns `ungrouped`, `children`, counts, and verified readback. |
| `mixer_move_track` | Canonical mixing tool. Move one track into an existing Group track (`target_group_name`/`target_group_index`). Rejects Master, non-group targets, self/descendant cycles, and tracks already in the target group. Returns `moved`, `group`, `trackCount`, and verified readback. |
| `mixer_track_tree` | Canonical mixing read. Return the flat track bank including tracks hidden inside Group tracks, with `parentGroupIndex`/`parentGroupName` and compact per-track `devices`. Read-only. |
| `list_group_children` | List tracks from the bridge's fixed group-child bank (currently Track 4 on the reference project). Returns `groupIndex`, `expanded`, child tracks, and device summaries. Use `mixer_track_tree` for arbitrary groups. |
| `actions_list` | Canonical actions read. List `Application.getActions()` entries (`id`, `name`, `category`) with optional substring `query`. Read-only; invocation is not yet exposed by the bridge. |
| `list_scenes` | Canonical structured scene list (index, name, `occupied`, `occupiedTrackCount`). Read-only. |
| `launch_clip` | Canonical Clip Launcher launch by track selector + slot. **May start transport playback.** |
| `launch_scene` | Launch a scene by `scene_index` or `scene_name` (if both, they must resolve to the same scene). **May start transport playback and affects every track in the scene**; empty scenes are valid. |
| `read_clip` | Read clip metadata and MIDI notes from a slot. Read-only; may change track/clip selection and cursor focus. Empty slots return `occupied=false`, `contentType="unknown"`, `clip=null`, `notes=[]`. Note starts use `step_size` (default `0.0625` beats; max 1024 scanned steps). |
| `write_clip` | Write MIDI notes (`pitch`, `startBeats`, `durationBeats`, `velocity` 1..127 or normalized 0..1, optional `channel`). `overwrite=false` default -> `slot_occupied`; `mode="replace"|"merge"`; full-batch validation before mutation; duplicate pitch/start/channel rejected; `noteCount` = notes written in this call; starts quantized to a fine bridge grid (1/256 beat when the clip fits). **Grid writes are not in Bitwig's Undo stack.** |
| `list_devices` | List devices on a track or the selected track (no selection -> `precondition_failed`). Bounded to the first 8 devices per track and 64-track bank. `include_parameters=true` reads only the **active** remote-control page (up to 8 params) and may change selected track/device/page focus; select a page first with `set_device_param(page_index=…)` or the safe probe sequence below. |
| `set_device_param` | Set one normalized device remote-control parameter (0..1) after resolving track/device/param. Device omitted -> first instrument/device on the resolved track. `page_index` is applied **before** parameter lookup: a nonmatching `param_name` (e.g. `__page_probe__`) returns `param_not_found` without writing but selects the page — use that with `list_devices(include_parameters=true)` to discover pages safely. `param_name` matches exact then unique substring (`ambiguous_param` on ties); out-of-range page -> `page_not_found`. Optional `expected_current` guard (tolerance `1e-4`) -> `precondition_failed` with no write. Returns observed value/displayed/pageIndex; `verification="verified"` when readback is within `1e-3`, otherwise `acknowledged`. May change selection/focus. |
| `devices_delete` | Delete one device from a visible track (`track_*`) or a flat track including hidden group children (`flat_index`/`flat_name`). Resolve by `device_index` or `device_name`. Returns deleted device, before/after device counts, remaining devices, and verified readback. |
| `devices_layer_list` | List layers of the bridge-initialized layered device (Instrument Layer; currently Track 5 / device 0). Returns layer index/name/volume/volumeDisplayed/mute/solo and nested devices. Read-only. |
| `devices_layer_add` | Append a new empty layer through Bitwig's nested-chain API inside an undo transaction. Fresh Instrument Layers start with 0 layers. Returns layers before/after and the updated layer list. |
| `devices_layer_set` | Set a layer's normalized `volume` (0..1), `mute`, `solo`, and/or `name`; returns observed volume/display/mute and verification. |
| `devices_layer_device_insert` | Insert a native `device_uuid`, load `file_path`, or copy devices into a layer from `copy_from_track_index`, `copy_from_flat_index`, or `copy_from_group_child_index`/`name` + `copy_from_device_indexes`/`copy_from_device_index`. Preserves copied device parameter state; returns device readback and verification. |
| `devices_layer_param_get` | Read remote-control pages/parameters of a device inside a layer (`layer_index`, `device_in_layer`, optional `page_index`). Returns deviceName, pageNames/pageCount/selectedPageIndex, and parameters. |
| `devices_layer_param_set` | Set a normalized (0..1) parameter on a device inside a layer by `param_index` or `param_name`; optional `page_index` and `expected_current`. Returns before/after readback and verification. |
| `devices_layer_automation_set` | Write sorted boolean arranger automation points `[{time, value}]` (beats) on a layer parameter (currently `mute`) through Bitwig's document API inside an undo transaction. |
| `get_device_voicing` | Experimental Bitwig 5.2 reflection (bridge 1.21.0+): read device voicing not exposed by the public Controller API — Polymer Inspector `voices`, `desiredVoices`, `softVoiceLimit`, `rawVoices`, `voiceMode` (`Wyl`), `retrigger` (`BwI`), `notePriority` (`UmB`), `noteSource`, `triggerMode`, and secondary counters. Read-only. |
| `set_device_voicing` | Experimental 5.2 reflection: set `voices` (Inspector 1..64; 1 = mono), `voice_mode` (`ALTERNATING_VOICES`, `TRUE_MONO`), `retrigger` (`NEVER`, `ON_NOTE_ON`, `ALWAYS`), and/or `note_priority` (`LAST`, …). Uses the same model chain as the UI (user_requested_voices → desired_voices → soft_voice_limit/TYl), verifies readback, and returns `before`/`after`/`applied`/`warnings`. `apply=false` dry run. |
| `inspect_device_modulation` | Experimental 5.2 reflection: list modulation sources/mappings (`sourceIndex`, `shortName`, `targetPath`, scaled `amount`, `rawAmount`, `transfer`, flags) and the internal parameter table (`index`, `key`, `label`, display `value`, `path`), optionally filtered with `param_filter`. Use it as a state snapshot and to disambiguate duplicate sources (multiple `VELOCITY` expressions) and duplicate parameter keys (`CUTOFF` filter vs high-pass). Read-only. |
| `assign_device_modulation` | Experimental 5.2 reflection: **create or update** a modulation mapping from `source_index`/`source_short` to `parameter_index`/`parameter_key`. `amount` is the **raw mapping amount** in the target's modulation units — not normalized 0..1 (e.g. `3.0` for `CUTOFF` st; `0.15` for a 0..1 target). Posting the same source/target updates the existing mapping in place; `amount=0` zeroes it while keeping the mapping. Duplicate sources or ambiguous parameter keys fail closed (`409 ambiguous_source` / `ambiguous_parameter`); the bridge returns `before`/`after`/`created` (`rawAmount` + scaled `amount`) plus verified readback. `apply=false` dry run. The internal `DmQ()` parameter list can reorder after mapping changes — re-inspect before reusing an index. |
| `polygrid_inspect` | Experimental 5.2 Poly Grid module-grid reflection (`/v1/5.2/pad/grid`): compact module list (index, grid-cell x/y/w/h, intrinsic ports, params with raw/normalized/display/range) and `deviceSettings` for a regular Instrument-track device (omit `pad_key`) or a Drum Machine pad (`pad_key`). Read-only; the bridge returns `409 grid_dirty` after in-session grid mutations. |
| `polygrid_build_patch` | Declarative Poly Grid patch builder with **grid-cell** coordinates (`col`/`row` → `x = -2 + 3*col`, `y = -1 + 3*row`; auto-flow 4 columns). Spec keys: `existing` (alias→module index), `modules` (`{id, module|path, col?, row?, params?, normalized?, curve_points?}` or `{ref, params?}`), `disconnects`, `connections` (src/dst aliases + intrinsic ports, safe `replace` by default), `settings` (`voices`, `trueMono`). New modules append in order from the inspected module count (or `start_index` when dirty); returns aliases, added indices, param readbacks, and connections. |
| `polygrid_add_module` | Add one native module (`module_name` e.g. `Union`, `SVF`, `AD`, `Mixer`, `Noise`, `Velocity In`, or `module_path`) at grid cells (`col`/`row`) or raw `x`/`y`. |
| `polygrid_connect` / `polygrid_disconnect` | Wire intrinsic output→input ports; `replace=true` safely disconnects an occupied input first; disconnect one input port. |
| `polygrid_move_module` | Move a module to grid cells (`col`/`row`) or raw `x`/`y`. |
| `polygrid_set_param` / `polygrid_set_curve` / `polygrid_set_setting` | Set a module param (raw by default, `normalized=true` for 0..1), a Segments curve (`points=[{x,y,curve?}]`), or device `voices`/`trueMono`; readbacks include before/after raw and display values. |
| `analyze_clip_lengths` | Read-only reconciliation of clip length sources for a Launcher slot, unselected Arrangement clip (`track_index` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Decodes each event's `sourceFilePath` to true PCM EOF and finds the last audible 50 ms windowed-RMS frame above `silence_threshold_db` (plus `tail_margin_sec`, ignoring incomplete EOF partial frames so an EOF pop cannot mask a silent tail), projecting both through the event's `warps[{beat, seconds}]` map (or project BPM in RAW mode, clamped by `sampleStopTime`) into clip-local and Arrangement timeline beats. Returns `project_bpm`, `time_signature`, `track_end_beat`, `container` bounds, `lengths` (`container`, `model_events`, `true_decoded`, `audible`, each with effective + unclamped fields), per-event breakdown (`declaredSourceDurationSec`, `trueDecodedDurationSec`, `lastAudibleSec`, `headerDurationMismatch`), `safe_to_trim`/`unsafe_reasons` (`clip_is_looped`, `events_empty`, `missing_source_path`, `unreadable_source_path`), `recommended_trim` (`exact` and `snap_beats`-rounded-up for `audible` and `decoded_eof`, plus `overhang_beats`), `warnings` (includes `header_duration_mismatch`), and a fresh `expected_*` `guard`. Decoded stats are cached in memory by `(path, mtime, size, threshold)`. |
| `trim_arranger_clip_to_audio` | Dry-run-first overhang trim for an unlooped Arrangement clip (`track_index` + `clip_index`). Runs `analyze_clip_lengths`; fails closed with `unsafe_reasons` if `safe_to_trim=false`, and refuses cleanly with `no_overhang` when the target is `>=` the current container length (never extends). `mode="audible"` or `"decoded_eof"`; `snap_beats` rounds up to the next grid multiple (`null` for exact); `dry_run=true` default returns the before/after plan. With `dry_run=false` it calls `edit_clip_container` with `timeline_length_beats` and the fresh guard (caller `expected_*` values override) and returns verified readback, Undo note, and single-step Undo. |
| `render_audio_to_wav` | Render an Arrangement beat range to a persistent WAV by **realtime PipeWire/Pulse monitor capture**: optionally solo the target track (`track_name`/`track_index`, unmuting if muted and clearing other solos), return the transport to Arrangement playback (so a lingering Launcher scene cannot override the Arrangement), play `start_beats..end_beats` (`end_beats` inferred from `GET /v1/5.2/arranger/clips` `trackEndBeat` when omitted), capture the default sink monitor through `pw-record --target <sink> -P stream.capture.sink=true`, trim from a pre-roll mark to the exact duration, and write `PCM_24` under managed samples (or `output_path`; default `render-<UTC>.wav`). Restores all mute/solo flags and transport position in `finally`. Returns `outputFile`, `range`, `tempo`, `durationSec`, `sampleRate`, `channels`, `frames`, `peak`/`rms`, `capture` stats, and `warnings` (`target_track_soloed_for_capture`, `captured_silence`, `capture_short_padded`). **Not an offline Bitwig render**; other apps playing to the same sink contaminate the capture, and `latency_comp_ms` shifts the capture window for sample alignment. |
| `transport` | `play`, `continue`, `stop`, `togglePlay`, `undo`, `redo`, `setTempo` (20..999), `setPosition` (`beats >= 0`), `arrangerRecord` (`enabled`), `returnToArrangement` (optional track), `launchClip` (track + `slot`). Transport writes are not always undoable. |
| `list_arranger_clips` | Experimental Bitwig 5.2 only, SHA-256-gated reflection: flattened Arrangement clip list with `trackIndex`/`trackName`, `trackEndBeat` (max clip end on the track), `clipIndex`, `name` (real UI clip name via `CxV.rPn()`), `sampleName`, `sourceFilePath`, `displayName`, timeline bounds (`startBeat`/`endBeat`/`lengthBeats`), `playStartBeat`/`playStopBeat`, loop region (`loopStartBeat`/`loopEndBeat`/`loopLengthBeats`/`loopEnabled`), `eventCount`, `mode`, `tempo`, `warpPoints`, `raw`, `reverse`, and a compact `guard` object for write tools. `clip_index` is read-time only; re-query after edits that add/remove/reorder clips. Selectors: visible `track_name`/`track_index`, hidden group child `group_child_name`/`group_child_index`, or flat-bank `flat_name`/`flat_index`; optional `include_events`. Read-only. |
| `inspect_audio_events` | Experimental 5.2 reflection read for a Launcher slot, unselected Arrangement clip (`track` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Returns event details, clip-local `startBeat`/`endBeat`, `sampleName`, `sourceFilePath` (absolute on-disk source path, null if unavailable), and a compact `guard` object. Read-only. |
| `set_audio_stretch_and_tempo` | Experimental 5.2 reflection: `mode`, `tempo`, `keep_end`, and common warp flags (`preserve_formants`, `preserve_transients_mode`, `onset_threshold`); `mode` + `tempo` is atomic in one Undo step (e.g. RAW → `STRETCH_SUBBANDS_24` @ 72.5 BPM). Accepts `expected_*` guards from the read tools (missing ones are auto-filled from a prior read). `event_index`/`all_events` for multi-event clips, `allow_warp_collapse` for >2 warp markers, `dry_run=true` for read-only preview. Native single-step Undo; returns `guard`, before/after, undo, verification, and top-level `warnings`. |
| `edit_audio_event_mix_and_fades` | Experimental 5.2 reflection: `gain_db`, `transpose`, `pan`, `reverse`, `fade_in_beats`, `fade_out_beats`, fade shapes, timing, and RAW trim. Accepts `expected_*` guards; `event_index`/`all_events`; `overwrite_curves` for multi-point expression curves; `dry_run=true`. Native single-step Undo; top-level `warnings`. Stretch/tempo edits use `set_audio_stretch_and_tempo`. |
| `inspect_clip_container` | Unified clip-container read for a Launcher slot, unselected Arrangement clip (`track` + `clip_index`), or selected Arrangement clip (`arranger_selected=true`). Unselected Arrangement clips require 5.2 SHA-gated reflection; Launcher/selected targets try reflection for full bounds and fall back to the public Extension API when reflection is unavailable. Returns `clipIndex`, `clipClass`, `name`, `sampleName`, `displayName`, timeline bounds (null on public fallback), play/loop fields, audio-event summary, and a `guard` object. Read-only. |
| `edit_clip_container` | Unified clip-container write. Launcher slots and the selected Arrangement clip use the public-API endpoints when only `play_start_beat`, `play_stop_beat`, `loop_start_beat`, `loop_length_beats`, `loop_enabled`, and `name` are requested (works without the 5.2 SHA gate). Unselected Arrangement clips, `timeline_start_beat` (moves the clip), `timeline_length_beats`/`timeline_end_beat` (resize), `allow_overlap`, or full `expected_*` guards route to 5.2 reflection (single-step Undo, overlap protection). Moving/resizing across a sibling clip returns `409 clip_overlap` unless `allow_overlap=true`; `clipIndex` is refreshed after a move reorders the lane. `dry_run=true` previews. Bitwig ignores `play_stop` while `loop_enabled=true`; readback returns `verified=false` plus a warning instead of toggling loop state. `content_start_beat` (audio-event offset) remains separate in `edit_audio_event_mix_and_fades`. |

## Poly Grid module-grid reflection (5.2)

The bridge endpoint `/v1/5.2/pad/grid` targets any Poly Grid device: pass `trackIndex` + `deviceIndex`/`deviceName` for a regular Instrument track (no `padKey`; supported from bridge 1.22.0) or `trackIndex` + `padKey` + `deviceIndex` for a Drum Machine pad. Coordinates are **module-grid cells**, not pixels: the default patch's Union/ADSR/Audio Out sit at `x=-2, 1, 4`, `y=-1` with 3-cell column pitch; use `col`/`row` (`cells_to_xy(col,row)`) or `polygrid_build_patch` auto-flow rather than large x/y values, otherwise modules land far off the visible patch.

Save-safety: never `inspect` a dirty grid in the same session (the bridge fails closed with `409 grid_dirty`), never overwrite an occupied input directly (`replace=true` or `disconnect` first), and let async module loads finish before saving the Bitwig project. Module indices are append-only in add order; a patch builder should assign them deterministically from the inspected `moduleCount` (or an explicit `start_index` for already-dirty grids).

## Device tuning workflow (5.2)

- **Page discovery (no write):** `list_devices(include_parameters=true)` returns only the active
  remote-control page. To enumerate pages safely, call `set_device_param` for a device with increasing
  `page_index` and a deliberately nonmatching `param_name` (e.g. `"__page_probe__"`). The bridge selects the
  page before validating the name, so the call fails with `param_not_found` without writing, and the page
  stays selected. Then call `list_devices(include_parameters=true)` to read that page; stop when the probe
  returns `page_not_found` (`page_index` is `0..pageCount-1`). Restore the original page afterwards if needed.
- **Polymer 5.2 page map observed on track 20:** page 0 = oscillators + velocity sensitivity (`Vel Sens.`),
  page 3 = filter (`Cutoff`, `Ctf Mod`, resonance), page 4 = amp envelope, page 5 = filter envelope. Pages are
  preset/device-dependent; re-probe for other devices.
- **Snapshot before edits:** call `inspect_device_modulation` for all internal parameters (`key`, `label`,
  display `value`, `path`) plus mappings, and read each remote-control page with `list_devices`.
- **Edit parameters:** `set_device_param(value, page_index=..., param_name=...)`. `param_name` matches exact
  case-insensitively, then unique substring; duplicate names need `param_index`. Values are normalized 0..1;
  the response reports the display value and verified readback.
- **Edit/zero modulation:** `assign_device_modulation(amount=…, source_index=…, parameter_index=…)` upserts
  the mapping for that source/target pair; `amount` is raw mapping units (e.g. `3.0` for `CUTOFF`, `0.0` to
  zero a mapping while keeping it). Re-run `inspect_device_modulation` after mapping changes: the `DmQ()`
  parameter list can reorder and duplicate keys (`CUTOFF`) require a fresh `parameter_index`.
- **Voicing:** `get_device_voicing` / `set_device_voicing` cover Polymer Inspector `Voices` (UI value),
  mono/alternating mode, `Retrigger`, and note priority with verified readback.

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

## Render to WAV (realtime monitor capture)

Bitwig's public Extension API exposes no offline render/export endpoint, and the internal
offline-render classes are not reachable from extensions. `render_audio_to_wav` therefore
bounces in realtime:

1. Optionally solo the requested track (and unmute it if muted), clearing other solos.
2. Start `pw-record --target <default-sink> -P stream.capture.sink=true --rate 48000
   --channels 2 --format f32 --raw -`.
3. Return the transport to Arrangement playback (`returnToArrangement`), then seek to
   `start_beats`, wait `pre_roll_sec`, and play until the transport reaches `end_beats`
   (plus `tail_sec`). Without `returnToArrangement`, a lingering Launcher scene overrides
   the Arrangement and the capture is silent.
4. Trim from the pre-roll mark, apply `latency_comp_ms`, pad short captures, and write a
   `PCM_24` WAV atomically.
5. Restore mute/solo flags and the original transport position in `finally`. The transport
   is left in Arrangement mode.

Caveats:

- The capture is the **sink monitor**, so anything else playing to the same sink is recorded too.
  Close other players for clean bounces; soloing only isolates Bitwig tracks.
- Do not use `pw-record --target <sink>.monitor` (on this machine it silently links to the
  microphone input); `stream.capture.sink=true` is required.
- Use `SKIP_RENDER_SMOKE=1` to skip the render test in `test/smoke.py` in headless/no-audio setups.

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
from bitwig_core_mcp.device_settings import (
    assign_device_modulation,
    get_device_voicing,
    inspect_device_modulation,
    set_device_voicing,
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
