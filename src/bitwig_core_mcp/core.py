"""Generic bitwig-mcp-core/v0 operations.

These wrap the frozen bridge v1 API with the shared canonical envelope. They do
not include drum-kit, clip-grid, snapshot, DSP, or async-job semantics.
"""

from __future__ import annotations

import math

from .bridge import BridgeError, bridge_request, resolve_track

SPEC_VERSION = "bitwig-mcp-core/v0"
CAPABILITY_TAGS = ["health", "session", "transport", "tracks", "clip-slots"]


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
        lines.append(
            f"  [{tr['index']}] {tr['name']} ({', '.join(f for f in flags if f)}) "
            f"vol={float(tr.get('volume', 0)):.3f}"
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
            }
        )
    return canonical_ok({"tracks": tracks, "count": len(tracks)})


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
