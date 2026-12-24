"""Device voicing and modulation tools backed by Bitwig 5.2 bridge reflection.

These wrap /v1/5.2/device/voicing and /v1/5.2/device/modulation, which reach
Polymer Inspector settings (Voices, Mono mode, Retrigger, Note priority) and
modulator routing (e.g. Expressions Velocity -> Filter Cutoff) that the public
Bitwig Controller API does not expose.
"""

from __future__ import annotations

import math

from .bridge import BridgeError, bridge_request
from .core import _resolve_interactive_track, canonical_ok


def _device_fields(
    track_name: str | None,
    track_index: int | None,
    device_index: int | None,
    device_name: str | None,
    default_track: str | None = None,
) -> dict:
    if track_name is not None and not isinstance(track_name, str):
        raise BridgeError("track_name must be a string", 400, "bad_request")
    if track_index is not None:
        if isinstance(track_index, bool) or not isinstance(track_index, int) or track_index < 0:
            raise BridgeError("track_index must be a non-negative integer", 400, "bad_request")
    if device_index is not None:
        if isinstance(device_index, bool) or not isinstance(device_index, int) or device_index < 0:
            raise BridgeError("device_index must be a non-negative integer", 400, "bad_request")
    if device_name is not None and not isinstance(device_name, str):
        raise BridgeError("device_name must be a string", 400, "bad_request")

    track = _resolve_interactive_track(track_name, track_index, default_track=default_track)
    fields: dict = {}
    if track is not None:
        fields["trackIndex"] = track["index"]
    if device_index is not None:
        fields["deviceIndex"] = int(device_index)
    if device_name is not None and device_name.strip():
        fields["deviceName"] = device_name
    elif device_index is None:
        fields["deviceIndex"] = 0
    return fields


def get_device_voicing(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
    default_track: str | None = None,
) -> dict:
    """Read device voicing: voices, desiredVoices, softVoiceLimit, mono mode, retrigger."""
    query = _device_fields(track_name, track_index, device_index, device_name, default_track)
    res = bridge_request("GET", "/v1/5.2/device/voicing", query=query, timeout=30)
    return canonical_ok({"voicing": res.get("voicing", {})})


def _clean_enum(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise BridgeError(f"{field} must be a non-empty string", 400, "bad_request")
    return value.strip()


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
    default_track: str | None = None,
) -> dict:
    """Set device voicing (Voices, mono mode, Retrigger, Note priority).

    `voices` is the user-visible Inspector value (1..64). `voice_mode` accepts
    Wyl enum names such as ALTERNATING_VOICES or TRUE_MONO. `retrigger` accepts
    BwI names such as NEVER, ON_NOTE_ON, ALWAYS. `note_priority` accepts UmB
    names such as LAST. Pass apply=False for a dry run.
    """
    body = _device_fields(track_name, track_index, device_index, device_name, default_track)
    changed = False
    if voices is not None:
        if isinstance(voices, bool) or not isinstance(voices, int) or not (1 <= voices <= 64):
            raise BridgeError("voices must be an integer in 1..64", 400, "bad_request")
        body["voices"] = int(voices)
        changed = True
    if voice_mode is not None:
        body["voiceMode"] = _clean_enum(voice_mode, "voice_mode")
        changed = True
    if retrigger is not None:
        body["retrigger"] = _clean_enum(retrigger, "retrigger")
        changed = True
    if note_priority is not None:
        body["notePriority"] = _clean_enum(note_priority, "note_priority")
        changed = True
    if not changed:
        raise BridgeError(
            "at least one of voices, voice_mode, retrigger, note_priority is required",
            400,
            "bad_request",
        )
    if not isinstance(apply, bool):
        raise BridgeError("apply must be a boolean", 400, "bad_request")
    body["apply"] = apply
    if label is not None and str(label).strip():
        body["label"] = str(label)

    res = bridge_request("POST", "/v1/5.2/device/voicing", body=body, timeout=30)
    out = {
        "apply": res.get("apply", apply),
        "applied": res.get("applied", []),
        "warnings": res.get("warnings", []),
    }
    if res.get("before") is not None:
        out["before"] = res.get("before")
    if res.get("after") is not None:
        out["after"] = res.get("after")
    verification = "verified" if res.get("verified") else "acknowledged"
    return canonical_ok(out, verification=verification)


