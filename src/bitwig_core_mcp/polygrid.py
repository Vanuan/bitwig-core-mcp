"""Bitwig 5.2 Poly Grid module-grid reflection client.

Wraps the bridge's ``/v1/5.2/pad/grid`` reflection endpoint. Despite the path
name, the endpoint targets any Poly Grid device (regular Instrument track:
omit ``pad_key``; Drum Machine pad: pass ``pad_key``).

Coordinates: Poly Grid lays out modules in *grid cells*, not pixels. Default
modules sit at x=-2 (Union), 1 (ADSR), 4 (Audio Out), y=-1, with a 3-cell
column pitch (module widths are 1-3 cells, heights 1-2). Use ``col``/``row``
(0-based) or ``cells_to_xy`` instead of raw pixel-like values.

Save-safety (mirrors the bridge): never inspect a grid after mutating it in
session (the bridge returns 409 grid_dirty), never connect over an occupied
input without ``replace`` (the bridge safely disconnects first), and let the
async module loader finish before saving Bitwig.
"""

from __future__ import annotations

import math
from typing import Any

from .bridge import BridgeError, bridge_request
from .core import _resolve_interactive_track, canonical_ok

ENDPOINT = "/v1/5.2/pad/grid"
PARAM_CLASSES = ("Ohr", "opu", "rcV", "wlU", "jLe", "org", "xzf")


def cells_to_xy(col: int, row: int) -> dict:
    """Convert a 0-based cell column/row to Poly Grid module coordinates."""
    return {"x": -2 + 3 * int(col), "y": -1 + 3 * int(row)}


