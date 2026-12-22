"""Reusable client and core tools for the bitwig-mcp-core/v0 profile."""

from __future__ import annotations

from .bridge import (
    BRIDGE_BASE,
    BridgeError,
    bridge_base,
    bridge_health,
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
    get_session,
    launch_clip,
    list_scenes,
    list_tracks,
    server_status,
    transport,
)

__version__ = "1.0.0"

__all__ = [
    "BRIDGE_BASE",
    "BridgeError",
    "CAPABILITY_TAGS",
    "bridge_base",
    "bridge_health",
    "bridge_request",
    "bridge_track",
    "canonical_ok",
    "capabilities_payload",
    "format_session",
    "get_session",
    "launch_clip",
    "list_scenes",
    "list_tracks",
    "project_tempo",
    "resolve_track",
    "server_status",
    "transport",
]
