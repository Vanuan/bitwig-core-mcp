"""Bitwig 5.2 SHA-gated audio-event reflection tools.

Thin MCP-layer wrappers over the bridge's experimental ``/v1/5.2/`` endpoints.
They keep the low-level HTTP contract in the bridge and expose four focused
tools:

* ``list_arranger_clips``              -> GET  /v1/5.2/arranger/clips
* ``inspect_audio_events``             -> GET  /v1/5.2/clip/audio-events
* ``set_audio_stretch_and_tempo``      -> POST /v1/5.2/clip/audio-events
* ``edit_audio_event_mix_and_fades``   -> POST /v1/5.2/clip/audio-events

Write tools accept the optimistic ``guard`` object returned by the read tools
(snake_case ``expected_*`` keys), auto-populate missing guards from a prior
read, and surface bridge warnings at the top level of the MCP response.
"""

from __future__ import annotations

import math

from .bridge import BridgeError, bridge_request, resolve_track
from .core import canonical_ok

# MCP snake_case guard key -> bridge camelCase request key.
GUARD_TO_BRIDGE = {
    "expected_clip_name": "expectedClipName",
    "expected_sample_name": "expectedSampleName",
    "expected_start_beat": "expectedStartBeat",
    "expected_length_beats": "expectedLengthBeats",
    "expected_bpm": "expectedBpm",
    "expected_mode": "expectedMode",
    "expected_warp_points": "expectedWarpPoints",
    "expected_event_count": "expectedEventCount",
}


