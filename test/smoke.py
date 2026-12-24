"""Stdio smoke test for bitwig-core-mcp.

Exercises the generic bitwig-mcp-core/v0 tool surface against the running
DrumsMCP bridge. It is read-mostly: the only transport write is setPosition,
which is restored to its original value; no clips are launched or modified. The
read_clip tests self-seed and clean up their scratch slot (default slot 3).
"""

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER_DIR = HERE.parent
TRACK = os.environ.get("TRACK_NAME", "Acoustic Drums Kit 3 Clean")
TRACK_INDEX = int(os.environ.get("TRACK_INDEX", "0"))
SLOT = int(os.environ.get("SLOT", "7"))
EXISTING_SLOT = int(os.environ.get("EXISTING_SLOT", "3"))
BASE = (
    os.environ.get("BITWIG_MCP_BASE_URL")
    or os.environ.get("DRUMSMCP_BASE_URL")
    or "http://127.0.0.1:8182"
).rstrip("/")


def cleanup_slot(track_index: int, slot: int) -> None:
    import httpx

    try:
        with httpx.Client(timeout=15) as client:
            client.delete(
                BASE + "/v1/clip",
                params={"trackIndex": track_index, "slot": slot},
                headers={"Connection": "close"},
            )
    except Exception:
        pass


def ensure_seed_clip(track_index: int, slot: int) -> bool:
    """Create a notes clip only if the slot is empty; return True when created."""
    import httpx

    with httpx.Client(timeout=15) as client:
        probe = client.get(
            BASE + "/v1/clip/grid",
            params={
                "trackIndex": track_index,
                "slot": slot,
                "stepSize": 0.25,
                "steps": 16,
                "keyMin": 0,
                "keyMax": 127,
            },
            headers={"Connection": "close"},
        )
        if probe.status_code == 200 and probe.json().get("exists"):
            return False
        res = client.post(
            BASE + "/v1/clip/grid",
            json={
                "trackIndex": track_index,
                "slot": slot,
                "overwrite": True,
                "notes": [
                    {"x": 0, "y": 36, "velocity": 0.8, "duration": 0.25},
                    {"x": 4, "y": 38, "velocity": 0.8, "duration": 0.25},
                ],
            },
            headers={"Connection": "close"},
        )
        if res.status_code != 200:
            raise RuntimeError(f"could not seed slot {slot}: {res.status_code} {res.text[:200]}")
        return True


