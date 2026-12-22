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
        "list_scenes, launch_clip, and the raw bridge_health diagnostic. Drum Machine "
        "kit/grid operations live in the drum-mcp server; audio DSP and vocal alignment "
        "live in dedicated DSP servers. Multiple controllers share selection, focus, "
        "undo history, and transport. Launching a clip may start playback."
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
        "implements the generic subset: health, session, transport, tracks, clip-slots."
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
        "occupied clip slots, and occupied track count. Read-only: launch_scene is not "
        "exposed by the frozen v1 bridge."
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
