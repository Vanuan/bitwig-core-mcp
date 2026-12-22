"""Read-only clip length analysis and safe overhang trimming.

``analyze_clip_lengths`` reconciles Bitwig's clip/event model with the real
audio stream decoded to EOF and the last audible 50 ms RMS window in playback
order.
``trim_arranger_clip_to_audio`` is a dry-run-first wrapper that only shortens
an unlooped Arrangement clip via ``edit_clip_container``.
"""

from __future__ import annotations

import math
import os
import subprocess
from typing import Literal

import numpy as np
import soundfile as sf

from .audio_events import (
    _resolve_target,
    edit_clip_container,
    inspect_audio_events,
    inspect_clip_container,
)
from .bridge import BridgeError, bridge_request
from .core import canonical_ok

_DECODE_CACHE: dict[tuple, dict] = {}
_DB_FLOOR = -240.0
_AUDIBLE_FRAME_SEC = 0.05


# ---------------------------------------------------------------------------
# Audio decoding to true EOF
# ---------------------------------------------------------------------------

def _frame_rms(block: np.ndarray, frame_len: int) -> np.ndarray:
    """Per-frame RMS across all samples/channels for a complete-frame array."""
    channels = block.shape[1]
    usable = block[: (len(block) // frame_len) * frame_len]
    frames = usable.reshape(-1, frame_len, channels)
    return np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=(1, 2)))


def _scan_soundfile(path: str, threshold_linear: float) -> dict:
    with sf.SoundFile(path) as handle:
        sample_rate = int(handle.samplerate)
        channels = int(handle.channels)
        if sample_rate <= 0 or channels <= 0:
            raise ValueError("invalid audio stream")
        frame_len = max(1, int(round(_AUDIBLE_FRAME_SEC * sample_rate)))
        total_frames = 0
        frame_index = 0
        first_audible_sec: float | None = None
        last_audible_sec: float | None = None
        leftover = np.zeros((0, channels), dtype="float32")
        block_size = 65536

        while True:
            block = handle.read(block_size, dtype="float32", always_2d=True)
            if len(block) == 0:
                break
            read_len = len(block)
            total_frames += read_len
            if len(leftover):
                block = np.concatenate((leftover, block), axis=0)
            complete = len(block) // frame_len
            if complete > 0:
                rms = _frame_rms(block, frame_len)
                hits = np.flatnonzero(rms > threshold_linear)
                if hits.size:
                    if first_audible_sec is None:
                        first_audible_sec = (frame_index + int(hits[0])) * frame_len / sample_rate
                    last_frame = frame_index + int(hits[-1])
                    last_audible_sec = min(
                        total_frames / sample_rate + len(block) / sample_rate,
                        (last_frame + 1) * frame_len / sample_rate,
                    )
                frame_index += complete
                leftover = block[complete * frame_len :].copy()
            else:
                leftover = block.copy()

        duration = total_frames / sample_rate
        # Ignore a trailing partial frame on normal-length files so an EOF pop/click
        # cannot mask a silent tail. Only analyze an incomplete frame when the whole
        # file is shorter than one window.
        if len(leftover) > 0 and frame_index == 0:
            rms = float(np.sqrt(np.mean(leftover.astype(np.float64) ** 2)))
            if rms > threshold_linear:
                tail_start = (total_frames - len(leftover)) / sample_rate
                if first_audible_sec is None:
                    first_audible_sec = tail_start
                last_audible_sec = duration
        if first_audible_sec is not None:
            first_audible_sec = max(0.0, min(duration, first_audible_sec))
        if last_audible_sec is not None:
            last_audible_sec = max(0.0, min(duration, last_audible_sec))
        return {
            "engine": "soundfile",
            "sample_rate": sample_rate,
            "channels": channels,
            "decoded_frames": total_frames,
            "true_decoded_duration_sec": duration,
            "first_audible_sec": first_audible_sec,
            "last_audible_forward_sec": last_audible_sec,
        }


