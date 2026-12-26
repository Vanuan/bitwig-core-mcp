"""Track-tree and hidden group-child read tools backed by the bridge.

These wrap:

* ``GET /v1/flat/tracks`` — bounded flat bank across nested tracks, including
  tracks hidden inside Group tracks, with ``parentGroupIndex``/``parentGroupName``
  and per-track device summaries.
* ``GET /v1/group/children`` — dedicated child-track bank for the fixed group
  the bridge initialized at ``init()`` (currently Track 4 on the reference
  project). Prefer ``mixer_track_tree`` for arbitrary groups.

Both endpoints are public-API only (no 5.2 reflection dependency) and read-only.
"""

from __future__ import annotations

from .bridge import bridge_request
from .core import canonical_ok


def mixer_track_tree() -> dict:
    """Return the flat track list, including hidden group children.

    Each row carries ``index``, ``name``, ``type``, ``mute``, ``solo``,
    normalized ``volume`` + ``volumeDisplayed``, ``parentGroupIndex`` /
    ``parentGroupName``, and a compact ``devices`` list.
    """
    res = bridge_request("GET", "/v1/flat/tracks", timeout=20)
    tracks = res.get("tracks") or []
    return canonical_ok({"count": len(tracks), "tracks": tracks})


def list_group_children() -> dict:
    """List tracks in the bridge's initialized group child bank.

    The bridge currently initializes this bank for a fixed group track index
    (Track 4 on the reference project). Returns ``groupIndex``, ``expanded``,
    and child track rows with device summaries. Use ``mixer_track_tree`` when
    you need children of any visible group.
    """
    res = bridge_request("GET", "/v1/group/children", timeout=20)
    tracks = res.get("tracks") or []
    return canonical_ok(
        {
            "groupIndex": res.get("groupIndex"),
            "expanded": bool(res.get("expanded", False)),
            "count": len(tracks),
            "tracks": tracks,
        }
    )
