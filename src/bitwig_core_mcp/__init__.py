"""Reusable client and core tools for the bitwig-mcp-core/v0 profile."""

from __future__ import annotations

from .bridge import (
    BRIDGE_BASE,
    BridgeError,
    bridge_base,
    bridge_health,
    bridge_project,
    bridge_request,
    bridge_track,
    project_tempo,
    resolve_track,
)
from .core import (
    CAPABILITY_TAGS,
    canonical_ok,
    capabilities_payload,
    format_session,
    get_project,
    get_session,
    launch_clip,
    launch_scene,
    list_devices,
    list_scenes,
    list_tracks,
    read_clip,
    server_status,
    set_device_param,
    transport,
    write_clip,
)

__version__ = "1.0.0"

__all__ = [
    "BRIDGE_BASE",
    "BridgeError",
    "CAPABILITY_TAGS",
    "bridge_base",
    "bridge_health",
    "bridge_project",
    "bridge_request",
    "bridge_track",
    "canonical_ok",
    "capabilities_payload",
    "format_session",
    "get_project",
    "get_session",
    "launch_clip",
    "launch_scene",
    "list_devices",
    "list_scenes",
    "list_tracks",
    "project_tempo",
    "read_clip",
    "resolve_track",
    "server_status",
    "set_device_param",
    "transport",
    "write_clip",
]