def inspect_device_modulation(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
    param_filter: str | None = None,
    include_parameters: bool = True,
    default_track: str | None = None,
) -> dict:
    """List modulation sources/mappings and (optionally) device parameters."""
    query = _device_fields(track_name, track_index, device_index, device_name, default_track)
    if param_filter is not None and str(param_filter).strip():
        query["paramFilter"] = str(param_filter)
    query["includeParameters"] = "true" if include_parameters else "false"
    res = bridge_request("GET", "/v1/5.2/device/modulation", query=query, timeout=30)
    out = {
        "sourceCount": res.get("sourceCount", 0),
        "sources": res.get("sources", []),
    }
    if include_parameters:
        out["parameters"] = res.get("parameters", [])
    return canonical_ok(out)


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
    default_track: str | None = None,
) -> dict:
    """Create or update a modulation mapping (e.g. VELOCITY -> CUTOFF raw 3.0 st).

    `amount` is the raw mapping amount in the target's modulation units, not a
    normalized 0..1 value; posting the same source/target updates the existing
    mapping in place, and amount=0 zeroes it while keeping the mapping.

    Select the source by `source_index` or `source_short` (respecting duplicates
    such as multiple VELOCITY expressions — the bridge errors with
    ambiguous_source and asks for an index). Select the target by
    `parameter_index` or `parameter_key`; when a key matches multiple parameters
    (e.g. CUTOFF), pass `parameter_index` from inspect_device_modulation, and
    re-inspect after mapping changes because the parameter list can reorder.
    Pass apply=False for a dry run.
    """
    if source_index is None and (source_short is None or not str(source_short).strip()):
        raise BridgeError("source_index or source_short is required", 400, "bad_request")
    if source_index is not None:
        if isinstance(source_index, bool) or not isinstance(source_index, int) or source_index < 0:
            raise BridgeError("source_index must be a non-negative integer", 400, "bad_request")
    if parameter_index is None and (parameter_key is None or not str(parameter_key).strip()):
        raise BridgeError("parameter_key or parameter_index is required", 400, "bad_request")
    if parameter_index is not None:
        if (
            isinstance(parameter_index, bool)
            or not isinstance(parameter_index, int)
            or parameter_index < 0
        ):
            raise BridgeError(
                "parameter_index must be a non-negative integer", 400, "bad_request"
            )
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
        raise BridgeError("amount must be a finite number", 400, "bad_request")
    if not isinstance(apply, bool):
        raise BridgeError("apply must be a boolean", 400, "bad_request")

    body = _device_fields(track_name, track_index, device_index, device_name, default_track)
    if source_index is not None:
        body["sourceIndex"] = int(source_index)
    elif source_short is not None:
        body["sourceShort"] = str(source_short).strip()
    if parameter_index is not None:
        body["parameterIndex"] = int(parameter_index)
    else:
        body["parameterKey"] = str(parameter_key).strip()
    body["amount"] = float(amount)
    body["apply"] = apply
    if transfer is not None and str(transfer).strip():
        body["transfer"] = str(transfer).strip()
    if label is not None and str(label).strip():
        body["label"] = str(label)

    res = bridge_request("POST", "/v1/5.2/device/modulation", body=body, timeout=30)
    out = {
        "apply": res.get("apply", apply),
        "sourceIndex": res.get("sourceIndex"),
        "source": res.get("source", ""),
        "parameter": res.get("parameter", {}),
        "amount": res.get("amount"),
        "before": res.get("before", []),
    }
    if res.get("after") is not None:
        out["after"] = res.get("after")
    if res.get("created") is not None:
        out["created"] = res.get("created")
    if res.get("method") is not None:
        out["method"] = res.get("method")
    if res.get("warnings") is not None:
        out["warnings"] = res.get("warnings")
    verification = "verified" if res.get("verified") else "acknowledged"
    return canonical_ok(out, verification=verification)
