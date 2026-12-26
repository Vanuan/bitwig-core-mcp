"""Device deletion and nested Instrument-Layer tools backed by the bridge.

Wraps the bridge endpoints added for nested device chains:

* ``POST /v1/device/delete`` — delete a device from a visible track or a flat
  track (including hidden group children).
* ``GET /v1/device/layers`` — list layers of the bridge-initialized layered
  device (Instrument Layer; currently Track 5 / device 0 on the reference
  project).
* ``POST /v1/device/layer/add`` — append an empty layer through Bitwig's
  internal nested-chain API inside an undo transaction.
* ``POST /v1/device/layer/state`` — set a layer's volume/mute/solo/name.
* ``POST /v1/device/layer/device`` — insert a native device, load a file, or
  copy devices from a track / flat track / group child into a layer.
* ``GET/POST /v1/device/layer/param`` — read/set remote-control parameters of a
  device nested inside a layer.
* ``POST /v1/device/layer/automation`` — write boolean arranger automation
  (currently ``parameter="mute"``) on a layer.

Layer endpoints are currently initialized by the bridge for one layered device
target (``trackIndex=5``, ``deviceIndex=0``). Passing a different index fails
closed with ``layer_target_unsupported``; the bridge returns
``layer_unavailable`` when no layer bank is initialized.
"""

from __future__ import annotations

import math

from .bridge import BridgeError, bridge_request
from .core import canonical_ok


def _opt_int(value, name: str, *, minimum: int = 0) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise BridgeError(f"{name} must be an integer >= {minimum}", 400, "bad_request")
    return int(value)


