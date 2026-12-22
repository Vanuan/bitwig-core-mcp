"""Bitwig bridge HTTP client and generic track/project helpers.

Talks to the frozen DrumsMCP bridge v1 API (default http://127.0.0.1:8182) over
httpx. This module contains no drum-machine, DSP, or snapshot semantics.
"""

from __future__ import annotations

import math
import os

import httpx

DEFAULT_BRIDGE_BASE = "http://127.0.0.1:8182"


def bridge_base() -> str:
    """Resolve the bridge base URL from env (BITWIG_MCP_* takes precedence)."""
    base = (
        os.environ.get("BITWIG_MCP_BASE_URL")
        or os.environ.get("DRUMSMCP_BASE_URL")
        or DEFAULT_BRIDGE_BASE
    )
    return base.rstrip("/")


BRIDGE_BASE = bridge_base()

DEFAULT_TRACK = os.environ.get("BITWIG_MCP_DEFAULT_TRACK") or os.environ.get(
    "DRUMSMCP_DEFAULT_TRACK"
)


class BridgeError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def bridge_request(
    method: str,
    path: str,
    query: dict | None = None,
    body: dict | None = None,
    timeout: float = 30.0,
    base_url: str | None = None,
):
    base = (base_url or BRIDGE_BASE).rstrip("/")
    url = base + path
    params = None
    if query:
        params = {k: v for k, v in query.items() if v is not None}
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout)) as client:
            resp = client.request(
                method,
                url,
                params=params,
                json=body if body is not None else None,
                headers={"Connection": "close"},
            )
    except httpx.RequestError as e:
        raise BridgeError(
            f"Cannot reach the Bitwig bridge at {base} ({e}). "
            "Check that Bitwig is running and the DrumsMCP Bridge controller is enabled."
        ) from None

    text = resp.text
    try:
        data = resp.json() if text else {}
    except ValueError:
        raise BridgeError(
            f"Bridge returned non-JSON ({resp.status_code}): {text[:200]}",
            resp.status_code,
            "bad_bridge_response",
        ) from None
    if resp.status_code >= 400 or data.get("ok") is False:
        code = data.get("error") if isinstance(data.get("error"), str) else f"http_{resp.status_code}"
        message = data.get("message") or f"Bridge request failed ({resp.status_code})"
        raise BridgeError(f"Bridge HTTP {resp.status_code} [{code}]: {message}", resp.status_code, code)
    return data


def bridge_health(base_url: str | None = None) -> dict:
    return bridge_request("GET", "/v1/health", timeout=10, base_url=base_url)


def bridge_project(base_url: str | None = None) -> dict:
    """Current Bitwig project name/modified state from GET /v1/project."""
    return bridge_request("GET", "/v1/project", timeout=10, base_url=base_url)


def project_tempo(default: float | None = None, base_url: str | None = None) -> float | None:
    """Live Bitwig project tempo (beats/minute) from GET /v1/session, or default."""
    try:
        session = bridge_request("GET", "/v1/session", timeout=8, base_url=base_url)
        tempo = float(session.get("transport", {}).get("tempo"))
        if tempo > 0 and math.isfinite(tempo):
            return tempo
    except Exception:
        pass
    return default


def bridge_track(ref: dict, base_url: str | None = None) -> dict:
    """Resolve a track via GET /v1/session (index, exact/unique name, or sole drum track)."""
    session = bridge_request("GET", "/v1/session", timeout=15, base_url=base_url)
    tracks = session.get("tracks", [])
    track_index = ref.get("track_index")
    track_name = ref.get("track_name")
    if track_index is not None:
        for t in tracks:
            if t.get("index") == track_index:
                return t
        raise BridgeError(f"Track index {track_index} not found")
    if track_name is not None:
        exact = [t for t in tracks if t["name"].lower() == track_name.lower()]
        hits = exact or [t for t in tracks if track_name.lower() in t["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise BridgeError(f"Track '{track_name}' not found")
        raise BridgeError(f"Track name '{track_name}' is ambiguous")
    drums = [t for t in tracks if t.get("hasDrumPads")]
    if len(drums) == 1:
        return drums[0]
    if not drums:
        raise BridgeError("No track with a Drum Machine found; set track_name or track_index")
    raise BridgeError("Multiple drum tracks found; set track_name")


def resolve_track(
    track_name: str | None = None,
    track_index: int | None = None,
    require_drum_pads: bool = False,
    default_track: str | None = None,
    base_url: str | None = None,
) -> tuple[dict, dict]:
    """Resolve exactly one track from the live session; returns (track, session)."""
    session = bridge_request("GET", "/v1/session", timeout=15, base_url=base_url)
    tracks = session.get("tracks", [])

    def check(track: dict) -> dict:
        if require_drum_pads and not track.get("hasDrumPads"):
            raise BridgeError(f'Track "{track["name"]}" has no Drum Machine device.', 400, "no_drum_device")
        return track

    if track_index is not None:
        for t in tracks:
            if t.get("index") == track_index:
                return check(t), session
        raise BridgeError(
            f"Track index {track_index} not found. Tracks: "
            + ", ".join(f"{t['index']}:{t['name']}" for t in tracks),
            404,
            "track_not_found",
        )

    wanted = track_name if track_name is not None else (default_track if default_track is not None else DEFAULT_TRACK)
    if wanted is not None:
        exact = [t for t in tracks if t["name"].lower() == wanted.lower()]
        hits = exact or [t for t in tracks if wanted.lower() in t["name"].lower()]
        if len(hits) == 1:
            return check(hits[0]), session
        if len(hits) > 1:
            raise BridgeError(
                f'Track name "{wanted}" is ambiguous: '
                + ", ".join(f"{t['index']}:{t['name']}" for t in hits),
                400,
                "ambiguous_track",
            )
        raise BridgeError(
            f'Track "{wanted}" not found. Tracks: '
            + ", ".join(f"{t['index']}:{t['name']}" for t in tracks),
            404,
            "track_not_found",
        )

    drums = [t for t in tracks if t.get("hasDrumPads")]
    if len(drums) == 1:
        return drums[0], session
    if not drums:
        raise BridgeError(
            "No track with a Drum Machine was found; pass track_name or track_index explicitly.",
            404,
            "no_drum_track",
        )
    raise BridgeError(
        "Multiple tracks have Drum Machine devices: "
        + ", ".join(f"{t['index']}:{t['name']}" for t in drums)
        + ". Pass track_name.",
        400,
        "ambiguous_track",
    )
