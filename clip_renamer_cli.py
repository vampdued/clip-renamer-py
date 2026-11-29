#!/usr/bin/env python
"""clip_renamer_cli.py — Unified console entrypoint for Clip Renamer CLI and MCP.

Dispatches:
  - ``clip-renamer mcp [args...]`` -> ``clip_mcp.server.main`` (or ``--install``)
  - ``clip-renamer <cli-verb> [args...]`` -> ``cli.__main__.main``

Used both as the ``clip-renamer`` console script in ``pyproject.toml`` and as
the ``console=True`` sibling executable (``clip-renamer.exe``) inside the
PyInstaller ``--onedir`` Windows bundle alongside ``ClipRenamer.exe``.
"""

from __future__ import annotations

import json
import sys
from typing import List, Optional


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if args and args[0] == "mcp":
        mcp_args = args[1:]
        if "--install" in mcp_args:
            from cli.mcp_setup import run_mcp_setup

            res = run_mcp_setup()
            sys.stdout.write(json.dumps(res, indent=2, ensure_ascii=False) + "\n")
            return 0 if res.get("status") == "ok" else 1
        from clip_mcp.server import main as mcp_main

        return int(mcp_main(mcp_args))

    from cli.__main__ import main as cli_main

    return int(cli_main(args))


if __name__ == "__main__":
    raise SystemExit(main())
