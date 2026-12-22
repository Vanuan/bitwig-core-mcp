"""bitwig-core-mcp — standalone core MCP server entrypoint."""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "src"
if SRC.is_dir() and str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bitwig_core_mcp.server import mcp  # noqa: E402

if __name__ == "__main__":
    mcp.run(transport="stdio")
