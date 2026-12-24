"""bitwig-core-mcp — Python FastMCP server for bitwig-mcp-core/v0."""

from __future__ import annotations

import json
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from . import __version__
from .bridge import BridgeError, bridge_health as _bridge_health
from . import audio_events, clip_analysis, core, device_settings, render_audio
from .paths import PathResolutionError, list_project_audio_references as _list_project_audio_references

mcp = FastMCP(
    "bitwig-core-mcp",
    instructions=(
        "Core MCP server for Bitwig Studio 5.2 over the local DrumsMCP bridge "
        "(default http://127.0.0.1:8182). Exposes the generic bitwig-mcp-core/v0 tool "
        "subset: capabilities, server_status, get_session, transport, list_tracks, "
        "list_scenes, launch_clip, launch_scene, read_clip, write_clip, list_devices, "
        "set_device_param, the raw bridge_health diagnostic, and 5.2 reflection "
        "clip/audio-event tools. render_audio_to_wav captures a live Arrangement beat "
        "range through the PipeWire/Pulse default sink monitor while playing it in Bitwig "
        "(realtime, not offline render). Drum Machine "
        "kit/grid operations live in the drum-mcp server; audio DSP and vocal alignment "
        "live in dedicated DSP servers. Multiple controllers share selection, focus, "
        "undo history, and transport. Launching a clip or scene may start playback. "
        "Device-scoped reads/writes may change selected track/device/remote-control page "
        "focus; clip grid writes are not in Bitwig's Undo stack."
    ),
    log_level="WARNING",
)


def _pretty(result) -> str:
    return json.dumps(result, indent=2, default=str)


def _canonical_tool(fn, *args, **kwargs) -> str:
    """Run a canonical core wrapper and return its structured JSON result/error."""
    try:
        return _pretty(fn(*args, **kwargs))
    except BridgeError as e:
        code = e.code or ("backend_unavailable" if e.status is None else "internal_error")
        payload = core.canonical_error(str(e), code)
        raise ToolError(json.dumps(payload, indent=2))
    except Exception as e:
        payload = core.canonical_error(f"{type(e).__name__}: {e}", "internal_error")
        raise ToolError(json.dumps(payload, indent=2))


# ---------------------------------------------------------------------------
# Core tools (bitwig-mcp-core/v0)
# ---------------------------------------------------------------------------


@mcp.tool(
    title="Spec capabilities",
    description=(
        "Advertise the implemented bitwig-mcp-core/v0 capabilities. This core server "
        "implements the generic subset: health, session, transport, tracks, scenes, "
        "clip-slots, clip-notes, devices."
    ),
)
def capabilities() -> str:
    return _pretty(
        core.capabilities_payload(
            server_name="bitwig-core-mcp",
            server_version=__version__,
            profiles=[],
            extensions=[],
            capabilities=[*core.CAPABILITY_TAGS, "track-edit", "media"],
            conformance="declared",
        )
    )


@mcp.tool(
    title="Bitwig bridge health",
    description=(
        "Check the DrumsMCP Bitwig extension at 127.0.0.1:8182 (or BITWIG_MCP_BASE_URL): "
        "host/app version, API version, importer extension and transport state."
    ),
)
def bridge_health() -> str:
    try:
        return _pretty(_bridge_health())
    except Exception as e:
        raise ToolError(f"{type(e).__name__}: {e}")


@mcp.tool(
    title="Server status (canonical)",
    description=(
        "Structured bitwig-mcp-core/v0 server status: host/app version, API version, "
        "importer extension, connection state and transport state."
    ),
)
def server_status() -> str:
    return _canonical_tool(core.server_status)


@mcp.tool(
    title="Bitwig session overview",
    description=(
        "Formatted session snapshot: transport state, all tracks (with Drum Machine flag, "
        "mute/solo/volume/armed), scenes, and occupied clip slots."
    ),
)
def get_session() -> str:
    try:
        return core.get_session()
    except Exception as e:
        raise ToolError(f"{type(e).__name__}: {e}")


@mcp.tool(
    title="Current project",
    description=(
        "Return the currently opened Bitwig project: name from the host, modified flag, "
        "projectBinding (file|untitled|ambiguous|unknown), resolved .bwproject path, "
        "project directory, recordings directory, project samples directory, managed "
        "samples directory, and discovered bitwigRoots (projects/libraries/soundContent). "
        "Read-only. The live project name is read from GET /v1/project on every call; project "
        "roots are discovered from Bitwig's own prefs (with optional BITWIG_PROJECTS_ROOTS / "
        "BITWIG_PROJECT_OVERRIDE overrides). pathResolved=false means the project file was "
        "not found."
    ),
)
def get_project() -> str:
    return _canonical_tool(core.get_project)