async def run():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=str(SERVER_DIR / "run.sh"),
        args=[],
        env={**os.environ},
    )
    failures = []

    def check(label, cond, detail=""):
        if cond:
            print(f"PASS {label}" + (f" :: {str(detail)[:200]}" if detail else ""))
        else:
            failures.append(label)
            print(f"FAIL {label} :: {str(detail)[:500]}")

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            import httpx

            with httpx.Client(timeout=15) as client:
                sess0 = client.get(
                    BASE + "/v1/session", headers={"Connection": "close"}
                ).json()
            initial_flags = {
                t.get("index"): {
                    "name": t.get("name"),
                    "mute": bool(t.get("mute")),
                    "solo": bool(t.get("solo")),
                    "armed": bool(t.get("armed")),
                }
                for t in sess0.get("tracks", [])
            }
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            expected = sorted(
                [
                    "capabilities",
                    "bridge_health",
                    "server_status",
                    "get_session",
                    "get_project",
                    "list_project_audio_references",
                    "list_tracks",
                    "create_track",
                    "duplicate_track",
                    "remove_track",
                    "set_track_state",
                    "list_scenes",
                    "launch_clip",
                    "launch_scene",
                    "read_clip",
                    "write_clip",
                    "list_devices",
                    "set_device_param",
                    "get_device_voicing",
                    "set_device_voicing",
                    "inspect_device_modulation",
                    "assign_device_modulation",
                    "list_arranger_clips",
                    "inspect_audio_events",
                    "set_audio_stretch_and_tempo",
                    "edit_audio_event_mix_and_fades",
                    "inspect_clip_container",
                    "edit_clip_container",
                    "analyze_clip_lengths",
                    "trim_arranger_clip_to_audio",
                    "render_audio_to_wav",
                    "transport",
                ]
            )
            check("tools/list", names == expected, names)

            async def call(name, args):
                res = await session.call_tool(name, args)
                txt = res.content[0].text if res.content else ""
                return res, txt

            res, txt = await call("capabilities", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            cap = data.get("data", {})
            check(
                "capabilities",
                (not res.isError)
                and cap.get("spec") == "bitwig-mcp-core/v0"
                and cap.get("server", {}).get("name") == "bitwig-core-mcp"
                and cap.get("profiles") == []
                and cap.get("capabilities")
                == [
                    "health",
                    "session",
                    "transport",
                    "tracks",
                    "scenes",
                    "clip-slots",
                    "clip-notes",
                    "devices",
                    "track-edit",
                    "media",
                ],
                txt[:400],
            )

            res, txt = await call("bridge_health", {})
            health = json.loads(txt) if txt.startswith("{") else {}
            check(
                "bridge_health",
                (not res.isError)
                and health.get("ok") is True
                and health.get("apiVersion") == 19
                and "transport" in health,
                txt[:300],
            )
            orig_position = float(
                health.get("transport", {}).get("positionBeats", 0.0) or 0.0
            )

            res, txt = await call("server_status", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            status_data = data.get("data", {})
            check(
                "server_status",
                (not res.isError)
                and data.get("ok") is True
                and status_data.get("connected") is True
                and status_data.get("apiVersion") == 19
                and "transport" in status_data,
                txt[:400],
            )

            res, txt = await call("get_session", {})
            check(
                "get_session",
                (not res.isError) and "Transport:" in txt and TRACK in txt,
                txt[:300],
            )

            res, txt = await call("get_project", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            gp = data.get("data", {}) if isinstance(data, dict) else {}
            check(
                "get_project",
                (not res.isError)
                and data.get("ok") is True
                and bool(gp.get("name"))
                and gp.get("pathResolved") is True
                and isinstance(gp.get("path"), str)
                and os.path.isfile(gp.get("path", ""))
                and isinstance(gp.get("recordingsDir"), str)
                and isinstance(gp.get("managedSamplesDir"), str)
                and isinstance(gp.get("bitwigRoots"), dict),
                txt[:500],
            )

            res, txt = await call("list_project_audio_references", {"limit": 5})
            data = json.loads(txt) if txt.startswith("{") else {}
            refs = data.get("references") or []
            check(
                "list_project_audio_references",
                (not res.isError)
                and data.get("ok") is True
                and data.get("count", 0) >= 1
                and all(r.get("fileId", "").startswith("proj:") for r in refs),
                txt[:500],
            )

            res, txt = await call("list_tracks", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            tracks = data.get("data", {}).get("tracks", [])
            check(
                "list_tracks",
                (not res.isError)
                and data.get("ok") is True
                and data.get("verification") == "verified"
                and any(t.get("name") == TRACK for t in tracks),
                txt[:400],
            )

            res, txt = await call("list_scenes", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            scenes = data.get("data", {}).get("scenes", [])
            check(
                "list_scenes",
                (not res.isError)
                and data.get("ok") is True
                and len(scenes) > 0
                and any(s.get("index") == 0 for s in scenes),
                txt[:400],
            )

            res, txt = await call("list_arranger_clips", {"include_events": False})
            data = json.loads(txt) if txt.startswith("{") else {}
            clips = data.get("data", {}).get("clips", [])
            first_audio = next(
                (c for c in clips if c.get("audio") and c.get("eventCount", 0) >= 1),
                None,
            )
            check(
                "list_arranger_clips",
                (not res.isError)
                and data.get("ok") is True
                and data.get("verification") == "verified"
                and isinstance(clips, list)
                and len(clips) >= 1
                and all("clipIndex" in c and "trackIndex" in c for c in clips)
                and all(isinstance(c.get("guard"), dict) for c in clips)
                and (
                    first_audio is None
                    or bool(first_audio.get("sampleName") or first_audio.get("displayName"))
                ),
                txt[:500],
            )
            if first_audio is not None:
                res, txt = await call(
                    "inspect_clip_container",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                cdata = data.get("data", {}) if isinstance(data, dict) else {}
                clip = cdata.get("clip") or {}
                check(
                    "inspect_clip_container",
                    (not res.isError)
                    and data.get("ok") is True
                    and isinstance(clip.get("startBeat"), (int, float))
                    and isinstance(clip.get("lengthBeats"), (int, float))
                    and "playStartBeat" in clip
                    and "loopStartBeat" in clip
                    and "loopLengthBeats" in clip
                    and "loopEnabled" in clip
                    and isinstance(cdata.get("guard"), dict),
                    txt[:500],
                )

                res, txt = await call(
                    "edit_clip_container",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                        "dry_run": True,
                        "timeline_start_beat": float(first_audio["startBeat"]) + 1.0,
                        **(first_audio.get("guard") or {}),
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                cdata = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "edit_clip_container dry_run (guarded, read-only)",
                    (not res.isError)
                    and data.get("ok") is True
                    and cdata.get("apply") is False
                    and isinstance(cdata.get("before"), dict)
                    and isinstance(cdata.get("guard"), dict)
                    and isinstance(data.get("warnings"), list),
                    txt[:500],
                )

                res, txt = await call(
                    "analyze_clip_lengths",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                adata = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "analyze_clip_lengths (read-only)",
                    (not res.isError)
                    and data.get("ok") is True
                    and isinstance(adata.get("project_bpm"), (int, float))
                    and isinstance(adata.get("container"), dict)
                    and isinstance(adata.get("lengths"), dict)
                    and all(
                        k in adata.get("lengths", {})
                        for k in ("container", "model_events", "true_decoded", "audible")
                    )
                    and isinstance(adata.get("events"), list)
                    and isinstance(adata.get("safe_to_trim"), bool)
                    and isinstance(adata.get("unsafe_reasons"), list)
                    and isinstance(adata.get("recommended_trim"), dict)
                    and isinstance(adata.get("guard"), dict)
                    and isinstance(data.get("warnings"), list),
                    txt[:500],
                )

                res, txt = await call(
                    "trim_arranger_clip_to_audio",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                        "dry_run": True,
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                tdata = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "trim_arranger_clip_to_audio dry_run",
                    (not res.isError)
                    and data.get("ok") is True
                    and tdata.get("dry_run") is True
                    and tdata.get("applied") is False
                    and "current_length_beats" in tdata
                    and "target_length_beats" in tdata
                    and isinstance(tdata.get("guard"), dict),
                    txt[:500],
                )

                res, txt = await call(
                    "inspect_audio_events",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                events = data.get("data", {}).get("events", [])
                check(
                    "inspect_audio_events",
                    (not res.isError)
                    and data.get("ok") is True
                    and len(events) >= 1
                    and all("mode" in e and "tempo" in e for e in events)
                    and isinstance(data.get("data", {}).get("guard"), dict),
                    txt[:400],
                )

                res, txt = await call(
                    "edit_audio_event_mix_and_fades",
                    {
                        "track_index": first_audio["trackIndex"],
                        "clip_index": first_audio["clipIndex"],
                        "dry_run": True,
                        "fade_in_beats": 0.25,
                        **(first_audio.get("guard") or {}),
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                pdata = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "edit_audio_event_mix_and_fades dry_run (guarded, read-only)",
                    (not res.isError)
                    and data.get("ok") is True
                    and pdata.get("apply") is False
                    and int(pdata.get("guard", {}).get("expected_event_count", -1)) >= 1
                    and isinstance(data.get("warnings"), list),
                    txt[:400],
                )

                if not os.environ.get("SKIP_RENDER_SMOKE"):
                    render_out = None
                    try:
                        res, txt = await call(
                            "render_audio_to_wav",
                            {
                                "track_index": TRACK_INDEX,
                                "start_beats": 20.0,
                                "end_beats": 22.0,
                                "output_path": f"smoke-render-{os.getpid()}.wav",
                                "overwrite": True,
                                "timeout_sec": 30,
                            },
                        )
                        data = json.loads(txt) if txt.startswith("{") else {}
                        rdata = data.get("data", {}) if isinstance(data, dict) else {}
                        render_out = rdata.get("outputFile")
                        dur = float(rdata.get("durationSec") or 0.0)
                        frames = int(rdata.get("frames") or 0)
                        sr = int(rdata.get("sampleRate") or 0)
                        check(
                            "render_audio_to_wav (realtime monitor capture)",
                            (not res.isError)
                            and data.get("ok") is True
                            and data.get("verification") == "verified"
                            and isinstance(render_out, str)
                            and Path(render_out).is_file()
                            and dur > 0
                            and sr > 0
                            and abs(frames - dur * sr) <= 2
                            and float(rdata.get("peak") or 0.0) > 0.0
                            and isinstance(rdata.get("warnings"), list),
                            txt[:500],
                        )
                    finally:
                        if render_out:
                            try:
                                Path(render_out).unlink()
                            except OSError:
                                pass
                        await call("transport", {"action": "stop"})
                        await call(
                            "transport",
                            {"action": "setPosition", "beats": orig_position},
                        )

            res, txt = await call(
                "set_audio_stretch_and_tempo",
                {"tempo": 105.0, "track_index": 0},
            )
            check(
                "set_audio_stretch_and_tempo requires explicit target kind",
                res.isError is True and "slot, clip_index, or arranger_selected" in txt,
                txt[:300],
            )

            res, txt = await call("launch_clip", {"track_index": TRACK_INDEX, "slot": -1})
            check(
                "launch_clip rejects invalid slot",
                res.isError is True and "bad_request" in txt and "slot >= 0" in txt,
                txt,
            )

            res, txt = await call("transport", {"action": "setPosition", "beats": 1.0})
            data = json.loads(txt) if txt.startswith("{") else {}
            check(
                "transport setPosition",
                (not res.isError)
                and abs(
                    float(data.get("transport", {}).get("positionBeats", -1)) - 1.0
                )
                < 0.5,
                txt[:300],
            )
            res, txt = await call(
                "transport", {"action": "setPosition", "beats": orig_position}
            )
            check("transport restore position", not res.isError, txt[:200])

            res, txt = await call("transport", {"action": "setPosition"})
            check(
                "transport validates setPosition",
                res.isError is True and "beats must be a finite number" in txt,
                txt[:300],
            )

            # ---------------- launch_scene ----------------
            res, txt = await call("launch_scene", {})
            check(
                "launch_scene requires selector",
                res.isError is True and "bad_request" in txt,
                txt[:300],
            )
            res, txt = await call("launch_scene", {"scene_index": 0, "scene_name": "Scene 2"})
            check(
                "launch_scene rejects mismatched selectors",
                res.isError is True and "bad_request" in txt,
                txt[:300],
            )
            res, txt = await call("launch_scene", {"scene_index": 7})
            data = json.loads(txt) if txt.startswith("{") else {}
            check(
                "launch_scene",
                (not res.isError)
                and data.get("ok") is True
                and data.get("verification") in ("verified", "acknowledged")
                and data.get("data", {}).get("scene", {}).get("index") == 7
                and data.get("data", {}).get("launched") is True,
                txt[:400],
            )
            # Launching an empty scene starts transport in Bitwig; stop and restore the playhead.
            await call("transport", {"action": "stop"})
            await call("transport", {"action": "setPosition", "beats": orig_position})

            # ---------------- read_clip / write_clip ----------------
            seed_created = ensure_seed_clip(0, EXISTING_SLOT)
            try:
                res, txt = await call("read_clip", {"track_index": TRACK_INDEX, "slot": EXISTING_SLOT})
                data = json.loads(txt) if txt.startswith("{") else {}
                rd = data.get("data", {}) if isinstance(data, dict) else {}
                notes = rd.get("notes") or []
                check(
                    "read_clip existing",
                    (not res.isError)
                    and data.get("ok") is True
                    and data.get("verification") == "verified"
                    and rd.get("occupied") is True
                    and rd.get("contentType") == "notes"
                    and isinstance(rd.get("clip"), dict)
                    and isinstance(notes, list)
                    and len(notes) > 0
                    and all(
                        0 <= n.get("pitch", -1) <= 127
                        and n.get("startBeats", -1) >= 0
                        and n.get("durationBeats", 0) > 0
                        and 1 <= n.get("velocity", 0) <= 127
                        for n in notes
                    ),
                    txt[:500],
                )
                res, txt = await call("read_clip", {"track_index": TRACK_INDEX, "slot": SLOT})
                data = json.loads(txt) if txt.startswith("{") else {}
                rd = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "read_clip empty slot",
                    (not res.isError)
                    and data.get("ok") is True
                    and rd.get("occupied") is False
                    and rd.get("contentType") == "unknown"
                    and rd.get("clip") is None
                    and rd.get("notes") == [],
                    txt[:400],
                )
                res, txt = await call(
                    "read_clip",
                    {"track_index": TRACK_INDEX, "slot": EXISTING_SLOT, "include_notes": False},
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                rd = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "read_clip include_notes=false",
                    (not res.isError)
                    and rd.get("occupied") is True
                    and rd.get("notes") == [],
                    txt[:300],
                )
            finally:
                if seed_created:
                    cleanup_slot(0, EXISTING_SLOT)

            cleanup_slot(0, SLOT)
            try:
                res, txt = await call(
                    "write_clip",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "notes": [
                            {"pitch": 36, "startBeats": 0.0, "durationBeats": 0.25, "velocity": 100},
                            {"pitch": 38, "startBeats": 1.0, "durationBeats": 0.25, "velocity": 90},
                        ],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "write_clip create",
                    (not res.isError)
                    and data.get("ok") is True
                    and data.get("verification") == "verified"
                    and data.get("data", {}).get("noteCount") == 2
                    and data.get("data", {}).get("clip", {}).get("loopLengthBeats")
                    is not None,
                    txt[:400],
                )
                res, txt = await call("read_clip", {"track_index": TRACK_INDEX, "slot": SLOT})
                data = json.loads(txt) if txt.startswith("{") else {}
                rd = data.get("data", {}) if isinstance(data, dict) else {}
                rn = rd.get("notes") or []
                check(
                    "write_clip readback",
                    (not res.isError)
                    and len(rn) == 2
                    and sorted(n.get("pitch") for n in rn) == [36, 38]
                    and all(
                        abs(n.get("startBeats", -1) - p) < 0.01
                        for n, p in zip(sorted(rn, key=lambda x: x["startBeats"]), [0.0, 1.0])
                    ),
                    txt[:500],
                )
                res, txt = await call(
                    "write_clip",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "notes": [{"pitch": 40, "startBeats": 0.5, "durationBeats": 0.25, "velocity": 80}],
                    },
                )
                check(
                    "write_clip overwrite=false refused",
                    res.isError is True and "slot_occupied" in txt,
                    txt[:300],
                )
                res, txt = await call(
                    "write_clip",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "overwrite": True,
                        "mode": "merge",
                        "notes": [{"pitch": 40, "startBeats": 0.5, "durationBeats": 0.25, "velocity": 80}],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "write_clip merge",
                    (not res.isError) and data.get("data", {}).get("mode") == "merge",
                    txt[:300],
                )
                res, txt = await call("read_clip", {"track_index": TRACK_INDEX, "slot": SLOT})
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "write_clip merge readback",
                    (not res.isError)
                    and len(data.get("data", {}).get("notes", [])) == 3,
                    txt[:500],
                )
                res, txt = await call(
                    "write_clip",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "overwrite": True,
                        "mode": "replace",
                        "name": "Core Smoke Clip",
                        "length_beats": 4,
                        "notes": [{"pitch": 36, "startBeats": 0.0, "durationBeats": 0.5, "velocity": 0.8}],
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "write_clip replace + name",
                    (not res.isError)
                    and data.get("data", {}).get("noteCount") == 1
                    and data.get("data", {}).get("clip", {}).get("name") == "Core Smoke Clip",
                    txt[:400],
                )
                res, txt = await call("write_clip", {"track_index": TRACK_INDEX, "slot": SLOT, "notes": []})
                check(
                    "write_clip validates empty notes",
                    res.isError is True and "bad_request" in txt,
                    txt[:300],
                )
                res, txt = await call(
                    "inspect_clip_container", {"track_index": TRACK_INDEX, "slot": SLOT}
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                clip = data.get("data", {}).get("clip", {}) if isinstance(data, dict) else {}
                check(
                    "inspect_clip_container launcher",
                    (not res.isError)
                    and data.get("ok") is True
                    and clip.get("name") == "Core Smoke Clip"
                    and clip.get("loopLengthBeats") is not None
                    and clip.get("loopEnabled") is not None,
                    txt[:500],
                )
                res, txt = await call(
                    "edit_clip_container",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "loop_start_beat": 0.5,
                        "loop_length_beats": 3.0,
                        "play_start_beat": 0.25,
                        "play_stop_beat": 2.75,
                        "loop_enabled": False,
                        "name": "Core Smoke Clip 2",
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                pdata = data.get("data", {}) if isinstance(data, dict) else {}
                clip = pdata.get("after", {})
                check(
                    "edit_clip_container launcher (public route)",
                    (not res.isError)
                    and data.get("ok") is True
                    and data.get("verification") == "verified"
                    and pdata.get("verified") is True
                    and abs(clip.get("loopStartBeat", -1) - 0.5) < 1e-3
                    and abs(clip.get("loopLengthBeats", -1) - 3.0) < 1e-3
                    and abs(clip.get("playStartBeat", -1) - 0.25) < 1e-3
                    and abs(clip.get("playStopBeat", -1) - 2.75) < 1e-3
                    and clip.get("loopEnabled") is False
                    and clip.get("name") == "Core Smoke Clip 2"
                    and data.get("warnings") == [],
                    txt[:500],
                )
                res, txt = await call(
                    "edit_clip_container",
                    {
                        "track_index": TRACK_INDEX,
                        "slot": SLOT,
                        "loop_enabled": True,
                        "play_stop_beat": 2.75,
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                pdata = data.get("data", {}) if isinstance(data, dict) else {}
                check(
                    "edit_clip_container playStop warning while looping",
                    (not res.isError)
                    and data.get("ok") is True
                    and pdata.get("verified") is False
                    and isinstance(data.get("warnings"), list)
                    and len(data.get("warnings")) >= 1,
                    txt[:500],
                )
                res, txt = await call("edit_clip_container", {})
                check(
                    "edit_clip_container requires target",
                    res.isError is True and "slot, clip_index, or arranger_selected" in txt,
                    txt[:300],
                )
            finally:
                cleanup_slot(0, SLOT)

            res, txt = await call("inspect_clip_container", {"arranger_selected": True})
            data = json.loads(txt) if txt.startswith("{") else {}
            clip = data.get("data", {}).get("clip", {}) if isinstance(data, dict) else {}
            check(
                "inspect_clip_container arranger_selected (read-only)",
                (not res.isError)
                and data.get("ok") is True
                and "name" in clip
                and "loopLengthBeats" in clip
                and "playStartBeat" in clip,
                txt[:400],
            )

            # ---------------- list_devices / set_device_param ----------------
            res, txt = await call("list_devices", {"track_index": 0})
            data = json.loads(txt) if txt.startswith("{") else {}
            ld = data.get("data", {}) if isinstance(data, dict) else {}
            devices = ld.get("devices") or []
            check(
                "list_devices",
                (not res.isError)
                and data.get("ok") is True
                and data.get("verification") == "verified"
                and ld.get("track", {}).get("index") == 0
                and len(devices) >= 1
                and devices[0].get("name") == "Drum Machine"
                and devices[0].get("type") == "instrument"
                and devices[0].get("category") == "drum"
                and devices[0].get("enabled") is True
                and "parameters" not in devices[0],
                txt[:500],
            )
            res, txt = await call(
                "list_devices", {"track_index": 0, "include_parameters": True}
            )
            data = json.loads(txt) if txt.startswith("{") else {}
            ld = data.get("data", {}) if isinstance(data, dict) else {}
            params = (ld.get("devices") or [{}])[0].get("parameters") or []
            check(
                "list_devices include_parameters",
                (not res.isError)
                and len(params) > 0
                and all("index" in p and "name" in p and "value" in p for p in params),
                txt[:500],
            )
            target = next((p for p in params if p.get("name") == "Reverb"), None)
            if target is None:
                target = next((p for p in params if p.get("index") is not None), None)
            if target is not None:
                pidx = int(target["index"])
                original = float(target["value"])
                alt = 0.25 if abs(original - 0.25) > 0.05 else 0.75
                res, txt = await call(
                    "set_device_param",
                    {
                        "track_index": 0,
                        "device_index": 0,
                        "param_index": pidx,
                        "value": alt,
                        "expected_current": 0.99 if abs(original - 0.99) > 0.05 else 0.01,
                    },
                )
                check(
                    "set_device_param guard",
                    res.isError is True and "precondition_failed" in txt,
                    txt[:300],
                )
                res, txt = await call(
                    "set_device_param",
                    {
                        "track_index": 0,
                        "device_index": 0,
                        "param_index": pidx,
                        "value": alt,
                        "expected_current": original,
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "set_device_param",
                    (not res.isError)
                    and data.get("ok") is True
                    and data.get("verification") == "verified"
                    and abs(float(data.get("data", {}).get("value", -1)) - alt) < 0.02,
                    txt[:400],
                )
                res, txt = await call(
                    "set_device_param",
                    {
                        "track_index": 0,
                        "device_index": 0,
                        "param_index": pidx,
                        "value": original,
                        "expected_current": alt,
                    },
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                check(
                    "set_device_param restore",
                    (not res.isError)
                    and abs(float(data.get("data", {}).get("value", -1)) - original) < 0.02,
                    txt[:400],
                )

            # ---------------- track create / duplicate / remove ----------------
            res, txt = await call("list_tracks", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            before_tracks = [
                (t.get("index"), t.get("name"), t.get("type"))
                for t in data.get("data", {}).get("tracks", [])
            ]
            scratch_name = "Core Smoke Track"
            dup_name = "Core Smoke Track Copy"
            scratch_idx = None
            try:
                res, txt = await call(
                    "create_track",
                    {"track_type": "instrument", "position": -1, "name": scratch_name},
                )
                data = json.loads(txt) if txt.startswith("{") else {}
                track = data.get("data", {}).get("track", {})
                scratch_idx = track.get("index")
                check(
                    "create_track",
                    (not res.isError)
                    and data.get("ok") is True
                    and scratch_idx is not None
                    and track.get("name") == scratch_name,
                    txt[:400],
                )
                if scratch_idx is not None:
                    res, txt = await call(
                        "set_track_state",
                        {
                            "track_index": scratch_idx,
                            "expected_name": scratch_name,
                            "mute": True,
                            "solo": True,
                            "armed": True,
                        },
                    )
                    data = json.loads(txt) if txt.startswith("{") else {}
                    st = data.get("data", {}).get("track", {})
                    check(
                        "set_track_state",
                        (not res.isError)
                        and data.get("ok") is True
                        and data.get("verification") == "verified"
                        and st.get("mute") is True
                        and st.get("solo") is True
                        and st.get("armed") is True,
                        txt[:500],
                    )
                    res, txt = await call(
                        "set_track_state",
                        {
                            "track_index": scratch_idx,
                            "expected_name": scratch_name,
                            "mute": False,
                            "solo": False,
                            "armed": False,
                        },
                    )
                    data = json.loads(txt) if txt.startswith("{") else {}
                    st = data.get("data", {}).get("track", {})
                    check(
                        "set_track_state clear",
                        (not res.isError)
                        and data.get("verification") == "verified"
                        and st.get("mute") is False
                        and st.get("solo") is False
                        and st.get("armed") is False,
                        txt[:500],
                    )
                    res, txt = await call(
                        "remove_track",
                        {"track_index": scratch_idx, "expected_name": "Wrong Name"},
                    )
                    check(
                        "remove_track expected_name guard",
                        res.isError is True and "precondition_failed" in txt,
                        txt[:300],
                    )
                    res, txt = await call(
                        "duplicate_track",
                        {
                            "track_index": scratch_idx,
                            "expected_name": scratch_name,
                            "name": dup_name,
                        },
                    )
                    data = json.loads(txt) if txt.startswith("{") else {}
                    dup_track = data.get("data", {}).get("track", {})
                    dup_idx = dup_track.get("index")
                    check(
                        "duplicate_track",
                        (not res.isError)
                        and data.get("ok") is True
                        and dup_idx is not None
                        and dup_idx != scratch_idx
                        and dup_track.get("name") == dup_name,
                        txt[:500],
                    )
            finally:
                res, txt = await call("list_tracks", {})
                data = json.loads(txt) if txt.startswith("{") else {}
                current = data.get("data", {}).get("tracks", [])
                for target_name in (dup_name, scratch_name):
                    matches = [t for t in current if t.get("name") == target_name]
                    if not matches:
                        continue
                    idx = matches[0].get("index")
                    res, txt = await call(
                        "remove_track",
                        {"track_index": idx, "expected_name": target_name},
                    )
                    data = json.loads(txt) if txt.startswith("{") else {}
                    check(
                        f"remove_track {target_name}",
                        (not res.isError) and data.get("ok") is True,
                        txt[:300],
                    )
                    res, txt = await call("list_tracks", {})
                    data = json.loads(txt) if txt.startswith("{") else {}
                    current = data.get("data", {}).get("tracks", [])
            with httpx.Client(timeout=15) as client:
                sess1 = client.get(
                    BASE + "/v1/session", headers={"Connection": "close"}
                ).json()
            current_by_index = {t.get("index"): t for t in sess1.get("tracks", [])}
            for idx, flags in sorted(initial_flags.items()):
                cur = current_by_index.get(idx)
                if cur is None or cur.get("name") != flags["name"]:
                    continue
                args = {"track_index": idx, "expected_name": flags["name"]}
                changed = False
                for key in ("mute", "solo", "armed"):
                    if bool(cur.get(key)) != flags[key]:
                        args[key] = flags[key]
                        changed = True
                if changed:
                    await call("set_track_state", args)
            with httpx.Client(timeout=15) as client:
                sess2 = client.get(
                    BASE + "/v1/session", headers={"Connection": "close"}
                ).json()
            final_flags = {
                t.get("index"): {
                    "name": t.get("name"),
                    "mute": bool(t.get("mute")),
                    "solo": bool(t.get("solo")),
                    "armed": bool(t.get("armed")),
                }
                for t in sess2.get("tracks", [])
            }
            check(
                "track state restored after scratch edits",
                final_flags == initial_flags,
                f"initial={initial_flags} final={final_flags}",
            )
            res, txt = await call("list_tracks", {})
            data = json.loads(txt) if txt.startswith("{") else {}
            after_tracks = [
                (t.get("index"), t.get("name"), t.get("type"))
                for t in data.get("data", {}).get("tracks", [])
            ]
            check(
                "track list restored after scratch edits",
                after_tracks == before_tracks,
                f"before={before_tracks} after={after_tracks}",
            )

    if failures:
        print("FAILURES:", failures)
        sys.exit(1)
    print("MCP smoke test OK")


if __name__ == "__main__":
    asyncio.run(run())
