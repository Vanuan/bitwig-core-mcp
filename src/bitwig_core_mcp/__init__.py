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
from .paths import (
    PathResolutionError,
    PathResolver,
    list_audio_files,
    list_project_audio_references,
)
from .audio_events import (
    edit_audio_event_mix_and_fades,
    edit_clip_container,
    inspect_audio_events,
    inspect_clip_container,
    list_arranger_clips,
    set_audio_stretch_and_tempo,
)
from .clip_properties import get_clip_properties, set_clip_properties
from .clip_analysis import analyze_clip_lengths, trim_arranger_clip_to_audio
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
    project_info,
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
    "PathResolutionError",
    "PathResolver",
    "CAPABILITY_TAGS",
    "bridge_base",
    "bridge_health",
    "bridge_project",
    "bridge_request",
    "bridge_track",
    "analyze_clip_lengths",
    "canonical_ok",
    "capabilities_payload",
    "format_session",
    "get_clip_properties",
    "get_project",
    "edit_audio_event_mix_and_fades",
    "edit_clip_container",
    "get_session",
    "inspect_audio_events",
    "inspect_clip_container",
    "launch_clip",
    "launch_scene",
    "list_audio_files",
    "list_arranger_clips",
    "list_devices",
    "list_project_audio_references",
    "list_scenes",
    "list_tracks",
    "project_info",
    "project_tempo",
    "read_clip",
    "resolve_track",
    "server_status",
    "set_audio_stretch_and_tempo",
    "set_clip_properties",
    "set_device_param",
    "transport",
    "trim_arranger_clip_to_audio",
    "write_clip",
]
