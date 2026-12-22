"""bitwig-core-mcp — Python FastMCP server for bitwig-mcp-core/v0."""

from __future__ import annotations

import json
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from . import __version__
from .bridge import BridgeError, bridge_health as _bridge_health
from . import core

mcp = FastMCP(
    "bitwig-core-mcp",
    instructions=(
        "Core MCP server for Bitwig Studio 5.2 over the local DrumsMCP bridge "
        "(default http://127.0.0.1:8182). Exposes the generic bitwig-mcp-core/v0 tool "
        "subset: capabilities, server_status, get_session, transport, list_tracks, "
        "list_scenes, launch_clip, launch_scene, read_clip, write_clip, list_devices, "
        "set_device_param, and the raw bridge_health diagnostic. Drum Machine "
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
        "resolved .bwproject path, project directory, recordings directory, and samples "
        "directory. Read-only. Path resolution searches BITWIG_MCP_PROJECTS_ROOT / "
        "DRUMSMCP_PROJECTS_ROOT, ~/Bitwig Studio/Projects, and the host's recent-project list. "
        "pathResolved=false means the project file was not found on disk."
    ),
)
def get_project() -> str:
    return _canonical_tool(core.get_project)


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
    title="List scenes (canonical)",
    description=(
        "Structured bitwig-mcp-core/v0 scene list: index, name, whether the scene has any "
        "occupied clip slots, and occupied track count."
    ),
)
def list_scenes() -> str:
    return _canonical_tool(core.list_scenes)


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
        "per track and the bridge's 64-track bank. include_parameters reads the active "
        "remote-control page (up to 8 params) and may change selected track/device/page "
        "focus; otherwise read-only."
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
        "All targets and value/expected_current are validated before writing. "
        "expected_current mismatch -> precondition_failed with no write (tolerance 1e-4). "
        "May change selected track/device/page focus; returns observed value and "
        "verification=verified when read back, otherwise acknowledged."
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
