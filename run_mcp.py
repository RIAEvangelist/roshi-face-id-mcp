"""Direct entrypoint used by bootstrap_mcp.py and host MCP configs."""

from __future__ import annotations

from face_id_mcp.server import main

if __name__ == "__main__":
    raise SystemExit(main())
