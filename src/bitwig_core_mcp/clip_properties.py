"""Clip-container property tools backed by Bitwig's public Extension API.

These wrap the bridge's public-API endpoints:

* ``GET/POST /v1/clip/properties`` — Launcher slot clip container
  (``playStart``, ``playStop``, ``loopStart``, ``loopLength``, ``loopEnabled``, ``name``).
* ``GET/POST /v1/arranger/clip`` — currently selected Arrangement clip
  (the public ``Clip`` setters; selection is UI-driven).

Unlike the ``/v1/5.2/`` audio-event tools, these endpoints are not SHA-gated and
survive Bitwig upgrades. They cannot move or resize an Arrangement clip on the
timeline; that requires the 5.2 reflection container endpoint.
"""

from __future__ import annotations

import math

from .bridge import BridgeError, bridge_request, resolve_track
from .core import canonical_ok

FIELD_TO_BRIDGE = {
    "loop_start": "loopStart",
    "loop_length": "loopLength",
    "play_start": "playStart",
    "play_stop": "playStop",
    "loop_enabled": "loopEnabled",
    "name": "name",
}


def _finite(value, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    number = float(value)
    if not math.isfinite(number):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    if positive and number <= 0.0:
        raise BridgeError(f"{name} must be > 0", 400, "bad_request")
    if not positive and number < 0.0:
        raise BridgeError(f"{name} must be >= 0", 400, "bad_request")
    return number


def _build_fields(
    loop_start: float | None,
    loop_length: float | None,
    play_start: float | None,
    play_stop: float | None,
    loop_enabled: bool | None,
    name: str | None,
) -> dict:
    fields: dict = {}
    if loop_start is not None:
        fields["loopStart"] = _finite(loop_start, "loop_start")
    if loop_length is not None:
        fields["loopLength"] = _finite(loop_length, "loop_length", positive=True)
    if play_start is not None:
        fields["playStart"] = _finite(play_start, "play_start")
    if play_stop is not None:
        fields["playStop"] = _finite(play_stop, "play_stop", positive=True)
    if loop_enabled is not None:
        if not isinstance(loop_enabled, bool):
            raise BridgeError("loop_enabled must be a boolean", 400, "bad_request")
        fields["loopEnabled"] = loop_enabled
    if name is not None:
        if not isinstance(name, str):
            raise BridgeError("name must be a string", 400, "bad_request")
        fields["name"] = name
    return fields


def get_clip_properties(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    arranger_selected: bool = False,
) -> dict:
    """Read clip-container properties for a Launcher slot or selected Arrangement clip."""
    if arranger_selected and slot is not None:
        raise BridgeError(
            "arranger_selected cannot be combined with slot", 400, "bad_request"
        )
    if arranger_selected:
        res = bridge_request("GET", "/v1/arranger/clip", timeout=20)
        return canonical_ok({"target": "arranger_selected", "clip": res})

    if slot is None:
        raise BridgeError(
            "slot or arranger_selected=true is required", 400, "bad_request"
        )
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 0:
        raise BridgeError("slot must be a non-negative integer", 400, "bad_request")
    track, _ = resolve_track(track_name, track_index)
    res = bridge_request(
        "GET",
        "/v1/clip/properties",
        query={"trackIndex": track["index"], "slot": slot},
        timeout=20,
    )
    return canonical_ok({"target": "launcher", "clip": res})


def set_clip_properties(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    arranger_selected: bool = False,
    loop_start: float | None = None,
    loop_length: float | None = None,
    play_start: float | None = None,
    play_stop: float | None = None,
    loop_enabled: bool | None = None,
    name: str | None = None,
) -> dict:
    """Set Launcher slot or selected Arrangement clip-container properties.

    ``play_start``/``play_stop`` are clip playback bounds in beats;
    ``loop_start``/``loop_length`` are clip loop bounds; ``loop_enabled`` toggles
    looping. Bitwig ignores ``playStop`` writes while looping is enabled, so the
    bridge briefly disables looping when a request sets both ``play_stop`` and
    ``loop_enabled=true`` and restores the requested state in one read-back.
    """
    if arranger_selected and slot is not None:
        raise BridgeError(
            "arranger_selected cannot be combined with slot", 400, "bad_request"
        )
    fields = _build_fields(
        loop_start, loop_length, play_start, play_stop, loop_enabled, name
    )
    if not fields:
        raise BridgeError(
            "at least one of loop_start, loop_length, play_start, play_stop, "
            "loop_enabled, or name is required",
            400,
            "bad_request",
        )

    if arranger_selected:
        body = dict(fields)
        res = bridge_request("POST", "/v1/arranger/clip", body=body, timeout=20)
        verification = "verified" if res.get("verified") else "acknowledged"
        payload = canonical_ok(
            {
                "target": "arranger_selected",
                "verified": bool(res.get("verified", False)),
                "clip": res,
            },
            verification=verification,
        )
        payload["warnings"] = list(res.get("warnings") or [])
        return payload

    if slot is None:
        raise BridgeError(
            "slot or arranger_selected=true is required", 400, "bad_request"
        )
    if isinstance(slot, bool) or not isinstance(slot, int) or slot < 0:
        raise BridgeError("slot must be a non-negative integer", 400, "bad_request")
    track, _ = resolve_track(track_name, track_index)
    body = {"trackIndex": track["index"], "slot": slot, **fields}
    res = bridge_request("POST", "/v1/clip/properties", body=body, timeout=20)
    verification = "verified" if res.get("verified") else "acknowledged"
    payload = canonical_ok(
        {
            "target": "launcher",
            "targetSelector": {"trackIndex": track["index"], "slot": slot},
            "verified": bool(res.get("verified", False)),
            "clip": res,
        },
        verification=verification,
    )
    payload["warnings"] = list(res.get("warnings") or [])
    return payload
