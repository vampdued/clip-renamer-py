"""Entry point: ``uv run python -m clip_mcp``."""

import sys

from clip_mcp.server import main

if __name__ == "__main__":
    if "--install" in sys.argv:
        from cli.mcp_setup import run_mcp_setup

        res = run_mcp_setup()
        sys.exit(0 if res.get("status") == "ok" else 1)
    raise SystemExit(main())