def _scan_ffmpeg(path: str, threshold_linear: float) -> dict:
    sample_rate = 48000
    frame_len = max(1, int(round(_AUDIBLE_FRAME_SEC * sample_rate)))
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        path,
        "-map",
        "0:a:0",
        "-f",
        "f32le",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-",
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None
    total_frames = 0
    frame_index = 0
    first_audible_sec: float | None = None
    last_audible_sec: float | None = None
    leftover = np.zeros(0, dtype="float32")
    try:
        while True:
            raw = proc.stdout.read(65536 * 4)
            if not raw:
                break
            usable = len(raw) - (len(raw) % 4)
            if usable <= 0:
                continue
            samples = np.frombuffer(raw[:usable], dtype="<f4")
            total_frames += len(samples)
            if len(leftover):
                samples = np.concatenate((leftover, samples))
            complete = len(samples) // frame_len
            if complete > 0:
                frames = samples[: complete * frame_len].reshape(complete, frame_len)
                rms = np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1))
                hits = np.flatnonzero(rms > threshold_linear)
                if hits.size:
                    if first_audible_sec is None:
                        first_audible_sec = (frame_index + int(hits[0])) * frame_len / sample_rate
                    last_frame = frame_index + int(hits[-1])
                    last_audible_sec = (last_frame + 1) * frame_len / sample_rate
                frame_index += complete
                leftover = samples[complete * frame_len :].copy()
            else:
                leftover = samples.copy()
    finally:
        proc.stdout.close()
        stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        if proc.stderr:
            proc.stderr.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg failed ({code}): {stderr.strip()[:300]}")
    duration = total_frames / sample_rate
    if len(leftover) > 0 and frame_index == 0:
        rms = float(np.sqrt(np.mean(leftover.astype(np.float64) ** 2)))
        if rms > threshold_linear:
            tail_start = (total_frames - len(leftover)) / sample_rate
            if first_audible_sec is None:
                first_audible_sec = tail_start
            last_audible_sec = duration
    if first_audible_sec is not None:
        first_audible_sec = max(0.0, min(duration, first_audible_sec))
    if last_audible_sec is not None:
        last_audible_sec = max(0.0, min(duration, last_audible_sec))
    return {
        "engine": "ffmpeg",
        "sample_rate": sample_rate,
        "channels": 1,
        "decoded_frames": total_frames,
        "true_decoded_duration_sec": duration,
        "first_audible_sec": first_audible_sec,
        "last_audible_forward_sec": last_audible_sec,
    }


def _decode_stats(path: str, threshold_db: float) -> dict:
    """Decode the audio stream to EOF and cache duration/audibility stats."""
    try:
        st = os.stat(path)
    except OSError as error:
        raise BridgeError(
            f"sourceFilePath is not readable: {path} ({error})",
            404,
            "unreadable_source_path",
        ) from None
    key = (path, st.st_mtime_ns, st.st_size, round(float(threshold_db), 3))
    cached = _DECODE_CACHE.get(key)
    if cached is not None:
        return dict(cached)

    threshold_linear = 10.0 ** (max(float(threshold_db), _DB_FLOOR) / 20.0)
    errors: list[str] = []
    try:
        stats = _scan_soundfile(path, threshold_linear)
    except Exception as sf_error:
        errors.append(f"soundfile: {sf_error}")
        try:
            stats = _scan_ffmpeg(path, threshold_linear)
        except Exception as ff_error:
            errors.append(f"ffmpeg: {ff_error}")
            raise BridgeError(
                "could not decode audio source: " + "; ".join(errors),
                422,
                "unreadable_source_path",
            ) from None
    stats["path"] = path
    _DECODE_CACHE[key] = stats
    return dict(stats)


