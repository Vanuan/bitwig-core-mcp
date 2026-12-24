"""Realtime Arrangement render to WAV via PipeWire/Pulse monitor capture.

Bitwig's public extension API has no offline render endpoint, and its internal
offline-render classes are not exposed to extensions. This module provides a
practical MCP tool: temporarily solo an optional target track, play the requested
Arrangement beat range while capturing the default sink monitor through
``pw-record``, trim to the requested duration, and write a persistent WAV.

The capture is realtime and monitor-based, so other applications playing to the
same sink can contaminate the result. Track mute/solo and transport state are
restored in a finally block.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .bridge import BridgeError, bridge_base, bridge_request, resolve_track
from .core import canonical_ok
from .paths import PathResolutionError, PathResolver

_DEFAULT_SAMPLE_RATE = 48000
_DEFAULT_CHANNELS = 2
_DEFAULT_PRE_ROLL_SEC = 0.3
_DEFAULT_TAIL_SEC = 0.4
_DEFAULT_LATENCY_COMP_MS = 0.0


def _bool(v: Any) -> bool:
    return bool(v)


def _first_env(*names: str) -> str | None:
    for name in names:
        val = os.environ.get(name)
        if val:
            return val
    return None


def _pulse_sink() -> str:
    """Return the default Pulse/PipeWire sink node name."""
    override = _first_env("BITWIG_RENDER_SINK", "BITWIG_RENDER_TARGET", "PULSE_SINK")
    if override:
        return override
    if not shutil.which("pactl"):
        raise BridgeError(
            "pactl is not available; cannot determine the Pulse/PipeWire default sink",
            501,
            "capture_unavailable",
        )
    try:
        info = subprocess.check_output(["pactl", "info"], text=True, timeout=5)
    except Exception as e:
        raise BridgeError(
            f"cannot query Pulse/PipeWire via pactl: {type(e).__name__}: {e}",
            501,
            "capture_unavailable",
        ) from None
    for line in info.splitlines():
        if line.startswith("Default Sink:"):
            sink = line.split(":", 1)[1].strip()
            if sink:
                return sink
    raise BridgeError(
        "no default Pulse/PipeWire sink found; set BITWIG_RENDER_SINK",
        501,
        "capture_unavailable",
    )


def _check_pw_record() -> str:
    binary = shutil.which("pw-record")
    if not binary:
        raise BridgeError(
            "pw-record is not available; install PipeWire tools or set up a capture path",
            501,
            "capture_unavailable",
        )
    return binary


def _set_track_flags(
    track_index: int,
    *,
    mute: bool | None = None,
    solo: bool | None = None,
) -> None:
    body: dict[str, Any] = {"trackIndex": int(track_index)}
    if mute is not None:
        body["mute"] = bool(mute)
    if solo is not None:
        body["solo"] = bool(solo)
    if len(body) == 1:
        raise ValueError("at least one of mute/solo is required")
    bridge_request("POST", "/v1/track/state", body=body, timeout=20)


def _resolve_range(
    session: dict,
    track_name: str | None,
    track_index: int | None,
    start_beats: float,
    end_beats: float | None,
) -> tuple[dict | None, float, float, float]:
    if not isinstance(start_beats, (int, float)) or isinstance(start_beats, bool):
        raise BridgeError("start_beats must be a number", 400, "bad_request")
    start = float(start_beats)
    if not math.isfinite(start) or start < 0:
        raise BridgeError("start_beats must be finite and >= 0", 400, "bad_request")

    target_track: dict | None = None
    if track_name is not None or track_index is not None:
        target_track, session = resolve_track(track_name, track_index)

    if end_beats is not None:
        if not isinstance(end_beats, (int, float)) or isinstance(end_beats, bool):
            raise BridgeError("end_beats must be a number", 400, "bad_request")
        end = float(end_beats)
    else:
        try:
            listed = bridge_request("GET", "/v1/5.2/arranger/clips", timeout=20)
        except BridgeError as e:
            if e.code == "reflection_unavailable" or e.status == 501:
                raise BridgeError(
                    "end_beats was omitted and the 5.2 Arrangement listing endpoint is unavailable; pass end_beats explicitly",
                    400,
                    "bad_request",
                ) from None
            raise
        rows = listed.get("tracks") or []
        if target_track is not None:
            rows = [r for r in rows if r.get("trackIndex") == target_track["index"]]
        ends = []
        for row in rows:
            v = row.get("trackEndBeat")
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                ends.append(float(v))
        if not ends:
            raise BridgeError(
                "end_beats was omitted and no Arrangement clip end was found; pass end_beats explicitly",
                400,
                "bad_request",
            )
        end = max(ends)
    if not math.isfinite(end) or end <= start:
        raise BridgeError("end_beats must be finite and greater than start_beats", 400, "bad_request")
    tempo = float((session.get("transport") or {}).get("tempo") or 0.0)
    if not math.isfinite(tempo) or tempo <= 0:
        raise BridgeError("could not read a valid project tempo", 500, "tempo_unavailable")
    return target_track, start, end, tempo


def _resolve_output(
    output_path: str | None,
    overwrite: bool,
) -> Path:
    resolver = PathResolver(base_url=bridge_base())
    if output_path is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        output_path = f"render-{stamp}.wav"
    try:
        out = resolver.resolve_output_path(output_path, persistent=True)
    except PathResolutionError as e:
        raise BridgeError(str(e), 400, e.code) from None
    if out.exists() and not overwrite:
        raise BridgeError(
            f"Output file already exists: {out}. Pass overwrite=true to replace it.",
            409,
            "file_exists",
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def _read_pw_record(
    proc: subprocess.Popen,
    lock: threading.Lock,
    chunks: list[bytes],
    state: dict,
) -> None:
    assert proc.stdout is not None
    while True:
        chunk = proc.stdout.read(8192)
        if not chunk:
            break
        with lock:
            chunks.append(chunk)
            state["bytes"] = int(state["bytes"]) + len(chunk)
            state["seen"] = True


def render_audio_to_wav(
    output_path: str | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    start_beats: float = 0.0,
    end_beats: float | None = None,
    sample_rate: int = _DEFAULT_SAMPLE_RATE,
    channels: int = _DEFAULT_CHANNELS,
    overwrite: bool = False,
    pre_roll_sec: float = _DEFAULT_PRE_ROLL_SEC,
    tail_sec: float = _DEFAULT_TAIL_SEC,
    latency_comp_ms: float = _DEFAULT_LATENCY_COMP_MS,
    timeout_sec: float | None = None,
    audio_source: str | None = None,
) -> dict:
    """Render an Arrangement beat range to WAV by realtime monitor capture.

    If ``track_name``/``track_index`` is supplied, that track is soloed for the
    capture (and unmuted if muted); other mute/solo flags are restored afterwards.
    With no track selector the current master/solo/mute mix is captured. The
    transport is returned to Arrangement playback before capture (otherwise a
    lingering Launcher scene would play instead of the Arrangement); original
    mute/solo flags and transport position are restored in a finally block.
    """
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or not (8000 <= sample_rate <= 192000):
        raise BridgeError("sample_rate must be an integer in 8000..192000", 400, "bad_request")
    if isinstance(channels, bool) or channels not in (1, 2):
        raise BridgeError("channels must be 1 or 2", 400, "bad_request")
    for label, value in (
        ("pre_roll_sec", pre_roll_sec),
        ("tail_sec", tail_sec),
        ("latency_comp_ms", latency_comp_ms),
    ):
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise BridgeError(f"{label} must be a number", 400, "bad_request")
        if not math.isfinite(float(value)) or float(value) < 0:
            raise BridgeError(f"{label} must be finite and >= 0", 400, "bad_request")
    if timeout_sec is not None:
        if not isinstance(timeout_sec, (int, float)) or isinstance(timeout_sec, bool):
            raise BridgeError("timeout_sec must be a number", 400, "bad_request")
        if not math.isfinite(float(timeout_sec)) or float(timeout_sec) <= 0:
            raise BridgeError("timeout_sec must be finite and > 0", 400, "bad_request")

    session = bridge_request("GET", "/v1/session", timeout=15)
    target_track, start, end, tempo = _resolve_range(
        session, track_name, track_index, start_beats, end_beats
    )
    duration_sec = (end - start) * 60.0 / tempo
    if not math.isfinite(duration_sec) or duration_sec <= 0:
        raise BridgeError("render duration must be > 0", 400, "bad_request")
    if timeout_sec is None:
        timeout_sec = max(10.0, duration_sec * 1.5 + 10.0)

    out_path = _resolve_output(output_path, bool(overwrite))

    sink = audio_source or _pulse_sink()
    pw_record = _check_pw_record()
    frame_bytes = 4 * int(channels)  # f32 samples

    def restore_tracks(changed: dict[int, dict[str, bool]]) -> None:
        for idx, flags in changed.items():
            try:
                _set_track_flags(idx, **flags)
            except Exception:
                # best effort; never mask the capture error
                pass

    changed: dict[int, dict[str, bool]] = {}
    transport_started = False
    original_position = None
    proc: subprocess.Popen | None = None
    reader: threading.Thread | None = None
    chunks: list[bytes] = []
    lock = threading.Lock()
    capture_state: dict[str, Any] = {"bytes": 0, "seen": False}
    warnings: list[str] = []
    capture_error: str | None = None
    mark_frames = 0
    stopped_at: float | None = None

    try:
        health = bridge_request("GET", "/v1/health", timeout=5)
        original_position = float((health.get("transport") or {}).get("positionBeats") or 0.0)
        if target_track is not None:
            target_idx = int(target_track["index"])
            for t in session.get("tracks", []):
                idx = int(t.get("index"))
                if idx == target_idx:
                    if _bool(t.get("mute")):
                        _set_track_flags(idx, mute=False)
                        changed.setdefault(idx, {})["mute"] = True
                    if not _bool(t.get("solo")):
                        _set_track_flags(idx, solo=True)
                        changed.setdefault(idx, {})["solo"] = False
                elif _bool(t.get("solo")):
                    _set_track_flags(idx, solo=False)
                    changed.setdefault(idx, {})["solo"] = True
            warnings.append("target_track_soloed_for_capture")
        else:
            soloed = [int(t["index"]) for t in session.get("tracks", []) if _bool(t.get("solo"))]
            if soloed:
                warnings.append(f"captured_current_solo_state:tracks={soloed}")

        # A lingering Launcher scene would override the Arrangement during playback.
        bridge_request("POST", "/v1/transport", body={"action": "returnToArrangement"}, timeout=10)
        bridge_request("POST", "/v1/transport", body={"action": "stop"}, timeout=10)
        bridge_request(
            "POST",
            "/v1/transport",
            body={"action": "setPosition", "beats": start},
            timeout=10,
        )

        cmd = [
            pw_record,
            "--target",
            sink,
            "-P",
            "stream.capture.sink=true",
            "--rate",
            str(sample_rate),
            "--channels",
            str(channels),
            "--format",
            "f32",
            "--raw",
            "-",
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        reader = threading.Thread(target=_read_pw_record, args=(proc, lock, chunks, capture_state), daemon=True)
        reader.start()

        wait_deadline = time.monotonic() + 4.0
        while not capture_state["seen"] and time.monotonic() < wait_deadline:
            if proc.poll() is not None:
                err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")
                raise BridgeError(f"pw-record exited before capture started: {err.strip()[:300]}", 501, "capture_unavailable")
            time.sleep(0.02)
        if not capture_state["seen"]:
            raise BridgeError("timed out waiting for pw-record to start producing audio", 504, "capture_timeout")

        if pre_roll_sec > 0:
            time.sleep(float(pre_roll_sec))
        with lock:
            mark_frames = int(capture_state["bytes"]) // frame_bytes

        bridge_request("POST", "/v1/transport", body={"action": "play"}, timeout=10)
        transport_started = True
        deadline = time.monotonic() + float(timeout_sec)
        while True:
            tr = bridge_request("GET", "/v1/health", timeout=5).get("transport") or {}
            pos = float(tr.get("positionBeats") or 0.0)
            stopped_at = pos
            if pos >= end - 1e-4:
                break
            if time.monotonic() >= deadline:
                raise BridgeError(
                    f"transport did not reach end_beats={end} within {timeout_sec:.1f}s (last {pos:.3f})",
                    504,
                    "render_timeout",
                )
            time.sleep(0.02)

        bridge_request("POST", "/v1/transport", body={"action": "stop"}, timeout=10)
        transport_started = False
        if tail_sec > 0:
            time.sleep(float(tail_sec))
    except Exception as e:
        capture_error = f"{type(e).__name__}: {e}"
        raise
    finally:
        try:
            bridge_request("POST", "/v1/transport", body={"action": "stop"}, timeout=10)
        except Exception:
            pass
        if original_position is not None:
            try:
                bridge_request(
                    "POST",
                    "/v1/transport",
                    body={"action": "setPosition", "beats": original_position},
                    timeout=10,
                )
            except Exception:
                pass
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if reader is not None:
            reader.join(timeout=2)
        restore_tracks(changed)

    if proc is not None and proc.returncode not in (None, 0, -15) and not capture_state["bytes"]:
        err = (proc.stderr.read() if proc.stderr else b"").decode("utf-8", "replace")
        raise BridgeError(f"pw-record failed: {err.strip()[:300]}", 500, "capture_failed")

    with lock:
        raw = b"".join(chunks)
    usable = len(raw) - (len(raw) % frame_bytes)
    if usable <= 0:
        raise BridgeError("capture produced no audio samples", 500, "capture_failed")
    frames = np.frombuffer(raw[:usable], dtype="<f4").reshape(-1, int(channels))
    total_frames = len(frames)
    desired_frames = max(1, int(round(duration_sec * sample_rate)))
    start_frame = mark_frames + int(round((float(latency_comp_ms) / 1000.0) * sample_rate))
    start_frame = max(0, start_frame)
    take = frames[start_frame : start_frame + desired_frames]
    padded = 0
    if len(take) < desired_frames:
        padded = desired_frames - len(take)
        take = np.concatenate((take, np.zeros((padded, int(channels)), dtype=np.float32)), axis=0)
        warnings.append(f"capture_short_padded:{padded}_frames")
    if len(take) > desired_frames:
        take = take[:desired_frames]
    if len(take) == 0:
        raise BridgeError("capture window contained no samples", 500, "capture_failed")
    peak = float(np.max(np.abs(take))) if len(take) else 0.0
    rms = float(np.sqrt(np.mean(take.astype(np.float64) ** 2))) if len(take) else 0.0
    if peak < 1e-7:
        warnings.append("captured_silence")

    tmp = out_path.with_name(f".{out_path.name}.{os.getpid()}.tmp.wav")
    try:
        sf.write(str(tmp), take, sample_rate, subtype="PCM_24")
        os.replace(tmp, out_path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass

    data = {
        "outputFile": str(out_path),
        "fileName": out_path.name,
        "mode": "realtime_monitor_capture",
        "track": target_track,
        "range": {
            "startBeats": start,
            "endBeats": end,
            "durationBeats": round(end - start, 4),
        },
        "tempo": tempo,
        "durationSec": round(duration_sec, 4),
        "sampleRate": sample_rate,
        "channels": channels,
        "frames": int(len(take)),
        "peak": round(peak, 6),
        "rms": round(rms, 6),
        "capture": {
            "method": "pipewire-monitor",
            "source": sink,
            "preRollSec": float(pre_roll_sec),
            "tailSec": float(tail_sec),
            "latencyCompMs": float(latency_comp_ms),
            "returnedToArrangement": True,
            "markFrame": int(mark_frames),
            "capturedFrames": int(total_frames),
            "paddedFrames": int(padded),
            "stoppedAtBeat": round(float(stopped_at or 0.0), 4),
        },
        "warnings": warnings,
        "note": (
            "Realtime monitor capture; other applications playing to the same sink can be "
            "recorded too. Align with latency_comp_ms if comparing sample-accurately."
        ),
    }
    return canonical_ok(data, verification="verified" if peak > 1e-7 else "acknowledged")