def _finite_number(value, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    number = float(value)
    if not math.isfinite(number):
        raise BridgeError(f"{name} must be a finite number", 400, "bad_request")
    if positive and number <= 0.0:
        raise BridgeError(f"{name} must be > 0", 400, "bad_request")
    return number


def _non_negative_int(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise BridgeError(f"{name} must be a non-negative integer", 400, "bad_request")
    return value


def _translate_error(error: BridgeError) -> BridgeError:
    """Turn bridge safety-rail errors into explicit, actionable messages."""
    code = error.code or ""
    if code in ("reflection_unavailable", "native_unavailable"):
        return BridgeError(
            "Bitwig 5.2 audio-event reflection is unavailable for this Bitwig build. "
            "The bridge is SHA-256 gated to Bitwig 5.2 and fails closed after a host "
            "update until the 5.2 class map is re-validated.",
            error.status,
            code,
        )
    if code == "precondition_failed":
        return BridgeError(
            "Guarded write refused: the target clip changed or did not match the "
            "expected guard. Re-list/inspect and retry with fresh guard values. "
            f"{error}",
            error.status,
            code,
        )
    if code == "multi_event_clip":
        return BridgeError(
            "Clip has multiple audio events. Pass event_index to target one event or "
            "all_events=true to edit every event explicitly. "
            f"{error}",
            error.status,
            code,
        )
    if code == "warp_points_collapse":
        return BridgeError(
            "Set Event Tempo would replace more than two warp markers with a linear "
            "two-anchor map. Inspect the warp markers first and pass "
            "allow_warp_collapse=true only if that loss is intended. "
            f"{error}",
            error.status,
            code,
        )
    if code == "curve_overwrite_required":
        return BridgeError(
            "Event has a multi-point expression curve; writing a constant would erase "
            "it. Pass overwrite_curves=true to replace the curve explicitly. "
            f"{error}",
            error.status,
            code,
        )
    if code == "clip_overlap":
        return BridgeError(
            "Moving or resizing the clip would overlap a sibling clip on the same "
            "Arrangement lane. Re-list the lane and choose non-overlapping bounds, or "
            "pass allow_overlap=true only if the overlap is intended. "
            f"{error}",
            error.status,
            code,
        )
    return error


def _bridge_call(method: str, path: str, **kwargs) -> dict:
    try:
        return bridge_request(method, path, **kwargs)
    except BridgeError as error:
        raise _translate_error(error) from None


def _resolve_target(
    track_name: str | None,
    track_index: int | None,
    slot: int | None,
    clip_index: int | None,
    arranger_selected: bool,
) -> tuple[dict, str, int | None, int | None]:
    if arranger_selected and (slot is not None or clip_index is not None):
        raise BridgeError(
            "arranger_selected cannot be combined with slot or clip_index",
            400,
            "bad_request",
        )
    if slot is not None and clip_index is not None:
        raise BridgeError("slot and clip_index are mutually exclusive", 400, "bad_request")
    if arranger_selected:
        return {"arranger": True}, "arranger_selected", None, None
    if clip_index is not None:
        ci = _non_negative_int(clip_index, "clip_index")
        if track_name is None and track_index is None:
            raise BridgeError(
                "track_name or track_index is required with clip_index",
                400,
                "bad_request",
            )
        track, _ = resolve_track(track_name, track_index)
        return (
            {"trackIndex": track["index"], "clipIndex": ci},
            "arranger_clip",
            track["index"],
            ci,
        )
    if slot is not None:
        si = _non_negative_int(slot, "slot")
        track, _ = resolve_track(track_name, track_index)
        return {"trackIndex": track["index"], "slot": si}, "launcher", track["index"], None
    raise BridgeError("slot, clip_index, or arranger_selected is required", 400, "bad_request")


def _guard_from_event(event: dict) -> dict:
    guard: dict = {}
    tempo = event.get("tempo")
    if isinstance(tempo, (int, float)) and math.isfinite(float(tempo)):
        guard["expected_bpm"] = float(tempo)
    mode = event.get("mode")
    if mode:
        guard["expected_mode"] = str(mode)
    warp_points = event.get("warpPoints")
    if isinstance(warp_points, int) and warp_points >= 0:
        guard["expected_warp_points"] = warp_points
    sample_name = event.get("sampleName")
    if sample_name:
        guard["expected_sample_name"] = str(sample_name)
    return guard


def _guard_from_clip(clip: dict) -> dict:
    guard: dict = {}
    name = clip.get("name")
    if name is not None:
        guard["expected_clip_name"] = str(name)
    sample_name = clip.get("sampleName")
    if sample_name:
        guard["expected_sample_name"] = str(sample_name)
    for key, guard_key in (
        ("startBeat", "expected_start_beat"),
        ("lengthBeats", "expected_length_beats"),
        ("tempo", "expected_bpm"),
    ):
        value = clip.get(key)
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            guard[guard_key] = float(value)
    mode = clip.get("mode")
    if mode:
        guard["expected_mode"] = str(mode)
    warp_points = clip.get("warpPoints")
    if isinstance(warp_points, int) and warp_points >= 0:
        guard["expected_warp_points"] = warp_points
    event_count = clip.get("eventCount")
    if isinstance(event_count, int) and event_count >= 0:
        guard["expected_event_count"] = event_count
    return guard


def _guards_from_events(
    events: list[dict],
    target_kind: str,
    track_index: int | None,
    clip_index: int | None,
) -> dict:
    guard: dict = {"expected_event_count": len(events)}
    if events:
        guard.update(_guard_from_event(events[0]))
    if target_kind == "arranger_clip" and track_index is not None and clip_index is not None:
        listing = _bridge_call(
            "GET", "/v1/5.2/arranger/clips", query={"trackIndex": track_index}, timeout=30
        )
        for track in listing.get("tracks", []):
            found = False
            for clip in track.get("clips", []):
                if clip.get("clipIndex") != clip_index:
                    continue
                clip_guard = _guard_from_clip(clip)
                for key, value in clip_guard.items():
                    guard.setdefault(key, value)
                found = True
                break
            if found:
                break
    return guard


def _auto_guards(
    query: dict,
    target_kind: str,
    track_index: int | None,
    clip_index: int | None,
) -> tuple[dict, dict]:
    """Read the target first and build snake_case ``expected_*`` guards."""
    response = _bridge_call("GET", "/v1/5.2/clip/audio-events", query=query, timeout=30)
    events = response.get("before") or []
    return _guards_from_events(events, target_kind, track_index, clip_index), response


def _merge_guards(auto_guard: dict, explicit: dict) -> dict:
    merged = dict(auto_guard)
    for key, value in explicit.items():
        if value is not None:
            merged[key] = value
    return merged


def _bridge_guards(guard: dict) -> dict:
    return {
        GUARD_TO_BRIDGE[key]: value
        for key, value in guard.items()
        if key in GUARD_TO_BRIDGE
    }


def _with_warnings(payload: dict, warnings: list | None) -> dict:
    payload["warnings"] = list(warnings or [])
    return payload


def list_arranger_clips(
    track_name: str | None = None,
    track_index: int | None = None,
    group_child_name: str | None = None,
    group_child_index: int | None = None,
    flat_name: str | None = None,
    flat_index: int | None = None,
    include_events: bool = False,
) -> dict:
    """List Arrangement clips through the 5.2 reflection endpoint.

    Read-only. ``clip_index`` is the read-time lane index; re-list after any edit
    that adds, removes, or reorders clips. Each clip includes a compact ``guard``
    object that can be passed back to the write tools.

    Selectors: visible ``track_name``/``track_index``; hidden group children via
    ``group_child_name``/``group_child_index``; or any flat-bank track via
    ``flat_name``/``flat_index``. Use only one selector family.
    """
    selector_families = [
        track_name is not None or track_index is not None,
        group_child_name is not None or group_child_index is not None,
        flat_name is not None or flat_index is not None,
    ]
    if sum(1 for selected in selector_families if selected) > 1:
        raise BridgeError(
            "pass only one of track_name/track_index, group_child_name/group_child_index, "
            "or flat_name/flat_index",
            400,
            "bad_request",
        )
    query: dict = {}
    if group_child_name is not None or group_child_index is not None:
        if group_child_name is not None:
            if not isinstance(group_child_name, str) or not group_child_name.strip():
                raise BridgeError("group_child_name must be a non-empty string", 400, "bad_request")
            query["groupChildName"] = group_child_name.strip()
        if group_child_index is not None:
            query["groupChildIndex"] = _non_negative_int(group_child_index, "group_child_index")
    elif flat_name is not None or flat_index is not None:
        if flat_name is not None:
            if not isinstance(flat_name, str) or not flat_name.strip():
                raise BridgeError("flat_name must be a non-empty string", 400, "bad_request")
            query["flatName"] = flat_name.strip()
        if flat_index is not None:
            query["flatIndex"] = _non_negative_int(flat_index, "flat_index")
    elif track_name is not None or track_index is not None:
        if track_index is not None:
            _non_negative_int(track_index, "track_index")
        track, _ = resolve_track(track_name, track_index)
        query["trackIndex"] = track["index"]
    if include_events:
        query["includeEvents"] = "true"
    res = _bridge_call("GET", "/v1/5.2/arranger/clips", query=query, timeout=30)

    clips: list[dict] = []
    for track in res.get("tracks", []):
        for clip in track.get("clips", []):
            entry = {
                "trackIndex": track.get("trackIndex"),
                "trackName": track.get("trackName", ""),
                "clipIndex": clip.get("clipIndex"),
                "clipClass": clip.get("clipClass"),
                "audio": bool(clip.get("audio", False)),
                "name": clip.get("name", "") or "",
                "sampleName": clip.get("sampleName", "") or "",
                "displayName": clip.get("displayName", "") or "",
                "startBeat": clip.get("startBeat"),
                "endBeat": clip.get("endBeat"),
                "lengthBeats": clip.get("lengthBeats"),
                "playStartBeat": clip.get("playStartBeat"),
                "playStopBeat": clip.get("playStopBeat"),
                "loopStartBeat": clip.get("loopStartBeat"),
                "loopEndBeat": clip.get("loopEndBeat"),
                "loopLengthBeats": clip.get("loopLengthBeats"),
                "loopEnabled": clip.get("loopEnabled"),
                "guard": _guard_from_clip(clip),
            }
            if clip.get("audio"):
                entry.update(
                    {
                        "eventCount": clip.get("eventCount"),
                        "mode": clip.get("mode"),
                        "tempo": clip.get("tempo"),
                        "warpPoints": clip.get("warpPoints"),
                        "raw": clip.get("raw"),
                        "reverse": clip.get("reverse"),
                    }
                )
            if include_events and "events" in clip:
                entry["events"] = clip["events"]
            if "error" in clip:
                entry["error"] = clip["error"]
            clips.append(entry)
    return canonical_ok({"clipCount": len(clips), "clips": clips})


def inspect_audio_events(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
) -> dict:
    """Read audio events for a Launcher slot or Arrangement clip (read-only)."""
    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    guard, res = _auto_guards(query, target_kind, resolved_track, resolved_clip)
    events = res.get("before") or []
    payload = canonical_ok(
        {
            "target": res.get("target"),
            "targetSelector": query,
            "clipClass": res.get("clipClass"),
            "eventCount": len(events),
            "guard": guard,
            "events": events,
        }
    )
    return _with_warnings(payload, res.get("warnings"))


def set_audio_stretch_and_tempo(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    tempo: float | None = None,
    mode: str | None = None,
    keep_end: bool = True,
    preserve_formants: bool | None = None,
    preserve_transients_mode: str | None = None,
    onset_threshold: float | None = None,
    event_index: int | None = None,
    all_events: bool = False,
    allow_warp_collapse: bool = False,
    dry_run: bool = False,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> dict:
    """Set stretch mode/tempo and common warp flags with optimistic guards.

    Pass the ``expected_*`` fields from ``list_arranger_clips`` or
    ``inspect_audio_events`` when targeting Arrangement clips. Omitting them
    falls back to an immediate pre-write read, which only covers the
    server-side GET-to-POST race and does not detect a stale model read.
    """
    if event_index is not None:
        _non_negative_int(event_index, "event_index")
    fields: dict = {}
    if tempo is not None:
        tempo_f = _finite_number(tempo, "tempo")
        if not (20.0 <= tempo_f <= 9999.0):
            raise BridgeError("tempo must be in 20..9999", 400, "bad_request")
        fields["tempo"] = tempo_f
        fields["keepEnd"] = bool(keep_end)
    if mode is not None:
        if not isinstance(mode, str) or not mode.strip():
            raise BridgeError("mode must be a non-empty string", 400, "bad_request")
        fields["mode"] = mode
    if preserve_formants is not None:
        fields["preserveFormants"] = bool(preserve_formants)
    if preserve_transients_mode is not None:
        if not isinstance(preserve_transients_mode, str):
            raise BridgeError("preserve_transients_mode must be a string", 400, "bad_request")
        fields["preserveTransientsMode"] = preserve_transients_mode
    if onset_threshold is not None:
        fields["onsetThreshold"] = _finite_number(onset_threshold, "onset_threshold")
    if not fields:
        raise BridgeError(
            "at least one of tempo, mode, preserve_formants, "
            "preserve_transients_mode, or onset_threshold is required",
            400,
            "bad_request",
        )

    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    auto_guard, _ = _auto_guards(query, target_kind, resolved_track, resolved_clip)
    guard = _merge_guards(
        auto_guard,
        {
            "expected_clip_name": expected_clip_name,
            "expected_sample_name": expected_sample_name,
            "expected_start_beat": expected_start_beat,
            "expected_length_beats": expected_length_beats,
            "expected_bpm": expected_bpm,
            "expected_mode": expected_mode,
            "expected_warp_points": expected_warp_points,
            "expected_event_count": expected_event_count,
        },
    )

    body = dict(query)
    body.update(_bridge_guards(guard))
    body.update(fields)
    body["apply"] = not dry_run
    if event_index is not None:
        body["eventIndex"] = event_index
    if all_events:
        body["allEvents"] = True
    if allow_warp_collapse:
        body["allowWarpCollapse"] = True

    res = _bridge_call("POST", "/v1/5.2/clip/audio-events", body=body, timeout=30)
    verification = (
        "verified"
        if (not dry_run and res.get("verified"))
        else "acknowledged"
    )
    payload = canonical_ok(
        {
            "target": res.get("target"),
            "targetSelector": query,
            "clipClass": res.get("clipClass"),
            "apply": bool(res.get("apply")),
            "eventIndexes": res.get("eventIndexes", []),
            "guard": guard,
            "verified": bool(res.get("verified", False)),
            "undo": res.get("undo"),
            "before": res.get("before", []),
            "after": res.get("after", []),
        },
        verification=verification,
    )
    return _with_warnings(payload, res.get("warnings"))


def edit_audio_event_mix_and_fades(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    event_index: int | None = None,
    all_events: bool = False,
    gain_db: float | None = None,
    transpose: float | None = None,
    pan: float | None = None,
    reverse: bool | None = None,
    fade_in_beats: float | None = None,
    fade_out_beats: float | None = None,
    fade_in_shape: str | None = None,
    fade_out_shape: str | None = None,
    start_beat: float | None = None,
    length_beats: float | None = None,
    content_start_beat: float | None = None,
    sample_stop_time: float | None = None,
    sample_stop_fade_time: float | None = None,
    overwrite_curves: bool = False,
    dry_run: bool = False,
    label: str | None = None,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> dict:
    """Edit mix/fade/timing/trim fields with optimistic guards.

    Pass the ``expected_*`` fields from ``list_arranger_clips`` or
    ``inspect_audio_events`` when targeting Arrangement clips. Omitting them
    falls back to an immediate pre-write read, which only covers the
    server-side GET-to-POST race and does not detect a stale model read.
    """
    if event_index is not None:
        _non_negative_int(event_index, "event_index")
    fields = {
        "gainDb": gain_db,
        "transpose": transpose,
        "pan": pan,
        "reverse": reverse,
        "fadeInTime": fade_in_beats,
        "fadeOutTime": fade_out_beats,
        "fadeInShape": fade_in_shape,
        "fadeOutShape": fade_out_shape,
        "startBeat": start_beat,
        "lengthBeats": length_beats,
        "contentStartBeat": content_start_beat,
        "sampleStopTime": sample_stop_time,
        "sampleStopFadeTime": sample_stop_fade_time,
    }
    body_fields = {k: v for k, v in fields.items() if v is not None}
    if not body_fields:
        raise BridgeError(
            "at least one audio-event field is required "
            "(stretch/tempo edits use set_audio_stretch_and_tempo)",
            400,
            "bad_request",
        )

    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    auto_guard, _ = _auto_guards(query, target_kind, resolved_track, resolved_clip)
    guard = _merge_guards(
        auto_guard,
        {
            "expected_clip_name": expected_clip_name,
            "expected_sample_name": expected_sample_name,
            "expected_start_beat": expected_start_beat,
            "expected_length_beats": expected_length_beats,
            "expected_bpm": expected_bpm,
            "expected_mode": expected_mode,
            "expected_warp_points": expected_warp_points,
            "expected_event_count": expected_event_count,
        },
    )

    body = dict(query)
    body.update(_bridge_guards(guard))
    body.update(body_fields)
    body["apply"] = not dry_run
    if event_index is not None:
        body["eventIndex"] = event_index
    if all_events:
        body["allEvents"] = True
    if overwrite_curves:
        body["overwriteCurves"] = True
    if label is not None and label.strip():
        body["label"] = label

    res = _bridge_call("POST", "/v1/5.2/clip/audio-events", body=body, timeout=30)
    verification = (
        "verified"
        if (not dry_run and res.get("verified"))
        else "acknowledged"
    )
    payload = canonical_ok(
        {
            "target": res.get("target"),
            "targetSelector": query,
            "clipClass": res.get("clipClass"),
            "apply": bool(res.get("apply")),
            "eventIndexes": res.get("eventIndexes", []),
            "guard": guard,
            "verified": bool(res.get("verified", False)),
            "undo": res.get("undo"),
            "before": res.get("before", []),
            "after": res.get("after", []),
        },
        verification=verification,
    )
    return _with_warnings(payload, res.get("warnings"))


# ---------------------------------------------------------------------------
# 5.2 clip-container reflection (timeline bounds, loop/play region, name)
# ---------------------------------------------------------------------------

def _container_guard(clip: dict) -> dict:
    guard: dict = {}
    name = clip.get("name")
    if name is not None:
        guard["expected_clip_name"] = str(name)
    sample_name = clip.get("sampleName")
    if sample_name:
        guard["expected_sample_name"] = str(sample_name)
    for key, guard_key in (
        ("startBeat", "expected_start_beat"),
        ("lengthBeats", "expected_length_beats"),
        ("tempo", "expected_bpm"),
    ):
        value = clip.get(key)
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            guard[guard_key] = float(value)
    mode = clip.get("mode")
    if mode:
        guard["expected_mode"] = str(mode)
    warp_points = clip.get("warpPoints")
    if isinstance(warp_points, int) and warp_points >= 0:
        guard["expected_warp_points"] = warp_points
    event_count = clip.get("eventCount")
    if isinstance(event_count, int) and event_count >= 0:
        guard["expected_event_count"] = event_count
    return guard


def _container_auto_guards(
    query: dict, target_kind: str, track_index: int | None, clip_index: int | None
) -> tuple[dict, dict]:
    response = _bridge_call("GET", "/v1/5.2/clip/container", query=query, timeout=30)
    clip = response.get("clip") or {}
    guard = _container_guard(clip)
    if target_kind == "arranger_clip" and track_index is not None and clip_index is not None:
        # Prefer the full listing guard (sample/tempo/event fields) when available.
        try:
            listing = _bridge_call(
                "GET", "/v1/5.2/arranger/clips", query={"trackIndex": track_index}, timeout=30
            )
            for track in listing.get("tracks", []):
                for item in track.get("clips", []):
                    if item.get("clipIndex") != clip_index:
                        continue
                    for key, value in _guard_from_clip(item).items():
                        guard.setdefault(key, value)
                    break
        except BridgeError:
            pass
    return guard, response


def _inspect_clip_container_reflection(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
) -> dict:
    """Read the 5.2 reflection clip-container for a Launcher slot or Arrangement clip."""
    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    guard, res = _container_auto_guards(query, target_kind, resolved_track, resolved_clip)
    payload = canonical_ok(
        {
            "target": res.get("target"),
            "targetSelector": query,
            "clipIndex": res.get("clipIndex"),
            "clipClass": res.get("clipClass"),
            "clip": res.get("clip"),
            "guard": guard,
        }
    )
    return _with_warnings(payload, res.get("warnings"))


def _edit_clip_container_reflection(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    timeline_start_beat: float | None = None,
    timeline_length_beats: float | None = None,
    timeline_end_beat: float | None = None,
    play_start_beat: float | None = None,
    play_stop_beat: float | None = None,
    loop_start_beat: float | None = None,
    loop_length_beats: float | None = None,
    loop_enabled: bool | None = None,
    name: str | None = None,
    allow_overlap: bool = False,
    dry_run: bool = False,
    label: str | None = None,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> dict:
    """Edit clip-container bounds, play/loop region and name via 5.2 reflection.

    ``timeline_start_beat`` moves the Arrangement clip; ``play_start_beat`` /
    ``play_stop_beat`` set the clip's playback region; ``loop_start_beat`` /
    ``loop_length_beats`` set the loop region; ``timeline_length_beats`` resizes
    the clip. Audio-event ``content_start_beat`` lives in
    ``edit_audio_event_mix_and_fades``. Moving/resizing refuses to overlap a
    sibling clip on the same lane unless ``allow_overlap=true``. After a move
    that reorders the lane, re-list via ``list_arranger_clips`` before chaining.
    """
    fields: dict = {}
    if timeline_start_beat is not None:
        v = _finite_number(timeline_start_beat, "timeline_start_beat")
        if v < 0.0:
            raise BridgeError("timeline_start_beat must be >= 0", 400, "bad_request")
        fields["startBeat"] = v
    if timeline_length_beats is not None:
        fields["lengthBeats"] = _finite_number(
            timeline_length_beats, "timeline_length_beats", positive=True
        )
    if timeline_end_beat is not None:
        fields["endBeat"] = _finite_number(
            timeline_end_beat, "timeline_end_beat", positive=True
        )
    if timeline_length_beats is not None and timeline_end_beat is not None:
        raise BridgeError(
            "timeline_length_beats and timeline_end_beat are mutually exclusive",
            400,
            "bad_request",
        )
    if play_start_beat is not None:
        v = _finite_number(play_start_beat, "play_start_beat")
        if v < 0.0:
            raise BridgeError("play_start_beat must be >= 0", 400, "bad_request")
        fields["playStart"] = v
    if play_stop_beat is not None:
        fields["playStop"] = _finite_number(play_stop_beat, "play_stop_beat", positive=True)
    if loop_start_beat is not None:
        v = _finite_number(loop_start_beat, "loop_start_beat")
        if v < 0.0:
            raise BridgeError("loop_start_beat must be >= 0", 400, "bad_request")
        fields["loopStart"] = v
    if loop_length_beats is not None:
        fields["loopLength"] = _finite_number(
            loop_length_beats, "loop_length_beats", positive=True
        )
    if loop_enabled is not None:
        if not isinstance(loop_enabled, bool):
            raise BridgeError("loop_enabled must be a boolean", 400, "bad_request")
        fields["loopEnabled"] = loop_enabled
    if name is not None:
        if not isinstance(name, str):
            raise BridgeError("name must be a string", 400, "bad_request")
        fields["name"] = name
    if not fields:
        raise BridgeError(
            "at least one clip-container field is required "
            "(timeline_start_beat, timeline_length_beats, timeline_end_beat, "
            "play_start_beat, play_stop_beat, loop_start_beat, loop_length_beats, "
            "loop_enabled, name)",
            400,
            "bad_request",
        )

    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    auto_guard, _ = _container_auto_guards(query, target_kind, resolved_track, resolved_clip)
    guard = _merge_guards(
        auto_guard,
        {
            "expected_clip_name": expected_clip_name,
            "expected_sample_name": expected_sample_name,
            "expected_start_beat": expected_start_beat,
            "expected_length_beats": expected_length_beats,
            "expected_bpm": expected_bpm,
            "expected_mode": expected_mode,
            "expected_warp_points": expected_warp_points,
            "expected_event_count": expected_event_count,
        },
    )

    body = dict(query)
    body.update(_bridge_guards(guard))
    body.update(fields)
    body["apply"] = not dry_run
    if allow_overlap:
        body["allowOverlap"] = True
    if label is not None and label.strip():
        body["label"] = label

    res = _bridge_call("POST", "/v1/5.2/clip/container", body=body, timeout=30)
    verification = "verified" if (not dry_run and res.get("verified")) else "acknowledged"
    payload = canonical_ok(
        {
            "target": res.get("target"),
            "targetSelector": query,
            "clipClass": res.get("clipClass"),
            "apply": bool(res.get("apply")),
            "clipIndex": res.get("clipIndex"),
            "previousClipIndex": res.get("previousClipIndex"),
            "guard": guard,
            "verified": bool(res.get("verified", False)),
            "undo": res.get("undo"),
            "before": res.get("before"),
            "after": res.get("after"),
        },
        verification=verification,
    )
    return _with_warnings(payload, res.get("warnings"))


# ---------------------------------------------------------------------------
# Unified clip-container routing (public API where possible, 5.2 reflection
# when timeline bounds / unselected Arrangement / full guards are required)
# ---------------------------------------------------------------------------

def _public_clip_raw(target_kind: str, query: dict) -> dict:
    if target_kind == "arranger_selected":
        return _bridge_call("GET", "/v1/arranger/clip", timeout=30)
    return _bridge_call("GET", "/v1/clip/properties", query=query, timeout=30)


def _normalize_public_clip(raw: dict) -> dict:
    name = raw.get("name")
    name = "" if name is None else str(name)
    loop_start = raw.get("loopStart")
    loop_length = raw.get("loopLength")
    loop_end = None
    if isinstance(loop_start, (int, float)) and isinstance(loop_length, (int, float)):
        if math.isfinite(float(loop_start)) and math.isfinite(float(loop_length)):
            loop_end = float(loop_start) + float(loop_length)
    return {
        "exists": bool(raw.get("exists", True)),
        "clipClass": None,
        "audio": None,
        "name": name,
        "sampleName": "",
        "displayName": name,
        "startBeat": None,
        "endBeat": None,
        "lengthBeats": None,
        "playStartBeat": raw.get("playStart"),
        "playStopBeat": raw.get("playStop"),
        "loopStartBeat": loop_start,
        "loopEndBeat": loop_end,
        "loopLengthBeats": loop_length,
        "loopEnabled": raw.get("loopEnabled"),
    }


def _public_clip_guard(clip: dict) -> dict:
    guard: dict = {}
    name = clip.get("name")
    if name is not None:
        guard["expected_clip_name"] = str(name)
    return guard


def _public_target_kind(target_kind: str) -> str:
    return "arranger_cursor" if target_kind == "arranger_selected" else "launcher"


def inspect_clip_container(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
) -> dict:
    """Inspect a clip container, falling back to the public API if reflection is unavailable.

    Unselected Arrangement clips always use 5.2 reflection. Launcher slots and
    the selected Arrangement clip try reflection for full bounds and fall back to
    the public-API endpoints when the SHA-gated 5.2 reflection layer is disabled.
    """
    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    if target_kind == "arranger_clip":
        return _inspect_clip_container_reflection(
            track_name=track_name,
            track_index=track_index,
            slot=slot,
            clip_index=clip_index,
            arranger_selected=arranger_selected,
        )
    try:
        return _inspect_clip_container_reflection(
            track_name=track_name,
            track_index=track_index,
            slot=slot,
            clip_index=clip_index,
            arranger_selected=arranger_selected,
        )
    except BridgeError as error:
        if (error.code or "") not in ("reflection_unavailable", "native_unavailable"):
            raise
        raw = _public_clip_raw(target_kind, query)
        clip = _normalize_public_clip(raw)
        payload = canonical_ok(
            {
                "target": _public_target_kind(target_kind),
                "targetSelector": query,
                "clipIndex": None,
                "clipClass": None,
                "clip": clip,
                "guard": _public_clip_guard(clip),
            }
        )
        return _with_warnings(payload, raw.get("warnings"))


def _edit_clip_container_public(
    query: dict,
    target_kind: str,
    *,
    play_start_beat: float | None,
    play_stop_beat: float | None,
    loop_start_beat: float | None,
    loop_length_beats: float | None,
    loop_enabled: bool | None,
    name: str | None,
    expected_clip_name: str | None,
    dry_run: bool,
) -> dict:
    fields: dict = {}
    if play_start_beat is not None:
        v = _finite_number(play_start_beat, "play_start_beat")
        if v < 0.0:
            raise BridgeError("play_start_beat must be >= 0", 400, "bad_request")
        fields["playStart"] = v
    if play_stop_beat is not None:
        fields["playStop"] = _finite_number(play_stop_beat, "play_stop_beat", positive=True)
    if loop_start_beat is not None:
        v = _finite_number(loop_start_beat, "loop_start_beat")
        if v < 0.0:
            raise BridgeError("loop_start_beat must be >= 0", 400, "bad_request")
        fields["loopStart"] = v
    if loop_length_beats is not None:
        fields["loopLength"] = _finite_number(
            loop_length_beats, "loop_length_beats", positive=True
        )
    if loop_enabled is not None:
        if not isinstance(loop_enabled, bool):
            raise BridgeError("loop_enabled must be a boolean", 400, "bad_request")
        fields["loopEnabled"] = loop_enabled
    if name is not None:
        if not isinstance(name, str):
            raise BridgeError("name must be a string", 400, "bad_request")
        fields["name"] = name
    if not fields:
        raise BridgeError(
            "at least one clip-container field is required "
            "(play_start_beat, play_stop_beat, loop_start_beat, loop_length_beats, "
            "loop_enabled, name)",
            400,
            "bad_request",
        )

    before_raw = _public_clip_raw(target_kind, query)
    before = _normalize_public_clip(before_raw)
    if expected_clip_name is not None:
        actual = str(before.get("name") or "")
        if str(expected_clip_name) != actual:
            raise BridgeError(
                "Guarded write refused: the target clip changed or did not match the "
                "expected guard. Re-inspect and retry with fresh guard values. "
                f"expected_clip_name '{expected_clip_name}' does not match clip name '{actual}'",
                409,
                "precondition_failed",
            )
    target = _public_target_kind(target_kind)
    if dry_run:
        payload = canonical_ok(
            {
                "target": target,
                "targetSelector": query,
                "clipClass": None,
                "apply": False,
                "clipIndex": None,
                "previousClipIndex": None,
                "guard": _public_clip_guard(before),
                "verified": False,
                "undo": None,
                "before": before,
                "after": before,
            },
            verification="acknowledged",
        )
        return _with_warnings(payload, [])

    if target_kind == "arranger_selected":
        res = _bridge_call("POST", "/v1/arranger/clip", body=fields, timeout=30)
    else:
        body = dict(query)
        body.update(fields)
        res = _bridge_call("POST", "/v1/clip/properties", body=body, timeout=30)
    after = _normalize_public_clip(res)
    verified = bool(res.get("verified", False))
    payload = canonical_ok(
        {
            "target": target,
            "targetSelector": query,
            "clipClass": None,
            "apply": True,
            "clipIndex": None,
            "previousClipIndex": None,
            "guard": _public_clip_guard(before),
            "verified": verified,
            "undo": None,
            "before": before,
            "after": after,
        },
        verification="verified" if verified else "acknowledged",
    )
    return _with_warnings(payload, res.get("warnings"))


def edit_clip_container(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    timeline_start_beat: float | None = None,
    timeline_length_beats: float | None = None,
    timeline_end_beat: float | None = None,
    play_start_beat: float | None = None,
    play_stop_beat: float | None = None,
    loop_start_beat: float | None = None,
    loop_length_beats: float | None = None,
    loop_enabled: bool | None = None,
    name: str | None = None,
    allow_overlap: bool = False,
    dry_run: bool = False,
    label: str | None = None,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> dict:
    """Edit clip-container fields, routing to the public API or 5.2 reflection.

    Launcher slots and the selected Arrangement clip use the public-API endpoints
    (no SHA gate) when only play/loop/name fields are requested. Unselected
    Arrangement clips, timeline move/resize fields, overlap override, and full
    audio-event guards require the 5.2 reflection endpoint.
    """
    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    other_guards = any(
        v is not None
        for v in (
            expected_sample_name,
            expected_start_beat,
            expected_length_beats,
            expected_bpm,
            expected_mode,
            expected_warp_points,
            expected_event_count,
        )
    )
    requires_reflection = (
        target_kind == "arranger_clip"
        or clip_index is not None
        or timeline_start_beat is not None
        or timeline_length_beats is not None
        or timeline_end_beat is not None
        or allow_overlap
        or other_guards
    )
    if requires_reflection:
        return _edit_clip_container_reflection(
            track_name=track_name,
            track_index=track_index,
            slot=slot,
            clip_index=clip_index,
            arranger_selected=arranger_selected,
            timeline_start_beat=timeline_start_beat,
            timeline_length_beats=timeline_length_beats,
            timeline_end_beat=timeline_end_beat,
            play_start_beat=play_start_beat,
            play_stop_beat=play_stop_beat,
            loop_start_beat=loop_start_beat,
            loop_length_beats=loop_length_beats,
            loop_enabled=loop_enabled,
            name=name,
            allow_overlap=allow_overlap,
            dry_run=dry_run,
            label=label,
            expected_clip_name=expected_clip_name,
            expected_sample_name=expected_sample_name,
            expected_start_beat=expected_start_beat,
            expected_length_beats=expected_length_beats,
            expected_bpm=expected_bpm,
            expected_mode=expected_mode,
            expected_warp_points=expected_warp_points,
            expected_event_count=expected_event_count,
        )
    return _edit_clip_container_public(
        query,
        target_kind,
        play_start_beat=play_start_beat,
        play_stop_beat=play_stop_beat,
        loop_start_beat=loop_start_beat,
        loop_length_beats=loop_length_beats,
        loop_enabled=loop_enabled,
        name=name,
        expected_clip_name=expected_clip_name,
        dry_run=dry_run,
    )
