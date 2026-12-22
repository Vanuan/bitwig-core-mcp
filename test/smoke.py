"""Stdio smoke test for bitwig-core-mcp.

Exercises the generic bitwig-mcp-core/v0 tool surface against the running
DrumsMCP bridge. It is read-mostly: the only transport write is setPosition,
which is restored to its original value; no clips are launched or modified.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER_DIR = HERE.parent
TRACK = os.environ.get("TRACK_NAME", "Acoustic Drums Kit 3 Clean")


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
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            expected = sorted(
                [
                    "capabilities",
                    "bridge_health",
                    "server_status",
                    "get_session",
                    "list_tracks",
                    "list_scenes",
                    "launch_clip",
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
                == ["health", "session", "transport", "tracks", "clip-slots"],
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

            res, txt = await call("launch_clip", {"track_name": TRACK, "slot": -1})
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

    if failures:
        print("FAILURES:", failures)
        sys.exit(1)
    print("MCP smoke test OK")


if __name__ == "__main__":
    asyncio.run(run())