@mcp.tool(
    title="List project audio references",
    description=(
        "Read the open project's saved .bwproject file and return audio files referenced by "
        "Arrangement/clip content that exist on disk, including external paths dragged into "
        "Bitwig. Returns short fileId handles (proj:...) usable as file_ref/wav_path by DSP "
        "tools, plus header-only soundfile.info metadata. Read-only. If the project is modified, "
        "press Ctrl+S in Bitwig so new clips are flushed to .bwproject before re-running."
    ),
)
def list_project_audio_references(
    pattern: str | None = None,
    limit: int = 200,
    include_metadata: bool = True,
) -> str:
    try:
        return _pretty(
            _list_project_audio_references(
                pattern=pattern,
                limit=limit,
                include_metadata=include_metadata,
            )
        )
    except PathResolutionError as e:
        payload = {"ok": False, "error": e.code, "message": str(e)}
        if e.details:
            payload["details"] = e.details
        raise ToolError(json.dumps(payload, indent=2))
    except Exception as e:
        payload = core.canonical_error(f"{type(e).__name__}: {e}", "internal_error")
        raise ToolError(json.dumps(payload, indent=2))


@mcp.tool(
    title="List tracks (canonical)",
    description=(
        "Structured bitwig-mcp-core/v0 track list: index, name, type, Drum Machine flag, "
        "mute, solo and normalized volume."
    ),
)
def list_tracks() -> str:
    return _canonical_tool(core.list_tracks)


@mcp.tool(
    title="Create track",
    description=(
        "Create a new track using the public Extension API. track_type is instrument, audio, "
        "or effect. position is the insertion index within that track-type list; -1 appends. "
        "Optional name renames the new track. Returns the new track index/name/type and count."
    ),
)
def create_track(
    track_type: Literal["instrument", "audio", "effect"] = "instrument",
    position: int = -1,
    name: str | None = None,
) -> str:
    return _canonical_tool(
        core.create_track,
        track_type=track_type,
        position=position,
        name=name,
    )


@mcp.tool(
    title="Duplicate track",
    description=(
        "Duplicate a track including its devices and clip slots via the public Bitwig API. "
        "Resolve by track_name or track_index. Optional expected_name guards against index drift; "
        "optional name renames the duplicate. Returns source and new track indices/names. "
        "Inserting a duplicate shifts subsequent track indices; re-query list_tracks before chaining edits."
    ),
)
def duplicate_track(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    name: str | None = None,
) -> str:
    return _canonical_tool(
        core.duplicate_track,
        track_name=track_name,
        track_index=track_index,
        expected_name=expected_name,
        name=name,
    )


@mcp.tool(
    title="Remove track",
    description=(
        "Remove a track via the public DeleteableObject API. Resolve by track_name or track_index. "
        "Optional expected_name guards against index drift. The Master track is always protected; "
        "group tracks require allow_group=true. Removing a track shifts subsequent indices; re-query "
        "list_tracks before chaining edits. Bitwig records a single Undo step."
    ),
)
def remove_track(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    allow_group: bool = False,
) -> str:
    return _canonical_tool(
        core.remove_track,
        track_name=track_name,
        track_index=track_index,
        expected_name=expected_name,
        allow_group=allow_group,
    )


@mcp.tool(
    title="Set track state",
    description=(
        "Set track mute/solo/armed flags and/or normalized volume (0..1) via the public Extension "
        "API. Resolve by track_name or track_index. Optional expected_name guards against index "
        "drift. Provide at least one of mute, solo, armed, or volume. Returns the updated track "
        "state, requested values, and verification; Bitwig may record one Undo step per changed flag."
    ),
)
def set_track_state(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    armed: bool | None = None,
    volume: float | None = None,
) -> str:
    return _canonical_tool(
        core.set_track_state,
        track_name=track_name,
        track_index=track_index,
        expected_name=expected_name,
        mute=mute,
        solo=solo,
        armed=armed,
        volume=volume,
    )


