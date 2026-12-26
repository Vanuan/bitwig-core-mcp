"""Host action catalog tools backed by the public Controller API.

Wraps ``GET /v1/app/actions`` (``Application.getActions()``). The bridge
currently exposes catalog reads only; invocation is not implemented.
"""

from __future__ import annotations

from .bridge import BridgeError, bridge_request
from .core import canonical_ok


def actions_list(query: str | None = None) -> dict:
    """List host application actions, optionally filtered by substring."""
    if query is not None and not isinstance(query, str):
        raise BridgeError("query must be a string", 400, "bad_request")
    params: dict = {}
    if query is not None and query.strip():
        params["query"] = query.strip()
    res = bridge_request("GET", "/v1/app/actions", query=params, timeout=15)
    actions = res.get("actions") or []
    return canonical_ok({"count": len(actions), "actions": actions})
