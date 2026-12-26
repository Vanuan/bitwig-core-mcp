"""Generic bitwig-mcp-core/v0 operations.

These wrap the frozen bridge v1 API with the shared canonical envelope. They do
not include drum-kit, clip-grid, snapshot, DSP, or async-job semantics.
"""

from __future__ import annotations

import math

from . import paths
from .bridge import BridgeError, DEFAULT_TRACK, bridge_request, resolve_track

SPEC_VERSION = "bitwig-mcp-core/v0"
CAPABILITY_TAGS = [
    "health",
    "session",
    "transport",
    "tracks",
    "scenes",
    "clip-slots",
    "clip-notes",
    "devices",
]


def canonical_ok(data: dict, verification: str = "verified") -> dict:
    return {
        "ok": True,
        "backend": "bitwig",
        "verification": verification,
        "data": data,
    }


def canonical_error(message: str, code: str = "internal_error") -> dict:
    return {
        "ok": False,
        "backend": "bitwig",
        "error": code,
        "message": message,
    }


def capabilities_payload(
    server_name: str = "bitwig-core-mcp",
    server_version: str = "1.0.0",
    *,
    profiles: list[str] | None = None,
    extensions: list[str] | None = None,
    capabilities: list[str] | None = None,
    conformance: str = "declared",
) -> dict:
    return {
        "ok": True,
        "backend": "bitwig",
        "verification": "verified",
        "data": {
            "spec": SPEC_VERSION,
            "server": {"name": server_name, "version": server_version},
            "backend": "bitwig",
            "capabilities": list(CAPABILITY_TAGS if capabilities is None else capabilities),
            "profiles": list(profiles or []),
            "extensions": list(extensions or []),
            "conformance": conformance,
        },
    }


def format_session(session: dict) -> str:
    t = session.get("transport", {})
    lines = [
        f"Transport: {'playing' if t.get('playing') else 'stopped'} | "
        f"tempo {t.get('tempoDisplayed') or str(t.get('tempo')) + ' BPM'} | "
        f"{t.get('timeSignature', '?')}",
        "",
        "Tracks:",
    ]
    for tr in session.get("tracks", []):
        flags = [("DRUMS" if tr.get("hasDrumPads") else tr.get("type", ""))]
        if tr.get("mute"):
            flags.append("muted")
        if tr.get("solo"):
            flags.append("solo")
        if tr.get("armed"):
            flags.append("armed")
        group = ""
        if tr.get("parentGroupIndex") is not None:
            group = f" [in group [{tr['parentGroupIndex']}] {tr.get('parentGroupName') or ''}]".rstrip()
        lines.append(
            f"  [{tr['index']}] {tr['name']} ({', '.join(f for f in flags if f)}) "
            f"vol={float(tr.get('volume', 0)):.3f} pan={tr.get('panDisplayed') or tr.get('pan', 0)}{group}"
        )
    scenes = session.get("scenes", [])
    if scenes:
        lines.append("")
        lines.append("Scenes: " + ", ".join(f"{s['index']}:{s.get('name') or '(unnamed)'}" for s in scenes))
    occupied = session.get("occupiedSlots", [])
    lines.append("")
    if occupied:
        lines.append("Occupied clip slots:")
        for s in occupied:
            state = ", ".join(x for x in ("playing" if s.get("playing") else "", "queued" if s.get("queued") else "") if x)
            lines.append(
                f"  track [{s['trackIndex']}] \"{s['trackName']}\" slot {s['slot']}: "
                f"\"{s.get('name') or '(unnamed)'}\"" + (f" [{state}]" if state else "")
            )
    else:
        lines.append("Occupied clip slots: none")
    return "\n".join(lines)


def server_status() -> dict:
    """Canonical structured health/status wrapper for bitwig-mcp-core/v0."""
    health = bridge_request("GET", "/v1/health", timeout=10)
    data = dict(health)
    data.pop("ok", None)
    data["connected"] = True
    return canonical_ok(data)


def project_info(base_url: str | None = None) -> dict:
    """Current opened Bitwig project name and resolved paths (unwrapped data).

    The live project name is read from ``GET /v1/project`` on every call; a cached
    ``.bwproject`` match is reused only while that name is unchanged.
    """
    return paths.project_info(base_url=base_url)


def get_project(base_url: str | None = None) -> dict:
    """Current opened Bitwig project and resolved project paths (read-only)."""
    data = project_info(base_url=base_url)
    if data.get("projectBinding") == "ambiguous":
        candidates = data.get("candidates", [])
        err = canonical_error(
            f"Project '{data.get('name')}' is ambiguous: multiple .bwproject files match "
            f"({', '.join(candidates)}). Remove the duplicate or set BITWIG_PROJECT_OVERRIDE.",
            "ambiguous_project",
        )
        err["candidates"] = candidates
        err["data"] = data
        return err
    verification = (
        "verified"
        if data.get("pathResolved")
        else ("acknowledged" if data.get("name") else "unknown")
    )
    return canonical_ok(data, verification=verification)


def get_session() -> str:
    return format_session(bridge_request("GET", "/v1/session", timeout=15))