@mcp.tool(
    title="List scenes (canonical)",
    description=(
        "Structured bitwig-mcp-core/v0 scene list: index, name, whether the scene has any "
        "occupied clip slots, and occupied track count."
    ),
)
def list_scenes() -> str:
    return _canonical_tool(core.list_scenes)


@mcp.tool(
    title="List Arrangement clips (5.2 reflection)",
    description=(
        "Experimental Bitwig 5.2 only, SHA-256-gated reflection: list Arrangement clips per "
        "track. Read-only. Returns a flattened clip list with trackIndex/trackName, clipIndex, "
        "raw clip name, sampleName (source audio basename), displayName (clip name or sample "
        "fallback), startBeat/endBeat/lengthBeats, eventCount, mode, tempo, warpPoints, raw, "
        "reverse, and a compact guard object. Pass that guard back to the write tools to detect "
        "stale targets. Optional track_name/track_index filter; include_events adds full event "
        "details. clip_index is a read-time lane index only: re-query after any edit that adds, "
        "removes, or reorders clips."
    ),
)
def list_arranger_clips(
    track_name: str | None = None,
    track_index: int | None = None,
    include_events: bool = False,
) -> str:
    return _canonical_tool(
        audio_events.list_arranger_clips,
        track_name=track_name,
        track_index=track_index,
        include_events=include_events,
    )


@mcp.tool(
    title="Inspect audio events (5.2 reflection)",
    description=(
        "Experimental Bitwig 5.2 only, SHA-256-gated reflection: read audio-event details for "
        "a Launcher slot (track + slot), an unselected Arrangement clip (track + clip_index), "
        "or the currently selected Arrangement clip (arranger_selected=true). Read-only. "
        "Returns mode, tempo, timing, trim, fades, warp markers, formant/transient options, "
        "expression summaries/point counts, sampleName, and a compact guard object for write tools."
    ),
)
def inspect_audio_events(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
) -> str:
    return _canonical_tool(
        audio_events.inspect_audio_events,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
    )


