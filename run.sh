#!/usr/bin/env sh
set -eu
DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export BITWIG_MCP_BASE_URL="${BITWIG_MCP_BASE_URL:-${DRUMSMCP_BASE_URL:-http://127.0.0.1:8182}}"
export BITWIG_MCP_DEFAULT_TRACK="${BITWIG_MCP_DEFAULT_TRACK:-${DRUMSMCP_DEFAULT_TRACK:-}}"
exec "$DIR/.venv/bin/python" "$DIR/server.py"