def list_tracks() -> dict:
    """Canonical structured track list for bitwig-mcp-core/v0."""
    session = bridge_request("GET", "/v1/session", timeout=15)
    tracks = []
    for tr in session.get("tracks", []):
        tracks.append(
            {
                "index": tr.get("index"),
                "name": tr.get("name"),
                "type": tr.get("type"),
                "hasDrumPads": bool(tr.get("hasDrumPads")),
                "mute": bool(tr.get("mute")),
                "solo": bool(tr.get("solo")),
                "volume": tr.get("volume"),
                "volumeDisplayed": tr.get("volumeDisplayed"),
                "pan": tr.get("pan"),
                "panDisplayed": tr.get("panDisplayed"),
                "parentGroupIndex": tr.get("parentGroupIndex"),
                "parentGroupName": tr.get("parentGroupName"),
            }
        )
    return canonical_ok({"tracks": tracks, "count": len(tracks)})


def _validate_track_selector(track_name, track_index, *, required: bool = True) -> None:
    if track_index is not None:
        if isinstance(track_index, bool) or not isinstance(track_index, int) or track_index < 0:
            raise BridgeError("track_index must be a non-negative integer", 400, "bad_request")
    if track_name is not None and not isinstance(track_name, str):
        raise BridgeError("track_name must be a string", 400, "bad_request")
    if required and track_index is None and (track_name is None or not track_name.strip()):
        raise BridgeError("track_name or track_index is required", 400, "bad_request")


def create_track(
    track_type: str = "instrument",
    position: int = -1,
    name: str | None = None,
) -> dict:
    """Create a new track at position (-1 appends) using the public Extension API."""
    tt = (track_type or "instrument").strip().lower()
    if tt not in ("instrument", "audio", "effect"):
        raise BridgeError('track_type must be "instrument", "audio", or "effect"', 400, "bad_request")
    if isinstance(position, bool) or not isinstance(position, int) or position < -1:
        raise BridgeError("position must be an integer >= -1 (-1 appends)", 400, "bad_request")
    if name is not None and not isinstance(name, str):
        raise BridgeError("name must be a string", 400, "bad_request")
    body: dict = {"type": tt, "position": int(position)}
    if name is not None and name.strip():
        body["name"] = name.strip()
    res = bridge_request("POST", "/v1/track/create", body=body, timeout=30)
    track = res.get("track") or {
        "index": res.get("trackIndex"),
        "name": res.get("trackName", ""),
        "type": res.get("trackType", ""),
        "hasDrumPads": bool(res.get("hasDrumPads")),
    }
    return canonical_ok(
        {
            "track": track,
            "trackCountBefore": res.get("trackCountBefore"),
            "trackCountAfter": res.get("trackCountAfter"),
            "nameApplied": bool(res.get("nameApplied", True)),
            "undoLabel": res.get("undoLabel"),
        },
        verification="verified" if track.get("index") is not None else "acknowledged",
    )


def duplicate_track(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    name: str | None = None,
) -> dict:
    """Duplicate a track (including its devices and clip slots) via the public API."""
    _validate_track_selector(track_name, track_index)
    if expected_name is not None and not isinstance(expected_name, str):
        raise BridgeError("expected_name must be a string", 400, "bad_request")
    if name is not None and not isinstance(name, str):
        raise BridgeError("name must be a string", 400, "bad_request")
    body: dict = {}
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        body["trackName"] = track_name.strip()
    if expected_name is not None:
        body["expectedName"] = expected_name
    if name is not None and name.strip():
        body["name"] = name.strip()
    res = bridge_request("POST", "/v1/track/duplicate", body=body, timeout=30)
    source = res.get("source") or {
        "index": res.get("sourceTrackIndex"),
        "name": res.get("sourceTrackName", ""),
    }
    track = res.get("track") or {
        "index": res.get("newTrackIndex"),
        "name": res.get("newTrackName", ""),
        "type": res.get("newTrackType", ""),
        "hasDrumPads": bool(res.get("newTrackHasDrumPads")),
    }
    return canonical_ok(
        {
            "source": source,
            "track": track,
            "trackCountBefore": res.get("trackCountBefore"),
            "trackCountAfter": res.get("trackCountAfter"),
            "nameApplied": bool(res.get("nameApplied", True)),
            "undoLabel": res.get("undoLabel"),
        },
        verification="verified" if track.get("index") is not None else "acknowledged",
    )


def remove_track(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    allow_group: bool = False,
) -> dict:
    """Remove a track via the public DeleteableObject API (Master is protected)."""
    _validate_track_selector(track_name, track_index)
    if expected_name is not None and not isinstance(expected_name, str):
        raise BridgeError("expected_name must be a string", 400, "bad_request")
    if not isinstance(allow_group, bool):
        raise BridgeError("allow_group must be a boolean", 400, "bad_request")
    body: dict = {}
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        body["trackName"] = track_name.strip()
    if expected_name is not None:
        body["expectedName"] = expected_name
    if allow_group:
        body["allowGroup"] = True
    res = bridge_request("POST", "/v1/track/delete", body=body, timeout=30)
    deleted = res.get("deleted") or {
        "index": res.get("deletedTrackIndex"),
        "name": res.get("deletedTrackName", ""),
        "type": res.get("deletedTrackType", ""),
    }
    return canonical_ok(
        {
            "deleted": deleted,
            "trackCountBefore": res.get("trackCountBefore"),
            "trackCountAfter": res.get("trackCountAfter"),
            "undoLabel": res.get("undoLabel"),
        },
        verification="verified" if deleted.get("index") is not None else "acknowledged",
    )