def _last_audible_sec(stats: dict, reverse: bool, tail_margin_sec: float) -> float:
    duration = float(stats.get("true_decoded_duration_sec") or 0.0)
    if duration <= 0.0:
        return 0.0
    if reverse:
        first = stats.get("first_audible_sec")
        if first is None:
            base = 0.0
        else:
            base = max(0.0, duration - float(first))
    else:
        last = stats.get("last_audible_forward_sec")
        base = 0.0 if last is None else float(last)
    value = base + max(0.0, float(tail_margin_sec))
    return min(duration, max(0.0, value))


# ---------------------------------------------------------------------------
# Beat/timeline projection
# ---------------------------------------------------------------------------

def _finite(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _seconds_to_warp_beat(seconds: float, warps: list[dict], fallback_bpm: float) -> float:
    points: list[tuple[float, float]] = []
    for item in warps or []:
        if not isinstance(item, dict):
            continue
        sec = _finite(item.get("seconds"))
        beat = _finite(item.get("beat"))
        if sec is not None and beat is not None:
            points.append((sec, beat))
    if len(points) >= 2:
        points.sort(key=lambda p: p[0])
        # Collapse duplicate second timestamps while keeping a usable slope.
        compact: list[tuple[float, float]] = []
        for sec, beat in points:
            if compact and abs(sec - compact[-1][0]) < 1e-12:
                compact[-1] = (sec, beat)
            else:
                compact.append((sec, beat))
        points = compact
        if len(points) >= 2:
            segments = [
                (points[i], points[i + 1])
                for i in range(len(points) - 1)
                if points[i + 1][0] > points[i][0]
            ]
            if segments:
                for (s0, b0), (s1, b1) in segments:
                    if s0 <= seconds <= s1:
                        return b0 + (b1 - b0) * (seconds - s0) / (s1 - s0)
                if seconds < segments[0][0][0]:
                    (s0, b0), (s1, b1) = segments[0]
                else:
                    (s0, b0), (s1, b1) = segments[-1]
                return b0 + (b1 - b0) * (seconds - s0) / (s1 - s0)
    if len(points) == 1:
        sec, beat = points[0]
        return beat + (seconds - sec) * fallback_bpm / 60.0
    return seconds * fallback_bpm / 60.0


def _project_seconds(
    event: dict,
    seconds: float,
    project_bpm: float,
) -> dict:
    """Project source seconds into clip-local and Arrangement timeline beats."""
    content_start = _finite(event.get("contentStartBeat"))
    if content_start is None:
        content_start = 0.0
    event_start = _finite(event.get("startBeat"))
    if event_start is None:
        event_start = 0.0
    event_end = _finite(event.get("endBeat"))
    mode = str(event.get("mode") or "").upper()
    raw = bool(event.get("raw")) or mode == "RAW"
    clamped_by_sample_stop = False
    if raw:
        effective_seconds = seconds
        sample_stop = _finite(event.get("sampleStopTime"))
        if sample_stop is not None and sample_stop > 0.0 and effective_seconds > sample_stop:
            effective_seconds = sample_stop
            clamped_by_sample_stop = True
        unclamped_warp = seconds * project_bpm / 60.0
        effective_warp = effective_seconds * project_bpm / 60.0
    else:
        fallback_bpm = _finite(event.get("tempo")) or project_bpm
        unclamped_warp = _seconds_to_warp_beat(seconds, event.get("warps") or [], fallback_bpm)
        effective_warp = unclamped_warp

    unclamped_clip = unclamped_warp - content_start + event_start
    effective_clip = effective_warp - content_start + event_start
    clamped_by_event_end = False
    if event_end is not None and effective_clip > event_end:
        effective_clip = event_end
        clamped_by_event_end = True
    return {
        "clip_local_beats": effective_clip,
        "clip_local_beats_unclamped": unclamped_clip,
        "clamped_by_event_end": clamped_by_event_end,
        "clamped_by_sample_stop": clamped_by_sample_stop,
        "clamped": clamped_by_event_end or clamped_by_sample_stop,
    }


def _timeline_end(container: dict, clip_local_beat: float) -> float:
    container_start = _finite(container.get("startBeat")) or 0.0
    play_start = _finite(container.get("playStartBeat")) or 0.0
    return container_start + (clip_local_beat - play_start)


def _length_entry(
    clip_local_beats: float | None,
    clip_local_unclamped: float | None,
    container: dict,
    project_bpm: float,
    *,
    clamped: bool = False,
) -> dict:
    if clip_local_beats is None:
        return {
            "clip_local_beats": None,
            "clip_local_beats_unclamped": None,
            "timeline_end_beat": None,
            "timeline_end_beat_unclamped": None,
            "timeline_duration_sec": None,
            "clamped": False,
        }
    unclamped = clip_local_beats if clip_local_unclamped is None else clip_local_unclamped
    timeline_end = _timeline_end(container, clip_local_beats)
    timeline_unclamped = _timeline_end(container, unclamped)
    return {
        "clip_local_beats": clip_local_beats,
        "clip_local_beats_unclamped": unclamped,
        "timeline_end_beat": timeline_end,
        "timeline_end_beat_unclamped": timeline_unclamped,
        "timeline_duration_sec": timeline_end * 60.0 / project_bpm,
        "clamped": clamped,
    }


# ---------------------------------------------------------------------------
# Target/project metadata
# ---------------------------------------------------------------------------

def _transport_meta() -> tuple[float, str | None]:
    try:
        session = bridge_request("GET", "/v1/session", timeout=15)
        transport = session.get("transport") or {}
        tempo = _finite(transport.get("tempo"))
        if tempo and tempo > 0:
            return tempo, transport.get("timeSignature")
    except Exception:
        pass
    try:
        health = bridge_request("GET", "/v1/health", timeout=10)
        transport = health.get("transport") or {}
        tempo = _finite(transport.get("tempo"))
        if tempo and tempo > 0:
            return tempo, transport.get("timeSignature")
    except Exception:
        pass
    raise BridgeError("could not read project tempo from the bridge", 503, "bridge_unavailable")


def _track_end_beat(
    target_kind: str,
    resolved_track: int | None,
) -> float | None:
    track_index = resolved_track
    if target_kind == "arranger_selected":
        try:
            selected = bridge_request("GET", "/v1/arranger/clip", timeout=15)
            track_index = selected.get("trackIndex")
        except Exception:
            return None
    if target_kind not in ("arranger_clip", "arranger_selected") or track_index is None:
        return None
    try:
        listing = bridge_request(
            "GET",
            "/v1/5.2/arranger/clips",
            query={"trackIndex": int(track_index)},
            timeout=30,
        )
    except Exception:
        return None
    for track in listing.get("tracks", []):
        value = _finite(track.get("trackEndBeat"))
        if value is not None:
            return value
    return None


def _build_guard(clip: dict, events: list[dict]) -> dict:
    guard: dict = {}
    name = clip.get("name")
    if name is not None:
        guard["expected_clip_name"] = str(name)
    sample_name = clip.get("sampleName")
    if not sample_name and events:
        sample_name = events[0].get("sampleName")
    if sample_name:
        guard["expected_sample_name"] = str(sample_name)
    start = _finite(clip.get("startBeat"))
    if start is not None:
        guard["expected_start_beat"] = start
    length = _finite(clip.get("lengthBeats"))
    if length is not None:
        guard["expected_length_beats"] = length
    if events:
        first = events[0]
        tempo = _finite(first.get("tempo"))
        if tempo is not None:
            guard["expected_bpm"] = tempo
        mode = first.get("mode")
        if mode:
            guard["expected_mode"] = str(mode)
        warps = first.get("warpPoints")
        if isinstance(warps, int) and warps >= 0:
            guard["expected_warp_points"] = warps
    guard["expected_event_count"] = len(events)
    return guard


# ---------------------------------------------------------------------------
# Public analysis + trim tools
# ---------------------------------------------------------------------------

def analyze_clip_lengths(
    track_name: str | None = None,
    track_index: int | None = None,
    slot: int | None = None,
    clip_index: int | None = None,
    arranger_selected: bool = False,
    silence_threshold_db: float = -60.0,
    tail_margin_sec: float = 0.25,
    snap_beats: float | None = 4.0,
) -> dict:
    """Compare clip bounds, Bitwig event bounds, decoded EOF, and audible tails."""
    if isinstance(silence_threshold_db, bool) or not isinstance(silence_threshold_db, (int, float)):
        raise BridgeError("silence_threshold_db must be a finite number", 400, "bad_request")
    if not math.isfinite(float(silence_threshold_db)):
        raise BridgeError("silence_threshold_db must be a finite number", 400, "bad_request")
    if isinstance(tail_margin_sec, bool) or not isinstance(tail_margin_sec, (int, float)):
        raise BridgeError("tail_margin_sec must be a finite number", 400, "bad_request")
    tail_margin = float(tail_margin_sec)
    if not math.isfinite(tail_margin) or tail_margin < 0.0:
        raise BridgeError("tail_margin_sec must be >= 0", 400, "bad_request")
    snap: float | None
    if snap_beats is None:
        snap = None
    else:
        if isinstance(snap_beats, bool) or not isinstance(snap_beats, (int, float)):
            raise BridgeError("snap_beats must be null or a finite number > 0", 400, "bad_request")
        snap = float(snap_beats)
        if not math.isfinite(snap) or snap <= 0.0:
            raise BridgeError("snap_beats must be null or a finite number > 0", 400, "bad_request")

    query, target_kind, resolved_track, resolved_clip = _resolve_target(
        track_name, track_index, slot, clip_index, arranger_selected
    )
    container_payload = inspect_clip_container(
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
    )
    container_data = container_payload.get("data") or {}
    clip = dict(container_data.get("clip") or {})
    events_payload = inspect_audio_events(
        track_name=track_name,
        track_index=track_index,
        slot=slot,
        clip_index=clip_index,
        arranger_selected=arranger_selected,
    )
    events_data = events_payload.get("data") or {}
    events = list(events_data.get("events") or [])

    project_bpm, time_signature = _transport_meta()

    warnings: list[dict] = []
    unsafe_reasons: list[str] = []
    if clip.get("loopEnabled") is True:
        unsafe_reasons.append("clip_is_looped")
    if not events:
        unsafe_reasons.append("events_empty")

    event_rows: list[dict] = []
    event_projections: list[dict] = []
    for idx, event in enumerate(events):
        source_path = event.get("sourceFilePath")
        declared = _finite(event.get("sourceDuration"))
        reverse = bool(event.get("reverse"))
        stats: dict | None = None
        decode_error: str | None = None
        if not isinstance(source_path, str) or not source_path.strip():
            if "missing_source_path" not in unsafe_reasons:
                unsafe_reasons.append("missing_source_path")
            warnings.append(
                {
                    "code": "missing_source_path",
                    "eventIndex": idx,
                    "message": "audio event has no readable sourceFilePath; cannot decode its source audio",
                }
            )
        else:
            try:
                stats = _decode_stats(source_path, float(silence_threshold_db))
            except BridgeError as error:
                decode_error = str(error)
                if "unreadable_source_path" not in unsafe_reasons:
                    unsafe_reasons.append("unreadable_source_path")
                warnings.append(
                    {
                        "code": "unreadable_source_path",
                        "eventIndex": idx,
                        "message": decode_error,
                    }
                )
        if stats is not None:
            true_duration = float(stats["true_decoded_duration_sec"])
            last_audible = _last_audible_sec(stats, reverse, tail_margin)
            mismatch = bool(declared is not None and abs(declared - true_duration) > 0.5)
            if mismatch:
                warnings.append(
                    {
                        "code": "header_duration_mismatch",
                        "eventIndex": idx,
                        "message": (
                            f"declared sourceDuration {declared:.3f}s differs from true decoded "
                            f"duration {true_duration:.3f}s; Bitwig still holds a phantom internal "
                            "sourceDuration on corrupt VBR MP3s, so trimming cleans the timeline/"
                            "silence but converting the source to WAV is the permanent fix"
                        ),
                    }
                )
            true_projection = _project_seconds(event, true_duration, project_bpm)
            audible_projection = _project_seconds(event, last_audible, project_bpm)
            event_projections.append(
                {
                    "true": true_projection,
                    "audible": audible_projection,
                    "true_duration": true_duration,
                    "last_audible": last_audible,
                }
            )
            event_rows.append(
                {
                    "eventIndex": idx,
                    "sampleName": event.get("sampleName") or "",
                    "sourceFilePath": source_path,
                    "declaredSourceDurationSec": declared,
                    "trueDecodedDurationSec": true_duration,
                    "lastAudibleSec": last_audible,
                    "headerDurationMismatch": mismatch,
                    "mode": event.get("mode"),
                    "reverse": reverse,
                    "trueDecoded": {
                        "clipLocalBeats": true_projection["clip_local_beats"],
                        "clipLocalBeatsUnclamped": true_projection["clip_local_beats_unclamped"],
                        "timelineEndBeat": _timeline_end(clip, true_projection["clip_local_beats"]),
                        "clamped": true_projection["clamped"],
                    },
                    "audible": {
                        "clipLocalBeats": audible_projection["clip_local_beats"],
                        "clipLocalBeatsUnclamped": audible_projection["clip_local_beats_unclamped"],
                        "timelineEndBeat": _timeline_end(clip, audible_projection["clip_local_beats"]),
                        "clamped": audible_projection["clamped"],
                    },
                }
            )
        else:
            event_rows.append(
                {
                    "eventIndex": idx,
                    "sampleName": event.get("sampleName") or "",
                    "sourceFilePath": source_path if isinstance(source_path, str) else None,
                    "declaredSourceDurationSec": declared,
                    "trueDecodedDurationSec": None,
                    "lastAudibleSec": None,
                    "headerDurationMismatch": False,
                    "mode": event.get("mode"),
                    "reverse": reverse,
                    "error": decode_error,
                }
            )

    container_start = _finite(clip.get("startBeat"))
    container_length = _finite(clip.get("lengthBeats"))
    play_start = _finite(clip.get("playStartBeat"))
    if play_start is None:
        play_start = 0.0
    if container_start is None:
        container_start = 0.0
    if container_length is not None:
        container_entry = _length_entry(
            play_start + container_length,
            play_start + container_length,
            clip,
            project_bpm,
        )
    else:
        container_entry = _length_entry(None, None, clip, project_bpm)

    model_clip_local = None
    for event in events:
        end = _finite(event.get("endBeat"))
        if end is not None and (model_clip_local is None or end > model_clip_local):
            model_clip_local = end
    model_entry = _length_entry(model_clip_local, model_clip_local, clip, project_bpm)

    if event_projections:
        def _aggregate(key: str) -> tuple[float, float, bool]:
            eff_vals = [p[key]["clip_local_beats"] for p in event_projections]
            unc_vals = [p[key]["clip_local_beats_unclamped"] for p in event_projections]
            clamped = any(p[key]["clamped"] for p in event_projections)
            return max(eff_vals), max(unc_vals), clamped

        true_eff, true_unc, true_clamped = _aggregate("true")
        audible_eff, audible_unc, audible_clamped = _aggregate("audible")
        true_entry = _length_entry(
            true_eff, true_unc, clip, project_bpm, clamped=true_clamped
        )
        audible_entry = _length_entry(
            audible_eff, audible_unc, clip, project_bpm, clamped=audible_clamped
        )
    else:
        true_entry = _length_entry(None, None, clip, project_bpm)
        audible_entry = _length_entry(None, None, clip, project_bpm)

    lengths = {
        "container": container_entry,
        "model_events": model_entry,
        "true_decoded": true_entry,
        "audible": audible_entry,
    }

    def _trim_rec(clip_local_beats: float | None) -> dict | None:
        if clip_local_beats is None or container_length is None:
            return None
        target_length = clip_local_beats - play_start
        exact = {
            "timeline_length_beats": target_length,
            "clip_local_beats": clip_local_beats,
            "overhang_beats": container_length - target_length,
        }
        if snap is None:
            snapped = dict(exact)
        else:
            snapped_length = math.ceil((target_length - 1e-9) / snap) * snap
            snapped = {
                "timeline_length_beats": snapped_length,
                "clip_local_beats": play_start + snapped_length,
                "overhang_beats": container_length - snapped_length,
            }
        return {"exact": exact, "snapped": snapped, "snap_beats": snap}

    recommended_trim = {
        "audible": _trim_rec(audible_entry.get("clip_local_beats")),
        "decoded_eof": _trim_rec(true_entry.get("clip_local_beats")),
    }

    if not unsafe_reasons and any(
        lengths[name].get("clip_local_beats") is None
        for name in ("true_decoded", "audible")
    ):
        unsafe_reasons.append("missing_decode_stats")

    safe_to_trim = len(unsafe_reasons) == 0
    guard = _build_guard(clip, events)
    track_end_beat = _track_end_beat(target_kind, resolved_track)

    data = {
        "target": target_kind,
        "targetSelector": query,
        "project_bpm": project_bpm,
        "time_signature": time_signature,
        "track_end_beat": track_end_beat,
        "container": {
            "start_beat": clip.get("startBeat"),
            "end_beat": clip.get("endBeat"),
            "length_beats": clip.get("lengthBeats"),
            "play_start_beat": clip.get("playStartBeat"),
            "play_stop_beat": clip.get("playStopBeat"),
            "loop_start_beat": clip.get("loopStartBeat"),
            "loop_length_beats": clip.get("loopLengthBeats"),
            "loop_enabled": clip.get("loopEnabled"),
        },
        "lengths": lengths,
        "events": event_rows,
        "safe_to_trim": safe_to_trim,
        "unsafe_reasons": unsafe_reasons,
        "recommended_trim": recommended_trim,
        "warnings": warnings,
        "guard": guard,
    }
    payload = canonical_ok(data)
    payload["warnings"] = warnings
    return payload


def trim_arranger_clip_to_audio(
    track_index: int,
    clip_index: int,
    mode: Literal["audible", "decoded_eof"] = "audible",
    silence_threshold_db: float = -60.0,
    tail_margin_sec: float = 0.25,
    snap_beats: float | None = 4.0,
    dry_run: bool = True,
    expected_clip_name: str | None = None,
    expected_sample_name: str | None = None,
    expected_start_beat: float | None = None,
    expected_length_beats: float | None = None,
    expected_bpm: float | None = None,
    expected_mode: str | None = None,
    expected_warp_points: int | None = None,
    expected_event_count: int | None = None,
) -> dict:
    """Dry-run-first overhang trim for an unlooped Arrangement audio clip."""
    if isinstance(track_index, bool) or not isinstance(track_index, int) or track_index < 0:
        raise BridgeError("track_index must be a non-negative integer", 400, "bad_request")
    if isinstance(clip_index, bool) or not isinstance(clip_index, int) or clip_index < 0:
        raise BridgeError("clip_index must be a non-negative integer", 400, "bad_request")
    if mode not in ("audible", "decoded_eof"):
        raise BridgeError("mode must be audible or decoded_eof", 400, "bad_request")

    analysis = analyze_clip_lengths(
        track_index=track_index,
        clip_index=clip_index,
        silence_threshold_db=silence_threshold_db,
        tail_margin_sec=tail_margin_sec,
        snap_beats=snap_beats,
    )
    data = analysis.get("data") or {}
    guard = dict(data.get("guard") or {})
    overrides = {
        "expected_clip_name": expected_clip_name,
        "expected_sample_name": expected_sample_name,
        "expected_start_beat": expected_start_beat,
        "expected_length_beats": expected_length_beats,
        "expected_bpm": expected_bpm,
        "expected_mode": expected_mode,
        "expected_warp_points": expected_warp_points,
        "expected_event_count": expected_event_count,
    }
    for key, value in overrides.items():
        if value is not None:
            guard[key] = value

    current_length = _finite((data.get("container") or {}).get("length_beats"))
    recommended = (data.get("recommended_trim") or {}).get(mode) or {}
    rec_key = "snapped" if snap_beats is not None else "exact"
    selected = recommended.get(rec_key) or {}
    target_length = _finite(selected.get("timeline_length_beats"))

    base = {
        "mode": mode,
        "dry_run": bool(dry_run),
        "safe_to_trim": bool(data.get("safe_to_trim")),
        "unsafe_reasons": list(data.get("unsafe_reasons") or ()),
        "current_length_beats": current_length,
        "target_length_beats": target_length,
        "trimmed_beats": None,
        "warnings": list(analysis.get("warnings") or data.get("warnings") or ()),
        "guard": guard,
        "container": data.get("container"),
        "recommended_trim": data.get("recommended_trim"),
        "analysis": {
            "project_bpm": data.get("project_bpm"),
            "track_end_beat": data.get("track_end_beat"),
            "lengths": data.get("lengths"),
        },
    }

    if not data.get("safe_to_trim"):
        payload = canonical_ok(
            {
                **base,
                "applied": False,
                "refused": True,
                "reason": "unsafe_to_trim",
            },
            verification="acknowledged",
        )
        payload["warnings"] = base["warnings"]
        return payload

    if target_length is None or target_length <= 0.0:
        payload = canonical_ok(
            {
                **base,
                "applied": False,
                "refused": True,
                "reason": "non_positive_target",
            },
            verification="acknowledged",
        )
        payload["warnings"] = base["warnings"]
        return payload

    if current_length is not None and target_length >= current_length:
        payload = canonical_ok(
            {
                **base,
                "applied": False,
                "refused": True,
                "reason": "no_overhang",
            },
            verification="acknowledged",
        )
        payload["warnings"] = base["warnings"]
        return payload

    trimmed_beats = None if current_length is None else current_length - target_length
    base["trimmed_beats"] = trimmed_beats

    if dry_run:
        payload = canonical_ok(
            {
                **base,
                "applied": False,
                "refused": False,
                "summary": (
                    f"dry run: would trim clip {clip_index} on track {track_index} from "
                    f"{current_length} to {target_length} beats "
                    f"(removing {trimmed_beats} beats, mode={mode})"
                ),
            },
            verification="acknowledged",
        )
        payload["warnings"] = base["warnings"]
        return payload

    edit = edit_clip_container(
        track_index=track_index,
        clip_index=clip_index,
        timeline_length_beats=target_length,
        **guard,
    )
    edit_data = edit.get("data") or {}
    edit_warnings = list(edit.get("warnings") or ())
    payload = canonical_ok(
        {
            **base,
            "applied": True,
            "refused": False,
            "verified": bool(edit_data.get("verified", False)),
            "undo": edit_data.get("undo"),
            "before": edit_data.get("before"),
            "after": edit_data.get("after"),
            "warnings": edit_warnings,
            "note": "Native single-step Bitwig Undo should revert this trim.",
        },
        verification=str(edit.get("verification") or "acknowledged"),
    )
    payload["warnings"] = edit_warnings
    return payload
