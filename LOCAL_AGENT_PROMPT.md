# Local Agent Verification & Polish Prompt (Windows)

Copy and paste the prompt below to your local coding agent (Claude Code / OpenCode / Cursor) inside the extracted `clip-renamer-v2` directory:

---

```text
You are verifying and finishing the clean-slate Clip Renamer v2.0 architectural revamp (`docs/architecture-revamp-audit.md`) on Windows where `uv`, `PySide6`, `pytest`, `ruff`, and `basedpyright` are available.

Run these verification gates in order and fix any minor typing/lint/Qt edge cases you uncover without reverting any v2.0 architectural decisions (DR-1–DR-6):

1. Sync dependencies:
   uv sync --dev

2. Run Ruff lint & format check:
   uv run ruff check clip_renamer tests

3. Run basedpyright type check (strict on domain/storage/core, standard on ui/adapters):
   uv run basedpyright

4. Run the full test suite (headless + offscreen PySide6):
   uv run pytest -v --cov=clip_renamer/core --cov-report=term-missing

5. Verify CLI & MCP entrypoints:
   uv run clip-renamer --help
   uv run clip-renamer workspace-list
   uv run clip-renamer mcp-setup --print-only

6. Verify Cloudflare Worker tests (if Node is installed):
   node --test cloudflare-worker/worker.test.js

7. Smoke-launch the GUI briefly (or verify `MainWindow` renders in Studio Light & Studio Dark via offscreen screenshot).

Report back a concise structured summary containing:
- Exact pass/fail counts and timings for `ruff`, `basedpyright`, `pytest` (including `core/` coverage % and 10k-clip benchmark timings), CLI/MCP smoke checks, and `worker.test.js`.
- Any errors, stack traces, or typing diagnostics you hit (and any small fixes applied).
```