def get_track_state(
    track_name: str | None = None,
    track_index: int | None = None,
) -> dict:
    """Read one track's state (mute/solo/armed/volume/pan/group) via GET /v1/track/state."""
    _validate_track_selector(track_name, track_index)
    query: dict = {}
    if track_index is not None:
        query["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        query["trackName"] = track_name.strip()
    res = bridge_request("GET", "/v1/track/state", query=query, timeout=15)
    track = res.get("track") or {
        "index": res.get("trackIndex"),
        "name": res.get("trackName", ""),
    }
    return canonical_ok(
        {"trackIndex": res.get("trackIndex"), "trackName": res.get("trackName"), "track": track}
    )


def set_track_state(
    track_name: str | None = None,
    track_index: int | None = None,
    expected_name: str | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    armed: bool | None = None,
    volume: float | None = None,
    pan: float | None = None,
) -> dict:
    """Set track mute/solo/armed flags and/or normalized volume/pan via the public API."""
    _validate_track_selector(track_name, track_index)
    if expected_name is not None and not isinstance(expected_name, str):
        raise BridgeError("expected_name must be a string", 400, "bad_request")
    for label, value in (("mute", mute), ("solo", solo), ("armed", armed)):
        if value is not None and not isinstance(value, bool):
            raise BridgeError(f"{label} must be a boolean", 400, "bad_request")
    if volume is not None:
        if (
            isinstance(volume, bool)
            or not isinstance(volume, (int, float))
            or not math.isfinite(volume)
            or not (0.0 <= float(volume) <= 1.0)
        ):
            raise BridgeError("volume must be a normalized number 0..1", 400, "bad_request")
    if pan is not None:
        if (
            isinstance(pan, bool)
            or not isinstance(pan, (int, float))
            or not math.isfinite(pan)
            or not (-1.0 <= float(pan) <= 1.0)
        ):
            raise BridgeError("pan must be a number -1..1 (0 = center)", 400, "bad_request")
    if mute is None and solo is None and armed is None and volume is None and pan is None:
        raise BridgeError(
            "provide at least one of mute, solo, armed, volume, or pan", 400, "bad_request"
        )
    body: dict = {}
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        body["trackName"] = track_name.strip()
    if expected_name is not None:
        body["expectedName"] = expected_name
    if mute is not None:
        body["mute"] = bool(mute)
    if solo is not None:
        body["solo"] = bool(solo)
    if armed is not None:
        body["armed"] = bool(armed)
    if volume is not None:
        body["volume"] = float(volume)
    if pan is not None:
        body["pan"] = float(pan)
    res = bridge_request("POST", "/v1/track/state", body=body, timeout=30)
    track = res.get("track") or {
        "index": res.get("trackIndex"),
        "name": res.get("trackName", ""),
    }
    verified = bool(res.get("verified", True))
    return canonical_ok(
        {
            "track": track,
            "requested": res.get("requested"),
            "warnings": res.get("warnings") or [],
            "undoLabel": res.get("undoLabel"),
        },
        verification="verified" if verified else "acknowledged",
    )


def group_tracks(
    track_names: list[str] | None = None,
    track_indexes: list[int] | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    name: str | None = None,
) -> dict:
    """Group selected tracks into a new group track (5.2/6.1 reflection)."""
    if track_names is not None and track_indexes is not None:
        raise BridgeError("pass either track_names or track_indexes, not both", 400, "bad_request")
    if (track_names is not None or track_indexes is not None) and (
        track_name is not None or track_index is not None
    ):
        raise BridgeError(
            "pass either a list selector or a single track selector, not both", 400, "bad_request"
        )
    body: dict = {}
    if track_indexes is not None:
        if not isinstance(track_indexes, list) or not track_indexes:
            raise BridgeError("track_indexes must be a non-empty array", 400, "bad_request")
        for idx in track_indexes:
            if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
                raise BridgeError("track_indexes entries must be non-negative integers", 400, "bad_request")
        body["trackIndexes"] = [int(i) for i in track_indexes]
    elif track_names is not None:
        if not isinstance(track_names, list) or not track_names or any(
            not isinstance(n, str) or not n.strip() for n in track_names
        ):
            raise BridgeError("track_names must be a non-empty array of strings", 400, "bad_request")
        body["trackNames"] = [n.strip() for n in track_names]
    else:
        _validate_track_selector(track_name, track_index)
        if track_index is not None:
            body["trackIndex"] = int(track_index)
        if track_name is not None and track_name.strip():
            body["trackName"] = track_name.strip()
    if name is not None:
        if not isinstance(name, str):
            raise BridgeError("name must be a string", 400, "bad_request")
        if name.strip():
            body["name"] = name.strip()
    res = bridge_request("POST", "/v1/track/group", body=body, timeout=30)
    verified = bool(res.get("verified", True))
    return canonical_ok(
        {
            "group": res.get("group"),
            "grouped": res.get("grouped") or [],
            "requestedName": res.get("requestedName"),
            "nameApplied": bool(res.get("nameApplied", True)),
            "trackCountBefore": res.get("trackCountBefore"),
            "trackCountAfter": res.get("trackCountAfter"),
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def ungroup_track(
    track_name: str | None = None,
    track_index: int | None = None,
) -> dict:
    """Ungroup one group track, moving its children to the parent group (5.2/6.1 reflection)."""
    _validate_track_selector(track_name, track_index)
    body: dict = {}
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        body["trackName"] = track_name.strip()
    res = bridge_request("POST", "/v1/track/ungroup", body=body, timeout=30)
    verified = bool(res.get("verified", True))
    return canonical_ok(
        {
            "ungrouped": res.get("ungrouped"),
            "children": res.get("children") or [],
            "trackCountBefore": res.get("trackCountBefore"),
            "trackCountAfter": res.get("trackCountAfter"),
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def move_track(
    track_name: str | None = None,
    track_index: int | None = None,
    target_group_name: str | None = None,
    target_group_index: int | None = None,
) -> dict:
    """Move one track into an existing group track (5.2/6.1 reflection)."""
    _validate_track_selector(track_name, track_index)
    if target_group_name is None and target_group_index is None:
        raise BridgeError(
            "target_group_name or target_group_index is required", 400, "bad_request"
        )
    if target_group_index is not None and (
        isinstance(target_group_index, bool)
        or not isinstance(target_group_index, int)
        or target_group_index < 0
    ):
        raise BridgeError("target_group_index must be a non-negative integer", 400, "bad_request")
    if target_group_name is not None and not isinstance(target_group_name, str):
        raise BridgeError("target_group_name must be a string", 400, "bad_request")
    body: dict = {}
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if track_name is not None and track_name.strip():
        body["trackName"] = track_name.strip()
    if target_group_index is not None:
        body["targetGroupIndex"] = int(target_group_index)
    if target_group_name is not None and target_group_name.strip():
        body["targetGroupName"] = target_group_name.strip()
    res = bridge_request("POST", "/v1/track/move", body=body, timeout=30)
    verified = bool(res.get("verified", True))
    return canonical_ok(
        {
            "moved": res.get("moved"),
            "group": res.get("group"),
            "trackCount": res.get("trackCount"),
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def list_scenes() -> dict:
    """Canonical structured scene list for bitwig-mcp-core/v0."""
    session = bridge_request("GET", "/v1/session", timeout=15)
    occupied_by_scene: dict[int, list[int]] = {}
    for slot in session.get("occupiedSlots", []):
        scene_index = slot.get("slot")
        if scene_index is None:
            continue
        occupied_by_scene.setdefault(int(scene_index), []).append(slot.get("trackIndex"))
    scenes = []
    for sc in session.get("scenes", []):
        index = sc.get("index")
        occupied_tracks = occupied_by_scene.get(int(index), []) if index is not None else []
        scenes.append(
            {
                "index": index,
                "name": sc.get("name"),
                "occupied": bool(occupied_tracks),
                "occupiedTrackCount": len(occupied_tracks),
            }
        )
    return canonical_ok({"scenes": scenes, "count": len(scenes)})


def transport(
    action: str,
    tempo: float | None = None,
    beats: float | None = None,
    enabled: bool | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
) -> dict:
    act = (action or "").strip()
    if not act:
        raise BridgeError("action is required", 400, "bad_request")
    act_norm = act.lower().replace("_", "")
    if act_norm == "settempo" and (tempo is None or not (20 <= tempo <= 999)):
        raise BridgeError("tempo must be between 20 and 999", 400, "bad_request")
    if act_norm in ("setposition", "setpositionbeats"):
        if beats is None or not math.isfinite(float(beats)) or float(beats) < 0:
            raise BridgeError("beats must be a finite number >= 0 for setPosition", 400, "bad_request")
    if act_norm in ("arrangerrecord", "setarrangerrecord") and enabled is None:
        raise BridgeError("enabled (boolean) is required for arrangerRecord", 400, "bad_request")
    if act_norm == "launchclip":
        if slot is None or int(slot) < 0:
            raise BridgeError("slot >= 0 is required for launchClip", 400, "bad_request")
        if track_name is None and track_index is None:
            raise BridgeError("track_name or track_index is required for launchClip", 400, "bad_request")
    body: dict = {"action": act}
    if tempo is not None:
        body["tempo"] = float(tempo)
    if beats is not None:
        body["beats"] = float(beats)
    if enabled is not None:
        body["enabled"] = bool(enabled)
    if track_name is not None:
        body["trackName"] = track_name
    if track_index is not None:
        body["trackIndex"] = int(track_index)
    if slot is not None:
        body["slot"] = int(slot)
    res = bridge_request("POST", "/v1/transport", body=body, timeout=15)
    out = dict(res)
    out.setdefault("ok", True)
    out.setdefault("action", act)
    return out


def launch_clip(
    slot: int,
    track_name: str | None = None,
    track_index: int | None = None,
    default_track: str | None = None,
) -> dict:
    """Canonical structured clip-launch wrapper for bitwig-mcp-core/v0."""
    track, _ = resolve_track(
        track_name, track_index, default_track=default_track
    )
    res = transport(action="launchClip", track_index=track["index"], slot=slot)
    verification = "verified" if "launched" in res else "acknowledged"
    return {
        "ok": True,
        "backend": "bitwig",
        "verification": verification,
        "data": {
            "track": {"index": track["index"], "name": track["name"]},
            "slot": int(slot),
            "launched": res.get("launched"),
            "transport": res.get("transport", {}),
            "action": res.get("action", "launchClip"),
        },
    }


def _validate_slot(slot) -> int:
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 0:
        raise BridgeError("slot must be a non-negative integer", 400, "bad_request")
    return int(slot)


def _finite_number(value, name: str, *, positive: bool = False, non_negative: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    v = float(value)
    if not math.isfinite(v):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    if positive and v <= 0.0:
        raise BridgeError(f"{name} must be > 0", 400, "bad_request")
    if non_negative and v < 0.0:
        raise BridgeError(f"{name} must be >= 0", 400, "bad_request")
    return v


def _round_or_none(value, digits: int = 6):
    try:
        v = float(value)
        return round(v, digits) if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _resolve_interactive_track(
    track_name: str | None,
    track_index: int | None,
    default_track: str | None = None,
) -> dict | None:
    """Resolve a track when a selector/default is present; None means bridge-selected track."""
    wanted_default = default_track if default_track is not None else DEFAULT_TRACK
    if track_name is not None or track_index is not None or wanted_default is not None:
        track, _ = resolve_track(track_name, track_index, default_track=wanted_default)
        return track
    return None


def launch_scene(
    scene_index: int | None = None,
    scene_name: str | None = None,
) -> dict:
    """Launch a scene by index or name (may start transport playback)."""
    if scene_index is None and (scene_name is None or not str(scene_name).strip()):
        raise BridgeError("scene_index or scene_name is required", 400, "bad_request")
    body: dict = {}
    if scene_index is not None:
        if isinstance(scene_index, bool) or not isinstance(scene_index, int):
            raise BridgeError("scene_index must be an integer", 400, "bad_request")
        body["sceneIndex"] = int(scene_index)
    if scene_name is not None:
        if not isinstance(scene_name, str):
            raise BridgeError("scene_name must be a string", 400, "bad_request")
        if scene_name.strip():
            body["sceneName"] = scene_name
    res = bridge_request("POST", "/v1/scene", body=body, timeout=15)
    transport_state = res.get("transport") or {}
    return {
        "ok": True,
        "backend": "bitwig",
        "verification": "verified" if transport_state else "acknowledged",
        "data": {
            "scene": {
                "index": res.get("sceneIndex"),
                "name": res.get("sceneName", ""),
            },
            "launched": bool(res.get("launched", True)),
            "transport": transport_state,
        },
    }


def read_clip(
    slot: int,
    track_name: str | None = None,
    track_index: int | None = None,
    include_notes: bool = True,
    key_min: int | None = None,
    key_max: int | None = None,
    step_size: float = 0.0625,
    default_track: str | None = None,
) -> dict:
    """Canonical read_clip wrapper (read-only Clip Launcher clip + MIDI notes)."""
    slot_i = _validate_slot(slot)
    step = _finite_number(step_size, "step_size", positive=True)
    if key_min is not None:
        if isinstance(key_min, bool) or not isinstance(key_min, int) or not (0 <= key_min <= 127):
            raise BridgeError("key_min must be an integer 0..127", 400, "bad_request")
    if key_max is not None:
        if isinstance(key_max, bool) or not isinstance(key_max, int) or not (0 <= key_max <= 127):
            raise BridgeError("key_max must be an integer 0..127", 400, "bad_request")
    kmin = 0 if key_min is None else int(key_min)
    kmax = 127 if key_max is None else int(key_max)
    if kmax < kmin:
        raise BridgeError("key_max must be >= key_min", 400, "bad_request")

    track, _ = resolve_track(track_name, track_index, default_track=default_track)
    query = {
        "trackIndex": track["index"],
        "slot": slot_i,
        "stepSize": step,
    }
    if include_notes:
        query["keyMin"] = kmin
        query["keyMax"] = kmax
    else:
        query["keyMin"] = 0
        query["keyMax"] = 0
        query["steps"] = 1
    info = bridge_request("GET", "/v1/clip/grid", query=query, timeout=25)
    if not info.get("exists"):
        return canonical_ok(
            {
                "track": {"index": track["index"], "name": track["name"]},
                "slot": slot_i,
                "occupied": False,
                "contentType": "unknown",
                "clip": None,
                "notes": [],
            }
        )

    track_type = str(track.get("type", "")).lower()
    note_count = int(info.get("noteCount", len(info.get("notes", []))) or 0)
    if "audio" in track_type and "instrument" not in track_type:
        content_type = "audio"
    elif note_count > 0 or "instrument" in track_type or "drum" in track_type:
        content_type = "notes"
    else:
        content_type = "unknown"

    notes = []
    if include_notes and content_type != "audio":
        for n in info.get("notes", []):
            vel_raw = float(n.get("velocity", 0.8) or 0.0)
            if vel_raw <= 1.0:
                vel_int = int(round(vel_raw * 127.0))
            else:
                vel_int = int(round(vel_raw))
            vel_int = max(1, min(127, vel_int))
            dur = float(n.get("duration", step) or 0.0)
            if dur <= 0.0:
                dur = step
            try:
                x = int(n.get("x", 0))
            except (TypeError, ValueError):
                x = 0
            try:
                pitch = int(n.get("y", n.get("pitch", 0)))
            except (TypeError, ValueError):
                pitch = 0
            notes.append(
                {
                    "pitch": max(0, min(127, pitch)),
                    "startBeats": round(x * step, 6),
                    "durationBeats": round(dur, 6),
                    "velocity": vel_int,
                    "channel": max(0, min(15, int(n.get("channel", 0) or 0))),
                }
            )

    clip = {
        "name": info.get("name", "") or "",
        "loopLengthBeats": _round_or_none(info.get("loopLength")),
        "loopStartBeats": _round_or_none(info.get("loopStart")),
        "playStartBeats": _round_or_none(info.get("playStart")),
        "playStopBeats": _round_or_none(info.get("playStop")),
        "loopEnabled": bool(info.get("loopEnabled", False)),
    }
    return canonical_ok(
        {
            "track": {"index": track["index"], "name": track["name"]},
            "slot": slot_i,
            "occupied": True,
            "contentType": content_type,
            "clip": clip,
            "notes": notes,
        }
    )


def write_clip(
    slot: int,
    notes: list[dict],
    track_name: str | None = None,
    track_index: int | None = None,
    overwrite: bool = False,
    mode: str = "replace",
    name: str | None = None,
    length_beats: float | None = None,
    default_track: str | None = None,
) -> dict:
    """Canonical write_clip wrapper. Validates the full batch before mutation."""
    slot_i = _validate_slot(slot)
    if overwrite is None:
        overwrite = False
    if not isinstance(overwrite, bool):
        raise BridgeError("overwrite must be a boolean", 400, "bad_request")
    mode_l = (mode or "replace").lower()
    if mode_l not in ("replace", "merge"):
        raise BridgeError('mode must be "replace" or "merge"', 400, "bad_request")
    if name is not None and not isinstance(name, str):
        raise BridgeError("name must be a string", 400, "bad_request")
    length_val = None
    if length_beats is not None:
        length_val = _finite_number(length_beats, "length_beats", positive=True)
    if not isinstance(notes, list) or not notes:
        raise BridgeError("notes must be a non-empty array", 400, "bad_request")

    track, session = resolve_track(track_name, track_index, default_track=default_track)
    parsed: list[dict] = []
    seen: set[tuple[int, int, float]] = set()
    max_end = 0.0
    for i, raw in enumerate(notes):
        if not isinstance(raw, dict):
            raise BridgeError(f"notes[{i}] must be an object", 400, "bad_request")
        pitch = raw.get("pitch")
        if isinstance(pitch, bool) or not isinstance(pitch, int) or not (0 <= pitch <= 127):
            raise BridgeError(f"notes[{i}].pitch must be an integer 0..127", 400, "bad_request")
        start = raw.get("startBeats", raw.get("start_beats"))
        start_v = _finite_number(start, f"notes[{i}].startBeats", non_negative=True)
        dur = raw.get("durationBeats", raw.get("duration_beats"))
        dur_v = _finite_number(dur, f"notes[{i}].durationBeats", positive=True)
        vel = raw.get("velocity")
        if isinstance(vel, bool) or not isinstance(vel, (int, float)):
            raise BridgeError(f"notes[{i}].velocity must be 1..127 or normalized 0..1", 400, "bad_request")
        if isinstance(vel, int):
            if not (1 <= vel <= 127):
                raise BridgeError(f"notes[{i}].velocity must be 1..127", 400, "bad_request")
            vel_norm = vel / 127.0
        else:
            vel_f = float(vel)
            if not math.isfinite(vel_f):
                raise BridgeError(f"notes[{i}].velocity must be finite", 400, "bad_request")
            if 0.0 < vel_f <= 1.0:
                vel_norm = vel_f
            elif 1.0 < vel_f <= 127.0 and vel_f.is_integer():
                vel_norm = vel_f / 127.0
            else:
                raise BridgeError(
                    f"notes[{i}].velocity must be an integer 1..127 or normalized float in (0, 1]",
                    400,
                    "bad_request",
                )
        vel_norm = max(1.0 / 127.0, min(1.0, vel_norm))
        channel = raw.get("channel", 0)
        if isinstance(channel, bool) or not isinstance(channel, int) or not (0 <= channel <= 15):
            raise BridgeError(f"notes[{i}].channel must be an integer 0..15", 400, "bad_request")
        key = (int(channel), int(pitch), round(start_v, 9))
        if key in seen:
            raise BridgeError(
                f"notes[{i}] duplicates another note at the same pitch/start/channel",
                400,
                "bad_request",
            )
        seen.add(key)
        max_end = max(max_end, start_v + dur_v)

        extra: dict = {}
        if raw.get("chance") is not None:
            chance = _finite_number(raw.get("chance"), f"notes[{i}].chance", non_negative=True)
            if chance > 1.0:
                raise BridgeError(f"notes[{i}].chance must be 0..1", 400, "bad_request")
            extra["chance"] = chance
        if "muted" in raw and raw.get("muted") is not None:
            if not isinstance(raw.get("muted"), bool):
                raise BridgeError(f"notes[{i}].muted must be a boolean", 400, "bad_request")
            extra["muted"] = raw.get("muted")
        repeat = raw.get("repeatCount", raw.get("repeat"))
        if repeat is not None:
            if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 0:
                raise BridgeError(f"notes[{i}].repeatCount must be an integer >= 0", 400, "bad_request")
            extra["repeatCount"] = repeat
        rec_len = raw.get("recurrenceLength")
        rec_mask = raw.get("recurrenceMask")
        if rec_len is not None or rec_mask is not None:
            if rec_len is None or rec_mask is None:
                raise BridgeError(
                    f"notes[{i}] must provide both recurrenceLength and recurrenceMask",
                    400,
                    "bad_request",
                )
            if isinstance(rec_len, bool) or not isinstance(rec_len, int) or rec_len < 0:
                raise BridgeError(f"notes[{i}].recurrenceLength must be an integer >= 0", 400, "bad_request")
            if isinstance(rec_mask, bool) or not isinstance(rec_mask, int):
                raise BridgeError(f"notes[{i}].recurrenceMask must be an integer", 400, "bad_request")
            extra["recurrenceLength"] = rec_len
            extra["recurrenceMask"] = rec_mask
        if raw.get("occurrence") is not None:
            if not isinstance(raw.get("occurrence"), str):
                raise BridgeError(f"notes[{i}].occurrence must be a string", 400, "bad_request")
            extra["occurrence"] = raw.get("occurrence")

        parsed.append(
            {
                "pitch": int(pitch),
                "startBeats": start_v,
                "durationBeats": dur_v,
                "velocity": vel_norm,
                "channel": int(channel),
                "extra": extra,
            }
        )

    probe = bridge_request(
        "GET",
        "/v1/clip/grid",
        query={
            "trackIndex": track["index"],
            "slot": slot_i,
            "stepSize": 0.25,
            "steps": 1,
            "keyMin": 0,
            "keyMax": 0,
        },
        timeout=20,
    )
    existed = bool(probe.get("exists"))
    if existed and not overwrite:
        nm = f' "{probe.get("name")}"' if probe.get("name") else ""
        raise BridgeError(
            f'Slot {slot_i} on "{track["name"]}" already contains a clip{nm}; '
            "set overwrite=true to replace or merge into it.",
            409,
            "slot_occupied",
        )

    if length_val is not None:
        length = length_val
    elif existed and probe.get("loopLength") and float(probe.get("loopLength")) > 0:
        length = max(float(probe.get("loopLength")), math.ceil(max_end) if max_end > 0 else 0.0)
    else:
        length = max(4.0, math.ceil(max_end)) if max_end > 0 else 4.0

    # Preserve micro-timing at 1/256-beat; widen the grid only if the clip exceeds 16000 steps.
    base_step = 1.0 / 256.0
    step = max(base_step, max(length, max_end) / 16000.0)
    bridge_notes = []
    for i, n in enumerate(parsed):
        x = int(round(n["startBeats"] / step))
        if x < 0 or x >= 16384:
            raise BridgeError(f"notes[{i}].startBeats is outside the bridge step grid", 400, "bad_request")
        bn = {
            "x": x,
            "y": n["pitch"],
            "velocity": n["velocity"],
            "duration": n["durationBeats"],
            "channel": n["channel"],
        }
        bn.update(n["extra"])
        bridge_notes.append(bn)

    body = {
        "trackIndex": track["index"],
        "slot": slot_i,
        "overwrite": overwrite,
        "mode": mode_l,
        "stepSize": step,
        "lengthBeats": max(1, int(math.ceil(length))),
        "notes": bridge_notes,
    }
    if name:
        body["name"] = name
    res = bridge_request("POST", "/v1/clip/grid", body=body, timeout=30)
    clip_raw = res.get("clip") or {}
    clip = {
        "name": clip_raw.get("name", "") or "",
        "loopLengthBeats": _round_or_none(clip_raw.get("loopLength")),
        "loopStartBeats": _round_or_none(clip_raw.get("loopStart")),
        "playStartBeats": _round_or_none(clip_raw.get("playStart")),
        "playStopBeats": _round_or_none(clip_raw.get("playStop")),
        "loopEnabled": bool(clip_raw.get("loopEnabled", False)),
    }
    verification = "verified" if res.get("writeVerified") else "acknowledged"
    return canonical_ok(
        {
            "track": {"index": track["index"], "name": track["name"]},
            "slot": slot_i,
            "mode": mode_l,
            "noteCount": len(parsed),
            "clip": clip,
        },
        verification=verification,
    )


def list_devices(
    track_name: str | None = None,
    track_index: int | None = None,
    include_parameters: bool = False,
    default_track: str | None = None,
) -> dict:
    """List devices on a track (or the selected track). Bounded to 8 devices per track.

    include_parameters reads only the active remote-control page and may change
    track/device/page focus. Discover other pages by calling set_device_param with
    page_index and a nonmatching param_name (no write; page stays selected), then
    listing again.
    """
    track = _resolve_interactive_track(track_name, track_index, default_track=default_track)
    query: dict = {}
    if track is not None:
        query["trackIndex"] = track["index"]
    if include_parameters:
        query["includeParameters"] = "true"
    res = bridge_request("GET", "/v1/devices", query=query, timeout=35)
    track_name_out = res.get("trackName", "")
    track_index_out = res.get("trackIndex")
    devices = []
    for d in res.get("devices", []):
        entry = {
            "index": d.get("index"),
            "name": d.get("name", ""),
            "type": d.get("type", ""),
            "category": d.get("category", ""),
            "enabled": bool(d.get("enabled", False)),
            "bypassed": bool(d.get("bypassed", True)),
            "hasDrumPads": bool(d.get("hasDrumPads", False)),
        }
        if include_parameters:
            params = []
            for p in d.get("parameters", []):
                pe = {
                    "index": p.get("index"),
                    "name": p.get("name", ""),
                    "value": _round_or_none(p.get("value")),
                    "displayed": p.get("displayed", ""),
                }
                if p.get("pageIndex") is not None:
                    pe["pageIndex"] = p.get("pageIndex")
                params.append(pe)
            entry["parameters"] = params
        devices.append(entry)
    return canonical_ok(
        {
            "track": {"index": track_index_out, "name": track_name_out},
            "count": len(devices),
            "devices": devices,
        }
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
    default_track: str | None = None,
) -> dict:
    """Set one normalized device remote-control parameter after resolving all targets.

    page_index is applied before parameter lookup: a nonmatching param_name selects
    the page and fails with param_not_found without writing (safe page discovery
    together with list_devices(include_parameters=True)). param_name matches exact
    case-insensitive first, then unique substring; duplicates -> ambiguous_param.
    """
    value_f = _finite_number(value, "value")
    if not (0.0 <= value_f <= 1.0):
        raise BridgeError("value must be a normalized number 0..1", 400, "bad_request")
    expected_f = None
    if expected_current is not None:
        expected_f = _finite_number(expected_current, "expected_current")
        if not (0.0 <= expected_f <= 1.0):
            raise BridgeError("expected_current must be a normalized number 0..1", 400, "bad_request")
    if device_index is not None:
        if isinstance(device_index, bool) or not isinstance(device_index, int) or device_index < 0:
            raise BridgeError("device_index must be a non-negative integer", 400, "bad_request")
    if param_index is not None:
        if isinstance(param_index, bool) or not isinstance(param_index, int) or param_index < 0:
            raise BridgeError("param_index must be a non-negative integer", 400, "bad_request")
    if page_index is not None:
        if isinstance(page_index, bool) or not isinstance(page_index, int) or page_index < 0:
            raise BridgeError("page_index must be a non-negative integer", 400, "bad_request")
    if param_index is None and (param_name is None or not str(param_name).strip()):
        raise BridgeError("param_index or param_name is required", 400, "bad_request")
    if device_name is not None and not isinstance(device_name, str):
        raise BridgeError("device_name must be a string", 400, "bad_request")
    if param_name is not None and not isinstance(param_name, str):
        raise BridgeError("param_name must be a string", 400, "bad_request")

    track = _resolve_interactive_track(track_name, track_index, default_track=default_track)
    body: dict = {"value": value_f}
    if track is not None:
        body["trackIndex"] = track["index"]
    if device_index is not None:
        body["deviceIndex"] = int(device_index)
    if device_name is not None and device_name.strip():
        body["deviceName"] = device_name
    if param_index is not None:
        body["paramIndex"] = int(param_index)
    if param_name is not None and param_name.strip():
        body["paramName"] = param_name
    if page_index is not None:
        body["pageIndex"] = int(page_index)
    if expected_f is not None:
        body["expectedCurrent"] = expected_f
    res = bridge_request("POST", "/v1/device/param", body=body, timeout=30)
    verification = "verified" if res.get("verified") else "acknowledged"
    out = {
        "track": {"index": res.get("trackIndex"), "name": res.get("trackName", "")},
        "device": {"index": res.get("deviceIndex"), "name": res.get("deviceName", "")},
        "param": {
            "index": res.get("paramIndex"),
            "name": res.get("paramName", ""),
        },
        "value": _round_or_none(res.get("value")),
        "displayed": res.get("displayed", ""),
    }
    if res.get("pageIndex") is not None:
        out["param"]["pageIndex"] = res.get("pageIndex")
    return canonical_ok(out, verification=verification)