def _opt_str(value, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise BridgeError(f"{name} must be a string", 400, "bad_request")
    return value.strip() or None


def _unit(value, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or not (0.0 <= float(value) <= 1.0)
    ):
        raise BridgeError(f"{name} must be a normalized number 0..1", 400, "bad_request")
    return float(value)


def _target_fields(
    track_name: str | None,
    track_index: int | None,
    device_index: int | None,
) -> dict:
    track_name = _opt_str(track_name, "track_name")
    track_index = _opt_int(track_index, "track_index")
    device_index = _opt_int(device_index, "device_index")
    fields: dict = {}
    if track_index is not None:
        fields["trackIndex"] = track_index
    if track_name:
        fields["trackName"] = track_name
    if device_index is not None:
        fields["deviceIndex"] = device_index
    return fields


def devices_delete(
    track_name: str | None = None,
    track_index: int | None = None,
    flat_index: int | None = None,
    flat_name: str | None = None,
    device_index: int | None = None,
    device_name: str | None = None,
) -> dict:
    """Delete one device from a visible track (`track_*`) or flat track (`flat_*`)."""
    if (track_name is not None or track_index is not None) and (
        flat_name is not None or flat_index is not None
    ):
        raise BridgeError(
            "pass either track_name/track_index or flat_name/flat_index, not both",
            400,
            "bad_request",
        )
    if flat_name is None and flat_index is None and track_name is None and track_index is None:
        raise BridgeError(
            "track_name/track_index or flat_name/flat_index is required",
            400,
            "bad_request",
        )
    flat_index = _opt_int(flat_index, "flat_index")
    flat_name = _opt_str(flat_name, "flat_name")
    device_index = _opt_int(device_index, "device_index")
    device_name = _opt_str(device_name, "device_name")
    if device_index is None and device_name is None:
        raise BridgeError("device_index or device_name is required", 400, "bad_request")
    body = _target_fields(track_name, track_index, None)
    if flat_index is not None:
        body["flatIndex"] = flat_index
    if flat_name:
        body["flatName"] = flat_name
    if device_index is not None:
        body["deviceIndex"] = device_index
    if device_name:
        body["deviceName"] = device_name
    res = bridge_request("POST", "/v1/device/delete", body=body, timeout=30)
    verified = bool(res.get("verified", False))
    return canonical_ok(
        {
            "track": {"index": res.get("trackIndex"), "name": res.get("trackName", "")},
            "deleted": {
                "index": res.get("deletedDeviceIndex"),
                "name": res.get("deletedDeviceName", ""),
            },
            "devicesBefore": res.get("devicesBefore"),
            "devicesAfter": res.get("devicesAfter"),
            "devices": res.get("devices") or [],
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def devices_layer_list(
    track_index: int | None = None,
    device_index: int | None = None,
) -> dict:
    """List layers for the bridge-initialized layered device."""
    query = _target_fields(None, track_index, device_index)
    res = bridge_request("GET", "/v1/device/layers", query=query, timeout=20)
    layers = res.get("layers") or []
    return canonical_ok(
        {
            "trackIndex": res.get("trackIndex"),
            "deviceIndex": res.get("deviceIndex"),
            "count": len(layers),
            "layers": layers,
        }
    )


def devices_layer_add(
    track_index: int | None = None,
    device_index: int | None = None,
) -> dict:
    """Append a new empty layer to the bridge-initialized layered device."""
    body = _target_fields(None, track_index, device_index)
    res = bridge_request("POST", "/v1/device/layer/add", body=body, timeout=30)
    layers = res.get("layers") or []
    added = bool(res.get("added", False))
    return canonical_ok(
        {
            "trackIndex": res.get("trackIndex"),
            "deviceIndex": res.get("deviceIndex"),
            "layersBefore": res.get("layersBefore"),
            "layersAfter": res.get("layersAfter"),
            "added": added,
            "count": len(layers),
            "layers": layers,
        },
        verification="verified" if added else "acknowledged",
    )


def devices_layer_set(
    layer_index: int,
    volume: float | None = None,
    mute: bool | None = None,
    solo: bool | None = None,
    name: str | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
) -> dict:
    """Set a layer's normalized volume (0..1), mute, solo, and/or name."""
    layer_index = _opt_int(layer_index, "layer_index")
    if layer_index is None:
        raise BridgeError("layer_index is required", 400, "bad_request")
    body = _target_fields(None, track_index, device_index)
    body["layerIndex"] = layer_index
    if volume is not None:
        body["volume"] = _unit(volume, "volume")
    if mute is not None:
        if not isinstance(mute, bool):
            raise BridgeError("mute must be a boolean", 400, "bad_request")
        body["mute"] = mute
    if solo is not None:
        if not isinstance(solo, bool):
            raise BridgeError("solo must be a boolean", 400, "bad_request")
        body["solo"] = solo
    if name is not None:
        if not isinstance(name, str):
            raise BridgeError("name must be a string", 400, "bad_request")
        if name.strip():
            body["name"] = name.strip()
    if not any(k in body for k in ("volume", "mute", "solo", "name")):
        raise BridgeError(
            "provide at least one of volume, mute, solo, or name", 400, "bad_request"
        )
    res = bridge_request("POST", "/v1/device/layer/state", body=body, timeout=20)
    verified = bool(res.get("verified", False))
    return canonical_ok(
        {
            "layerIndex": res.get("layerIndex"),
            "requested": res.get("requested"),
            "volume": res.get("volume"),
            "volumeDisplayed": res.get("volumeDisplayed", ""),
            "mute": res.get("mute"),
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def devices_layer_device_insert(
    layer_index: int,
    position: str = "end",
    device_uuid: str | None = None,
    file_path: str | None = None,
    copy_from_track_index: int | None = None,
    copy_from_flat_index: int | None = None,
    copy_from_group_child_index: int | None = None,
    copy_from_group_child_name: str | None = None,
    copy_from_device_indexes: list[int] | None = None,
    copy_from_device_index: int | None = None,
    track_index: int | None = None,
    device_index: int | None = None,
) -> dict:
    """Insert a native device, load a file, or copy devices into a layer."""
    layer_index = _opt_int(layer_index, "layer_index")
    if layer_index is None:
        raise BridgeError("layer_index is required", 400, "bad_request")
    position = (position or "end").strip().lower()
    if position not in ("start", "end"):
        raise BridgeError("position must be start or end", 400, "bad_request")
    device_uuid = _opt_str(device_uuid, "device_uuid")
    file_path = _opt_str(file_path, "file_path")
    copy_from_track_index = _opt_int(copy_from_track_index, "copy_from_track_index")
    copy_from_flat_index = _opt_int(copy_from_flat_index, "copy_from_flat_index")
    copy_from_group_child_index = _opt_int(
        copy_from_group_child_index, "copy_from_group_child_index"
    )
    copy_from_group_child_name = _opt_str(
        copy_from_group_child_name, "copy_from_group_child_name"
    )
    copy_selectors = [
        copy_from_track_index is not None,
        copy_from_flat_index is not None,
        copy_from_group_child_index is not None or copy_from_group_child_name is not None,
    ]
    copy = any(copy_selectors)
    kinds = (1 if device_uuid else 0) + (1 if file_path else 0) + (1 if copy else 0)
    if kinds != 1:
        raise BridgeError(
            "pass exactly one of device_uuid, file_path, or a copy_from_* source",
            400,
            "bad_request",
        )
    if sum(1 for c in copy_selectors if c) > 1:
        raise BridgeError(
            "pass only one copy_from_* source selector", 400, "bad_request"
        )
    body = _target_fields(None, track_index, device_index)
    body["layerIndex"] = layer_index
    body["position"] = position
    if device_uuid:
        body["deviceUuid"] = device_uuid
    elif file_path:
        body["filePath"] = file_path
    else:
        if copy_from_track_index is not None:
            body["copyFromTrackIndex"] = copy_from_track_index
        elif copy_from_flat_index is not None:
            body["copyFromFlatIndex"] = copy_from_flat_index
        elif copy_from_group_child_index is not None:
            body["copyFromGroupChildIndex"] = copy_from_group_child_index
        elif copy_from_group_child_name:
            body["copyFromGroupChildName"] = copy_from_group_child_name
        if copy_from_device_indexes is not None:
            if not isinstance(copy_from_device_indexes, list) or not copy_from_device_indexes:
                raise BridgeError(
                    "copy_from_device_indexes must be a non-empty array", 400, "bad_request"
                )
            indexes = []
            for i in copy_from_device_indexes:
                if isinstance(i, bool) or not isinstance(i, int) or i < 0:
                    raise BridgeError(
                        "copy_from_device_indexes entries must be non-negative integers",
                        400,
                        "bad_request",
                    )
                indexes.append(int(i))
            body["copyFromDeviceIndexes"] = indexes
        elif copy_from_device_index is not None:
            body["copyFromDeviceIndex"] = _opt_int(
                copy_from_device_index, "copy_from_device_index"
            )
        else:
            raise BridgeError(
                "copy_from_device_indexes or copy_from_device_index is required",
                400,
                "bad_request",
            )
    res = bridge_request("POST", "/v1/device/layer/device", body=body, timeout=40)
    verified = bool(res.get("verified", False))
    return canonical_ok(
        {
            "layerIndex": res.get("layerIndex"),
            "position": res.get("position"),
            "devicesBefore": res.get("devicesBefore"),
            "devicesAfter": res.get("devicesAfter"),
            "devices": res.get("devices") or [],
            "warnings": res.get("warnings") or [],
        },
        verification="verified" if verified else "acknowledged",
    )


def devices_layer_param_get(
    layer_index: int,
    device_in_layer: int = 0,
    page_index: int | None = None,
) -> dict:
    """Read remote-control pages/parameters of a device inside a layer."""
    layer_index = _opt_int(layer_index, "layer_index")
    if layer_index is None:
        raise BridgeError("layer_index is required", 400, "bad_request")
    device_in_layer = _opt_int(device_in_layer, "device_in_layer") or 0
    page_index = _opt_int(page_index, "page_index")
    query = {"layerIndex": layer_index, "deviceInLayer": device_in_layer}
    if page_index is not None:
        query["pageIndex"] = page_index
    res = bridge_request("GET", "/v1/device/layer/param", query=query, timeout=35)
    return canonical_ok(
        {
            "layerIndex": res.get("layerIndex"),
            "deviceInLayer": res.get("deviceInLayer"),
            "deviceName": res.get("deviceName", ""),
            "pageNames": res.get("pageNames") or [],
            "pageCount": res.get("pageCount"),
            "selectedPageIndex": res.get("selectedPageIndex"),
            "parameters": res.get("parameters") or [],
        }
    )


def devices_layer_param_set(
    layer_index: int,
    value: float,
    param_index: int | None = None,
    param_name: str | None = None,
    device_in_layer: int = 0,
    page_index: int | None = None,
    expected_current: float | None = None,
) -> dict:
    """Set a normalized remote-control parameter on a device inside a layer."""
    layer_index = _opt_int(layer_index, "layer_index")
    if layer_index is None:
        raise BridgeError("layer_index is required", 400, "bad_request")
    value = _unit(value, "value")
    param_index = _opt_int(param_index, "param_index")
    param_name = _opt_str(param_name, "param_name")
    if param_index is None and param_name is None:
        raise BridgeError("param_index or param_name is required", 400, "bad_request")
    body = {
        "layerIndex": layer_index,
        "deviceInLayer": _opt_int(device_in_layer, "device_in_layer") or 0,
        "value": value,
    }
    if param_index is not None:
        body["paramIndex"] = param_index
    if param_name:
        body["paramName"] = param_name
    page_index = _opt_int(page_index, "page_index")
    if page_index is not None:
        body["pageIndex"] = page_index
    if expected_current is not None:
        body["expectedCurrent"] = _unit(expected_current, "expected_current")
    res = bridge_request("POST", "/v1/device/layer/param", body=body, timeout=35)
    verification = "verified" if res.get("verified") else "acknowledged"
    return canonical_ok(
        {
            "layerIndex": res.get("layerIndex"),
            "deviceInLayer": res.get("deviceInLayer"),
            "deviceName": res.get("deviceName", ""),
            "pageIndex": res.get("pageIndex"),
            "pageName": res.get("pageName", ""),
            "param": res.get("param"),
            "requested": res.get("requested"),
            "before": res.get("before"),
            "after": res.get("after"),
            "warnings": res.get("warnings") or [],
        },
        verification=verification,
    )


def devices_layer_automation_set(
    layer_index: int,
    points: list[dict],
    parameter: str = "mute",
    track_index: int | None = None,
    device_index: int | None = None,
) -> dict:
    """Write boolean arranger automation on a layer parameter (currently mute)."""
    layer_index = _opt_int(layer_index, "layer_index")
    if layer_index is None:
        raise BridgeError("layer_index is required", 400, "bad_request")
    parameter = (parameter or "mute").strip().lower()
    if parameter not in ("", "mute"):
        raise BridgeError("only parameter='mute' is supported", 400, "bad_request")
    if not isinstance(points, list) or not points:
        raise BridgeError("points must be a non-empty array", 400, "bad_request")
    clean_points = []
    last_time = -1.0
    for i, point in enumerate(points):
        if not isinstance(point, dict):
            raise BridgeError(f"points[{i}] must be an object", 400, "bad_request")
        time = point.get("time")
        if (
            isinstance(time, bool)
            or not isinstance(time, (int, float))
            or not math.isfinite(float(time))
            or float(time) < 0
        ):
            raise BridgeError(f"points[{i}].time must be a number >= 0", 400, "bad_request")
        if float(time) < last_time:
            raise BridgeError("points must be sorted by time", 400, "bad_request")
        last_time = float(time)
        value = point.get("value")
        if isinstance(value, bool):
            value = 1.0 if value else 0.0
        elif (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise BridgeError(
                f"points[{i}].value must be a boolean or number", 400, "bad_request"
            )
        clean_points.append({"time": float(time), "value": float(value)})
    body = _target_fields(None, track_index, device_index)
    body["layerIndex"] = layer_index
    body["parameter"] = parameter or "mute"
    body["points"] = clean_points
    res = bridge_request("POST", "/v1/device/layer/automation", body=body, timeout=30)
    return canonical_ok(
        {
            "layerIndex": res.get("layerIndex"),
            "parameter": res.get("parameter", "mute"),
            "pointsApplied": res.get("pointsApplied"),
            "atomClass": res.get("atomClass", ""),
        }
    )