def _fields(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    if track_index is not None and (isinstance(track_index, bool) or not isinstance(track_index, int) or track_index < 0):
        raise BridgeError("track_index must be a non-negative integer", 400, "bad_request")
    if device_index is not None and (isinstance(device_index, bool) or not isinstance(device_index, int) or device_index < 0):
        raise BridgeError("device_index must be a non-negative integer", 400, "bad_request")
    if pad_key is not None and (isinstance(pad_key, bool) or not isinstance(pad_key, int) or not (0 <= pad_key < 128)):
        raise BridgeError("pad_key must be an integer in 0..127", 400, "bad_request")
    track = _resolve_interactive_track(track_name, track_index, default_track=default_track)
    fields: dict = {}
    if track is not None:
        fields["trackIndex"] = track["index"]
    if pad_key is not None:
        fields["padKey"] = pad_key
    if device_index is not None:
        fields["deviceIndex"] = int(device_index)
    if device_name is not None and str(device_name).strip():
        fields["deviceName"] = str(device_name).strip()
    return fields


def _request(method: str, fields: dict, body: dict | None = None, timeout: float = 30.0) -> dict:
    if method == "GET":
        return bridge_request("GET", ENDPOINT, query=fields, timeout=timeout)
    merged = dict(fields)
    if body:
        merged.update(body)
    return bridge_request("POST", ENDPOINT, body=merged, timeout=timeout)


def _compact_module(mod: dict) -> dict:
    """Trim the huge raw reflection payload to the useful module summary."""
    params = []
    for child in mod.get("children") or []:
        cls = child.get("class")
        if cls not in PARAM_CLASSES:
            continue
        getters = child.get("getters") or {}
        item = {"name": child.get("name")}
        if cls == "Ohr":
            item.update(kind="number", raw=getters.get("vyf"), normalized=getters.get("lGG"))
        elif cls in ("opu", "rcV"):
            item.update(kind="enum" if cls == "rcV" else "int", normalized=getters.get("lGG"))
        elif cls == "wlU":
            item.update(kind="bool", raw=getters.get("vyf"))
        elif cls == "jLe":
            item.update(kind="bool", raw=getters.get("vyf"))
        if child.get("display") is not None:
            item["display"] = child.get("display")
        if child.get("range") is not None:
            item["range"] = child.get("range")
        params.append(item)
    return {
        "index": mod.get("index"),
        "name": mod.get("name"),
        "x": mod.get("x"),
        "y": mod.get("y"),
        "w": mod.get("w"),
        "h": mod.get("h"),
        "inputs": mod.get("inputs"),
        "outputs": mod.get("outputs"),
        "params": params,
    }


def inspect_polygrid(
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    module_filter: str | None = None,
    compact: bool = True,
    default_track: str | None = None,
) -> dict:
    """Inspect a Poly Grid device's module grid (read-only; grid must be clean)."""
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    if module_filter and str(module_filter).strip():
        fields["module"] = str(module_filter).strip()
    res = _request("GET", fields)
    grids = res.get("grids") or []
    out_grids = []
    for grid in grids:
        mods = grid.get("modules") or []
        if compact:
            mods = [_compact_module(m) for m in mods]
        out_grids.append(
            {
                "path": grid.get("path"),
                "class": grid.get("class"),
                "moduleCount": grid.get("moduleCount", len(mods)),
                "modules": mods,
            }
        )
    return canonical_ok(
        {
            "build": res.get("build"),
            "targetClass": res.get("targetClass"),
            "grids": out_grids,
            "deviceSettings": res.get("deviceSettings"),
        }
    )


def add_module(
    module_name: str | None = None,
    module_path: str | None = None,
    col: int | None = None,
    row: int | None = None,
    x: int | None = None,
    y: int | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    """Add one native module by name (e.g. ``SVF``, ``AD``) at cell or raw coords."""
    if not module_name and not module_path:
        raise BridgeError("module_name or module_path is required", 400, "bad_request")
    if x is None and y is None and col is not None and row is not None:
        xy = cells_to_xy(col, row)
        x, y = xy["x"], xy["y"]
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    body: dict[str, Any] = {"action": "add_module", "x": int(x or 0), "y": int(y or 0)}
    if module_path:
        body["path"] = str(module_path)
    else:
        body["moduleName"] = str(module_name)
    res = _request("POST", fields, body, timeout=45)
    return canonical_ok(res)


def connect(
    from_index: int,
    from_port: str,
    to_index: int,
    to_port: str,
    replace: bool = False,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    """Connect an intrinsic output port to an intrinsic input port."""
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    body = {
        "action": "connect",
        "fromIndex": int(from_index),
        "fromPort": str(from_port),
        "toIndex": int(to_index),
        "toPort": str(to_port),
        "replace": bool(replace),
    }
    return canonical_ok(_request("POST", fields, body))


def disconnect(
    module_index: int,
    to_port: str,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    return canonical_ok(_request("POST", fields, {
        "action": "disconnect", "moduleIndex": int(module_index), "toPort": str(to_port),
    }))


def move_module(
    module_index: int,
    col: int | None = None,
    row: int | None = None,
    x: int | None = None,
    y: int | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    if x is None and y is None and col is not None and row is not None:
        xy = cells_to_xy(col, row)
        x, y = xy["x"], xy["y"]
    if x is None or y is None:
        raise BridgeError("col/row or x/y is required", 400, "bad_request")
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    return canonical_ok(_request("POST", fields, {
        "action": "move_module", "moduleIndex": int(module_index), "x": int(x), "y": int(y),
    }))


def set_param(
    module_index: int,
    param: str,
    value: Any,
    normalized: bool = False,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    """Set a module parameter. ``value`` is raw unless ``normalized=True``."""
    if not param:
        raise BridgeError("param is required", 400, "bad_request")
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    body = {
        "action": "set_param",
        "moduleIndex": int(module_index),
        "param": str(param),
        "value": value,
        "normalized": bool(normalized),
    }
    return canonical_ok(_request("POST", fields, body))


def set_curve(
    module_index: int,
    points: list[dict],
    param: str = "CURVE",
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    return canonical_ok(_request("POST", fields, {
        "action": "set_curve", "moduleIndex": int(module_index), "param": str(param or "CURVE"),
        "points": points,
    }))


def set_setting(
    voices: int | None = None,
    true_mono: bool | None = None,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    default_track: str | None = None,
) -> dict:
    if voices is None and true_mono is None:
        raise BridgeError("voices and/or true_mono is required", 400, "bad_request")
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    body: dict[str, Any] = {"action": "set_setting"}
    if voices is not None:
        body["voices"] = int(voices)
    if true_mono is not None:
        body["trueMono"] = bool(true_mono)
    return canonical_ok(_request("POST", fields, body))


def _resolve_spec_target(ref: Any, aliases: dict[str, int]) -> int:
    if isinstance(ref, int):
        return ref
    if isinstance(ref, str) and ref in aliases:
        return aliases[ref]
    raise BridgeError(f"unknown module reference {ref!r}; define it in existing/modules", 400, "bad_request")


def build_patch(
    spec: dict,
    track_name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = 0,
    device_name: str | None = None,
    pad_key: int | None = None,
    start_index: int | None = None,
    replace_connections: bool = True,
    default_track: str | None = None,
) -> dict:
    """Declaratively build a Poly Grid patch with compact cell coordinates.

    ``spec``::

        {
          "existing": {"osc": 0, "amp": 1, "out": 2},   # alias -> module index
          "modules": [
            {"id": "hpf", "module": "SVF", "col": 0, "row": 1, "params": {"TYPE": "High-pass"}},
            {"id": "sub", "module": "Union", "col": 1, "row": 2, "params": {"...": 0}},
            {"ref": "osc", "params": {"PULSE": 1.0, "PW": 0.3}},   # configure existing alias
          ],
          "disconnects": [["amp", "IN"], ["out", "IN"]],
          "connections": [["osc", "OUT", "hpf", "IN"], ["hpf", "OUT", "amp", "IN"]],
          "settings": {"voices": 1, "trueMono": True},
        }

    Columns/rows are 0-based grid cells (3-cell pitch, origin x=-2, y=-1);
    missing positions auto-flow in 4-column rows. New modules append in order,
    so indices are assigned deterministically from the inspected module count
    (or ``start_index`` when the grid is already dirty). Disconnects run before
    connects; connections replace occupied inputs safely by default.
    """
    if not isinstance(spec, dict):
        raise BridgeError("spec must be an object", 400, "bad_request")
    fields = _fields(track_name, track_index, device_index, device_name, pad_key, default_track)
    report: dict[str, Any] = {"added": [], "existing": {}, "params": [], "connections": [], "disconnects": []}

    if start_index is None:
        inspected = _request("GET", fields)
        grids = inspected.get("grids") or []
        if not grids:
            raise BridgeError("device has no Poly Grid module grid", 400, "no_module_grid")
        start_index = int(grids[0].get("moduleCount") or 0)
    aliases: dict[str, int] = {}
    for alias, idx in (spec.get("existing") or {}).items():
        aliases[str(alias)] = int(idx)

    next_index = int(start_index)
    module_entries = list(spec.get("modules") or [])
    auto_pos = 0
    new_defs: list[tuple[dict, int]] = []
    for entry in module_entries:
        if not isinstance(entry, dict):
            raise BridgeError("each modules entry must be an object", 400, "bad_request")
        if "ref" in entry and "module" not in entry and "moduleName" not in entry:
            ref = str(entry["ref"])
            if ref not in aliases:
                raise BridgeError(f"modules entry references unknown alias {ref!r}", 400, "bad_request")
            new_defs.append((entry, aliases[ref]))
            continue
        mod_name = entry.get("module") or entry.get("moduleName") or entry.get("path")
        if not mod_name:
            raise BridgeError("new module entry requires module/moduleName", 400, "bad_request")
        mid = str(entry.get("id") or f"m{next_index}")
        if mid in aliases:
            raise BridgeError(f"duplicate module id {mid!r}", 400, "bad_request")
        col, row = entry.get("col"), entry.get("row")
        if col is None or row is None:
            col, row = auto_pos % 4, auto_pos // 4
            auto_pos += 1
        xy = cells_to_xy(int(col), int(row))
        res = add_module(
            module_name=None if entry.get("path") else str(mod_name),
            module_path=str(entry.get("path")) if entry.get("path") else None,
            x=xy["x"], y=xy["y"],
            track_name=track_name, track_index=track_index,
            device_index=device_index, device_name=device_name, pad_key=pad_key,
            default_track=default_track,
        )
        aliases[mid] = next_index
        report["added"].append({"id": mid, "module": mod_name, "index": next_index, "x": xy["x"], "y": xy["y"]})
        new_defs.append((entry, next_index))
        next_index += 1
    report["aliases"] = dict(aliases)

    for entry, idx in new_defs:
        for pname, pval in (entry.get("params") or {}).items():
            params = entry.get("normalized") if isinstance(entry.get("normalized"), dict) else {}
            res = set_param(
                idx, str(pname), pval, normalized=bool(params.get(str(pname), entry.get("normalized") is True)),
                track_name=track_name, track_index=track_index,
                device_index=device_index, device_name=device_name, pad_key=pad_key,
                default_track=default_track,
            )
            data = res.get("data", {})
            report["params"].append({
                "module": idx, "param": str(pname), "value": pval,
                "afterDisplay": data.get("afterDisplay"),
            })
        if entry.get("curve_points") is not None:
            set_curve(
                idx, entry["curve_points"], param=str(entry.get("curve_param") or "CURVE"),
                track_name=track_name, track_index=track_index,
                device_index=device_index, device_name=device_name, pad_key=pad_key,
                default_track=default_track,
            )

    for item in spec.get("disconnects") or []:
        if isinstance(item, dict):
            mod_ref, port = item.get("module"), item.get("port")
        else:
            mod_ref, port = item[0], item[1]
        idx = _resolve_spec_target(mod_ref, aliases)
        disconnect(idx, str(port), track_name=track_name, track_index=track_index,
                   device_index=device_index, device_name=device_name, pad_key=pad_key,
                   default_track=default_track)
        report["disconnects"].append({"module": idx, "port": str(port)})

    for item in spec.get("connections") or []:
        if isinstance(item, dict):
            src, sport = item.get("from"), item.get("from_port")
            dst, dport = item.get("to"), item.get("to_port")
            replace = bool(item.get("replace", replace_connections))
        else:
            src, sport, dst, dport = item[0], item[1], item[2], item[3]
            replace = replace_connections
        si = _resolve_spec_target(src, aliases)
        di = _resolve_spec_target(dst, aliases)
        res = connect(si, str(sport), di, str(dport), replace=replace,
                      track_name=track_name, track_index=track_index,
                      device_index=device_index, device_name=device_name, pad_key=pad_key,
                      default_track=default_track)
        report["connections"].append({
            "from": [si, str(sport)], "to": [di, str(dport)],
            "replaced": bool((res.get("data") or {}).get("replaced")),
        })

    settings = spec.get("settings") or {}
    if settings:
        res = set_setting(voices=settings.get("voices"), true_mono=settings.get("trueMono"),
                          track_name=track_name, track_index=track_index,
                          device_index=device_index, device_name=device_name, pad_key=pad_key,
                          default_track=default_track)
        report["settings"] = (res.get("data") or {}).get("settings")

    return canonical_ok(report)