@mcp.tool(
    title="Set audio stretch and tempo (5.2 reflection)",
    description=(
        "Experimental Bitwig 5.2 only, SHA-256-gated reflection: set stretch mode, native Set "
        "Event Tempo, keep_end, and common warp flags (preserve_formants, "
        "preserve_transients_mode, onset_threshold) on a Launcher slot, an unselected "
        "Arrangement clip (track + clip_index), or the selected Arrangement clip "
        "(arranger_selected=true). Pass the expected_* fields from list_arranger_clips or "
        "inspect_audio_events when targeting Arrangement clips; omitted guards fall back to an "
        "immediate pre-write read (server-side race protection only, not stale-read detection). "
        "Safety rails are never bypassed silently: multi-event clips require event_index "
        "or all_events=true, and >2 warp markers require allow_warp_collapse=true. dry_run=true "
        "maps to apply=false and returns warnings/before without writing. Native single-step "
        "Bitwig Undo; returns guard, before/after, undo, verification, and top-level warnings."
    ),
)
def set_audio_stretch_and_tempo(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    tempo: float | None = None,
    mode: str | None = None,
    keep_end: bool = True,
    preserve_formants: bool | None = None,
    preserve_transients_mode: str | None = None,
    onset_threshold: float | None = None,
    event_index: int | None = None,
    all_events: bool = False,
    allow_warp_collapse: bool = False,
    dry_run: bool = False,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> str:
    return _canonical_tool(
        audio_events.set_audio_stretch_and_tempo,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
        tempo=tempo,
        mode=mode,
        keep_end=keep_end,
        preserve_formants=preserve_formants,
        preserve_transients_mode=preserve_transients_mode,
        onset_threshold=onset_threshold,
        event_index=event_index,
        all_events=all_events,
        allow_warp_collapse=allow_warp_collapse,
        dry_run=dry_run,
        expected_clip_name=expected_clip_name,
        expected_sample_name=expected_sample_name,
        expected_start_beat=expected_start_beat,
        expected_length_beats=expected_length_beats,
        expected_bpm=expected_bpm,
        expected_mode=expected_mode,
        expected_warp_points=expected_warp_points,
        expected_event_count=expected_event_count,
    )


@mcp.tool(
    title="Edit audio event mix and fades (5.2 reflection)",
    description=(
        "Experimental Bitwig 5.2 only, SHA-256-gated reflection: edit focused mix/fade/timing "
        "fields (gain_db, transpose, pan, reverse, fade_in_beats, fade_out_beats, "
        "fade_in_shape, fade_out_shape, start_beat, length_beats, content_start_beat, "
        "sample_stop_time, sample_stop_fade_time) on a Launcher slot, an unselected Arrangement "
        "clip (track + clip_index), or the selected Arrangement clip. Pass the expected_* "
        "fields from list_arranger_clips or inspect_audio_events when targeting Arrangement "
        "clips; omitted guards fall back to an immediate pre-write read (server-side race "
        "protection only). Multi-event clips require event_index or all_events=true; existing "
        "multi-point expression curves require overwrite_curves=true. dry_run=true returns "
        "warnings/before without writing. Native single-step Undo; top-level warnings are always "
        "returned (e.g. field_inactive_in_mode). Stretch/tempo edits use set_audio_stretch_and_tempo."
    ),
)
def edit_audio_event_mix_and_fades(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    event_index: int | None = None,
    all_events: bool = False,
    gain_db: float | None = None,
    transpose: float | None = None,
    pan: float | None = None,
    reverse: bool | None = None,
    fade_in_beats: float | None = None,
    fade_out_beats: float | None = None,
    fade_in_shape: str | None = None,
    fade_out_shape: str | None = None,
    start_beat: float | None = None,
    length_beats: float | None = None,
    content_start_beat: float | None = None,
    sample_stop_time: float | None = None,
    sample_stop_fade_time: float | None = None,
    overwrite_curves: bool = False,
    dry_run: bool = False,
    label: str | None = None,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> str:
    return _canonical_tool(
        audio_events.edit_audio_event_mix_and_fades,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
        event_index=event_index,
        all_events=all_events,
        gain_db=gain_db,
        transpose=transpose,
        pan=pan,
        reverse=reverse,
        fade_in_beats=fade_in_beats,
        fade_out_beats=fade_out_beats,
        fade_in_shape=fade_in_shape,
        fade_out_shape=fade_out_shape,
        start_beat=start_beat,
        length_beats=length_beats,
        content_start_beat=content_start_beat,
        sample_stop_time=sample_stop_time,
        sample_stop_fade_time=sample_stop_fade_time,
        overwrite_curves=overwrite_curves,
        dry_run=dry_run,
        label=label,
        expected_clip_name=expected_clip_name,
        expected_sample_name=expected_sample_name,
        expected_start_beat=expected_start_beat,
        expected_length_beats=expected_length_beats,
        expected_bpm=expected_bpm,
        expected_mode=expected_mode,
        expected_warp_points=expected_warp_points,
        expected_event_count=expected_event_count,
    )


@mcp.tool(
    title="Launch clip (canonical)",
    description=(
        "Launch a Clip Launcher slot on a resolved track. This may start transport playback; "
        "returns the launched state and settled transport state."
    ),
)
def launch_clip(
    slot: int,
    track_name: str | None = None,
    track_index: int | None = None,
) -> str:
    return _canonical_tool(
        core.launch_clip,
        slot=slot,
        track_name=track_name,
        track_index=track_index,
    )


@mcp.tool(
    title="Launch scene (canonical)",
    description=(
        "Launch a scene by scene_index or scene_name. If both are supplied they must "
        "resolve to the same scene. Launching a scene may start transport playback and "
        "affects every track in the scene; empty scenes are valid. Returns the resolved "
        "scene and settled transport state."
    ),
)
def launch_scene(
    scene_index: int | None = None,
    scene_name: str | None = None,
) -> str:
    return _canonical_tool(
        core.launch_scene,
        scene_index=scene_index,
        scene_name=scene_name,
    )


@mcp.tool(
    title="Read clip notes (canonical)",
    description=(
        "Read a Clip Launcher slot's metadata and MIDI notes. Read-only; may change "
        "track/clip selection and cursor focus. Empty slots return occupied=false, "
        "contentType='unknown', clip=null, notes=[]. Note starts are read on a "
        "step_size grid (default 0.0625 beats; max 1024 scanned steps) and returned in "
        "quarter-note beats. Audio clips return metadata with notes=[]."
    ),
)
def read_clip(
    slot: int,
    track_name: str | None = None,
    track_index: int | None = None,
    include_notes: bool = True,
    key_min: int | None = None,
    key_max: int | None = None,
    step_size: float = 0.0625,
) -> str:
    return _canonical_tool(
        core.read_clip,
        slot=slot,
        track_name=track_name,
        track_index=track_index,
        include_notes=include_notes,
        key_min=key_min,
        key_max=key_max,
        step_size=step_size,
    )


@mcp.tool(
    title="Write clip notes (canonical)",
    description=(
        "Write MIDI notes into a Clip Launcher slot, creating the clip if empty. Provides "
        "notes (pitch 0..127, startBeats>=0, durationBeats>0, velocity 1..127 or normalized "
        "0..1, optional channel 0..15). overwrite defaults to false: an occupied slot returns "
        "slot_occupied without mutation. mode replace clears existing notes; merge adds notes "
        "to the existing clip. Validates the full batch before writing; duplicate "
        "pitch/start/channel notes are rejected. noteCount is notes written in this call. "
        "Starts are quantized to a fine bridge step grid (1/256 beat when the clip fits); "
        "grid writes are NOT in Bitwig's Undo stack."
    ),
)
def write_clip(
    slot: int,
    notes: list[dict],
    track_name: str | None = None,
    track_index: int | None = None,
    overwrite: bool = False,
    mode: Literal["replace", "merge"] = "replace",
    name: str | None = None,
    length_beats: float | None = None,
) -> str:
    return _canonical_tool(
        core.write_clip,
        slot=slot,
        notes=notes,
        track_name=track_name,
        track_index=track_index,
        overwrite=overwrite,
        mode=mode,
        name=name,
        length_beats=length_beats,
    )


@mcp.tool(
    title="List devices (canonical)",
    description=(
        "List devices on a resolved track, or on the selected track when no selector is "
        "given (no selected track -> precondition_failed). Bounded to the first 8 devices "
        "per track and the bridge's 64-track bank. include_parameters reads only the active "
        "remote-control page (up to 8 params) and may change selected track/device/page "
        "focus; otherwise read-only. To discover other pages, call set_device_param with a "
        "page_index and a deliberately nonmatching param_name (no write, page stays selected), "
        "then list again."
    ),
)
def list_devices(
    track_name: str | None = None,
    track_index: int | None = None,
    include_parameters: bool = False,
) -> str:
    return _canonical_tool(
        core.list_devices,
        track_name=track_name,
        track_index=track_index,
        include_parameters=include_parameters,
    )


@mcp.tool(
    title="Set device parameter (canonical)",
    description=(
        "Set one device parameter by normalized value 0..1. Resolves track (or selected "
        "track), device by device_index/device_name (omitted -> first instrument/device "
        "on the resolved track; precondition_failed when absent), and parameter by "
        "param_index/param_name on the active remote-control page (optional page_index). "
        "page_index is applied before parameter lookup: a nonmatching param_name selects "
        "the page and fails with param_not_found without writing, which enables safe page "
        "discovery with list_devices(include_parameters=true). param_name matches exact "
        "case-insensitive then unique substring (ambiguous_param on ties). "
        "expected_current mismatch -> precondition_failed with no write (tolerance 1e-4). "
        "May change selected track/device/page focus; returns observed value, displayed, "
        "pageIndex and verification=verified when read back, otherwise acknowledged."
    ),
)
def set_device_param(
    value: float,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
    param_index: int | None = None,
    param_name: str | None = None,
    page_index: int | None = None,
    expected_current: float | None = None,
) -> str:
    return _canonical_tool(
        core.set_device_param,
        value=value,
        track_name=track_name,
        track_index=track_index,
        device_index=device_index,
        device_name=device_name,
        param_index=param_index,
        param_name=param_name,
        page_index=page_index,
        expected_current=expected_current,
    )


@mcp.tool(
    title="Get device voicing",
    description=(
        "Read Bitwig 5.2 device voicing settings not exposed by the public Controller "
        "API (e.g. Polymer Inspector): user-visible voices, desiredVoices, "
        "softVoiceLimit, rawVoices, voiceMode (Wyl), retrigger (BwI), notePriority "
        "(UmB), noteSource, triggerMode, and secondary counters. Read-only."
    ),
)
def get_device_voicing(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
) -> str:
    return _canonical_tool(
        device_settings.get_device_voicing,
        track_name=track_name,
        track_index=track_index,
        device_index=device_index,
        device_name=device_name,
    )


@mcp.tool(
    title="Set device voicing",
    description=(
        "Set Bitwig 5.2 device voicing settings and verify readback. `voices` is the "
        "Inspector Voices value (1..64; 1 = mono). `voice_mode` accepts Wyl enum names "
        "(ALTERNATING_VOICES, TRUE_MONO). `retrigger` accepts BwI names (NEVER, "
        "ON_NOTE_ON, ALWAYS). `note_priority` accepts UmB names (e.g. LAST). "
        "apply=false performs a dry run without mutation. Reflection-gated to 5.2."
    ),
)
def set_device_voicing(
    voices: int | None = None,
    voice_mode: str | None = None,
    retrigger: str | None = None,
    note_priority: str | None = None,
    apply: bool = True,
    label: str | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
) -> str:
    return _canonical_tool(
        device_settings.set_device_voicing,
        voices=voices,
        voice_mode=voice_mode,
        retrigger=retrigger,
        note_priority=note_priority,
        apply=apply,
        label=label,
        track_name=track_name,
        track_index=track_index,
        device_index=device_index,
        device_name=device_name,
    )


@mcp.tool(
    title="Inspect device modulation",
    description=(
        "List modulation sources and mappings on a Bitwig 5.2 device target (mappings "
        "include rawAmount and parameter-scaled amount), plus optionally the internal "
        "parameter table (index, key, label, display value, path). Use it as a state "
        "snapshot and to discover source indexes (e.g. multiple VELOCITY expressions) and "
        "parameter indexes/paths for duplicate keys such as CUTOFF. Read-only."
    ),
)
def inspect_device_modulation(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
    param_filter: str | None = None,
    include_parameters: bool = True,
) -> str:
    return _canonical_tool(
        device_settings.inspect_device_modulation,
        track_name=track_name,
        track_index=track_index,
        device_index=device_index,
        device_name=device_name,
        param_filter=param_filter,
        include_parameters=include_parameters,
    )


@mcp.tool(
    title="Assign device modulation",
    description=(
        "Create or update a modulation mapping from a source (source_index or source_short) "
        "to a device parameter (parameter_index or parameter_key). amount is the raw "
        "mapping amount in the target's modulation units, not a normalized 0..1 value "
        "(e.g. 3.0 for CUTOFF in semitones; 0.15 for a 0..1 target). Posting the same "
        "source/target updates the existing mapping in place; amount=0 zeroes the mapping "
        "while keeping it. Duplicate sources or ambiguous keys fail closed; resolve them "
        "with inspect_device_modulation. Pass apply=false for a dry run. Returns "
        "before/after/created (rawAmount + scaled amount) and verified readback. "
        "Reflection-gated to 5.2."
    ),
)
def assign_device_modulation(
    amount: float,
    source_index: int | None = None,
    source_short: str | None = None,
    parameter_key: str | None = None,
    parameter_index: int | None = None,
    apply: bool = True,
    transfer: str | None = None,
    label: str | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
) -> str:
    return _canonical_tool(
        device_settings.assign_device_modulation,
        amount=amount,
        source_index=source_index,
        source_short=source_short,
        parameter_key=parameter_key,
        parameter_index=parameter_index,
        apply=apply,
        transfer=transfer,
        label=label,
        track_name=track_name,
        track_index=track_index,
        device_index=device_index,
        device_name=device_name,
    )


@mcp.tool(
    title="Inspect clip container",
    description=(
        "Inspect a clip container for a Launcher slot (track + slot), an unselected "
        "Arrangement clip (track + clip_index), or the selected Arrangement clip "
        "(arranger_selected=true). Unselected Arrangement clips use Bitwig 5.2 SHA-gated "
        "reflection; Launcher and selected-Arrangement targets try reflection for full "
        "bounds and fall back to the public Extension API if reflection is unavailable. "
        "Returns clipIndex, clipClass, name, sampleName, displayName, startBeat/endBeat/"
        "lengthBeats (timeline bounds; null on public fallback), playStartBeat/"
        "playStopBeat, loopStartBeat/loopEndBeat/loopLengthBeats, loopEnabled, audio event "
        "summary, and a guard object for edit_clip_container. Read-only."
    ),
)
def inspect_clip_container(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
) -> str:
    return _canonical_tool(
        audio_events.inspect_clip_container,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
    )


@mcp.tool(
    title="Edit clip container",
    description=(
        "Edit Arrangement/Launcher clip-container fields. Routes automatically: Launcher "
        "and selected-Arrangement targets use the public Extension API when only play/loop/"
        "name fields are requested (works across Bitwig upgrades), while unselected "
        "Arrangement clips, timeline move/resize fields, overlap override, or full "
        "audio-event guards use Bitwig 5.2 SHA-gated reflection (single Undo step). "
        "timeline_start_beat MOVES the Arrangement clip on the timeline; "
        "timeline_length_beats / timeline_end_beat RESIZE it; play_start_beat / "
        "play_stop_beat set the playback region (Bitwig couples playStop to loopEnd "
        "while loopEnabled=true; the readback returns verified=false plus a warning—do "
        "not retry unless setting loop_enabled=false); "
        "loop_start_beat / loop_length_beats / loop_enabled set looping; name renames the "
        "clip. Audio-event content_start_beat is separate (edit_audio_event_mix_and_fades). "
        "Moving/resizing across a sibling clip on the same lane returns 409 clip_overlap "
        "unless allow_overlap=true. Pass expected_* fields from list_arranger_clips or "
        "inspect_clip_container when targeting Arrangement clips. After a move that reorders "
        "the lane, clipIndex is refreshed in the response; re-list before chaining edits. "
        "dry_run=true previews without writing. Verified readback and top-level warnings."
    ),
)
def edit_clip_container(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    timeline_start_beat: float | None = None,
    timeline_length_beats: float | None = None,
    timeline_end_beat: float | None = None,
    play_start_beat: float | None = None,
    play_stop_beat: float | None = None,
    loop_start_beat: float | None = None,
    loop_length_beats: float | None = None,
    loop_enabled: bool | None = None,
    name: str | None = None,
    allow_overlap: bool = False,
    dry_run: bool = False,
    label: str | None = None,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> str:
    return _canonical_tool(
        audio_events.edit_clip_container,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
        timeline_start_beat=timeline_start_beat,
        timeline_length_beats=timeline_length_beats,
        timeline_end_beat=timeline_end_beat,
        play_start_beat=play_start_beat,
        play_stop_beat=play_stop_beat,
        loop_start_beat=loop_start_beat,
        loop_length_beats=loop_length_beats,
        loop_enabled=loop_enabled,
        name=name,
        allow_overlap=allow_overlap,
        dry_run=dry_run,
        label=label,
        expected_clip_name=expected_clip_name,
        expected_sample_name=expected_sample_name,
        expected_start_beat=expected_start_beat,
        expected_length_beats=expected_length_beats,
        expected_bpm=expected_bpm,
        expected_mode=expected_mode,
        expected_warp_points=expected_warp_points,
        expected_event_count=expected_event_count,
    )


@mcp.tool(
    title="Analyze clip lengths",
    description=(
        "Read-only reconciliation of clip length sources for a Launcher slot, unselected "
        "Arrangement clip (track_index + clip_index), or selected Arrangement clip "
        "(arranger_selected=true). Decodes each event's sourceFilePath to true PCM EOF and "
        "scans for the last audible sample above silence_threshold_db (with tail_margin_sec), "
        "projecting both through the event's warp map (or project BPM in RAW mode) into clip-local "
        "and Arrangement timeline beats. Returns project_bpm, track_end_beat, container bounds, "
        "lengths (container, model_events, true_decoded, audible), per-event breakdown, "
        "safe_to_trim/unsafe_reasons (False for loop_enabled, missing/unreadable source, or empty "
        "events), recommended_trim exact and snap_beats-rounded-up values for audible and "
        "decoded_eof, warnings (including header_duration_mismatch), and a fresh expected_* guard. "
        "snap_beats=4.0 snaps recommendations up to the next 4/4 bar; null for exact. Does not mutate Bitwig. "
        "For unselected Arrangement clips this requires the 5.2 SHA-gated reflection layer."
    ),
)
def analyze_clip_lengths(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    silence_threshold_db: float = -60.0,
    tail_margin_sec: float = 0.25,
    snap_beats: float | None = 4.0,
) -> str:
    return _canonical_tool(
        clip_analysis.analyze_clip_lengths,
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
        silence_threshold_db=silence_threshold_db,
        tail_margin_sec=tail_margin_sec,
        snap_beats=snap_beats,
    )


@mcp.tool(
    title="Trim Arrangement clip to audio (dry-run first)",
    description=(
        "Safe, dry-run-first overhang trim for an unlooped Arrangement clip (track_index + "
        "clip_index). Runs analyze_clip_lengths, then fails closed without mutation if "
        "safe_to_trim is false (returns unsafe_reasons such as clip_is_looped) or if the "
        "recommended target is >= the current container length (returns reason no_overhang; "
        "never extends a clip). mode='audible' (default) or 'decoded_eof'; snap_beats rounds "
        "up to the next grid multiple (null for exact). dry_run defaults to true and returns "
        "the before/after plan (current_length_beats, target_length_beats, trimmed_beats, "
        "warnings, guard). With dry_run=false it calls edit_clip_container with "
        "timeline_length_beats and the fresh guard (optional expected_* parameters override it), "
        "returning the verified readback and single-step Bitwig Undo note."
    ),
)
def trim_arranger_clip_to_audio(
    track_index: int,
    clip_index: int,
    mode: Literal["audible", "decoded_eof"] = "audible",
    silence_threshold_db: float = -60.0,
    tail_margin_sec: float = 0.25,
    snap_beats: float | None = 4.0,
    dry_run: bool = True,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> str:
    return _canonical_tool(
        clip_analysis.trim_arranger_clip_to_audio,
        track_index=track_index,
        clip_index=clip_index,
        mode=mode,
        silence_threshold_db=silence_threshold_db,
        tail_margin_sec=tail_margin_sec,
        snap_beats=snap_beats,
        dry_run=dry_run,
        expected_clip_name=expected_clip_name,
        expected_sample_name=expected_sample_name,
        expected_start_beat=expected_start_beat,
        expected_length_beats=expected_length_beats,
        expected_bpm=expected_bpm,
        expected_mode=expected_mode,
        expected_warp_points=expected_warp_points,
        expected_event_count=expected_event_count,
    )


@mcp.tool(
    title="Render Arrangement range to WAV",
    description=(
        "Render an Arrangement beat range to a persistent WAV using realtime PipeWire/Pulse "
        "monitor capture. If track_name/track_index is supplied, that track is temporarily soloed "
        "(and unmuted if muted), other solo flags are cleared, then all mute/solo and transport "
        "state are restored in finally. With no track selector the current master/solo/mute mix is "
        "captured. Plays start_beats..end_beats (end_beats is inferred from Arrangement track ends "
        "when omitted), trims to the exact duration, writes PCM_24 WAV under managed samples or "
        "output_path, and returns outputFile, range, tempo, capture stats, peak/rms, warnings. "
        "Realtime capture cannot isolate other applications playing to the same sink; use "
        "latency_comp_ms to shift the capture window for sample alignment."
    ),
)
def render_audio_to_wav(
    output_path: str | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    start_beats: float = 0.0,
    end_beats: float | None = None,
    sample_rate: int = 48000,
    channels: int = 2,
    overwrite: bool = False,
    pre_roll_sec: float = 0.3,
    tail_sec: float = 0.4,
    latency_comp_ms: float = 0.0,
    timeout_sec: float | None = None,
    audio_source: str | None = None,
) -> str:
    return _canonical_tool(
        render_audio.render_audio_to_wav,
        output_path=output_path,
        track_name=track_name,
        track_index=track_index,
        start_beats=start_beats,
        end_beats=end_beats,
        sample_rate=sample_rate,
        channels=channels,
        overwrite=overwrite,
        pre_roll_sec=pre_roll_sec,
        tail_sec=tail_sec,
        latency_comp_ms=latency_comp_ms,
        timeout_sec=timeout_sec,
        audio_source=audio_source,
    )


@mcp.tool(
    title="Transport controls",
    description=(
        "Control Bitwig playback and app-level undo/redo: play, continue, stop, togglePlay, "
        "undo, redo, setTempo (20..999), setPosition (beats >= 0), arrangerRecord "
        "(enabled bool), returnToArrangement (optional track; global otherwise), and "
        "launchClip (track + slot). Transport writes are not always undoable."
    ),
)
def transport(
    action: Literal[
        "play",
        "continue",
        "stop",
        "togglePlay",
        "undo",
        "redo",
        "setTempo",
        "setPosition",
        "arrangerRecord",
        "returnToArrangement",
        "launchClip",
    ],
    tempo: float | None = None,
    beats: float | None = None,
    enabled: bool | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
) -> str:
    try:
        return _pretty(
            core.transport(
                action=action,
                tempo=tempo,
                beats=beats,
                enabled=enabled,
                track_name=track_name,
                track_index=track_index,
                slot=slot,
            )
        )
    except Exception as e:
        raise ToolError(f"{type(e).__name__}: {e}")
