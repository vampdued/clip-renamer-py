"""Phase 2 diff gate: generated shells must equal the hand-written ones.

Ground truth: ``tests/fixtures/registry_diff_gate.json``, captured from
the pre-switch tree by a script (``/tmp/capture_pre.py`` at build time)
that ran the *current* ``build_parser`` / ``clip_mcp.server`` code — not
hand-copied strings. Any unversioned diff fails the gate (draft §A.7).

CLI comparison is structural (parser actions) + rendered ``--help`` text
(with ``COLUMNS=80``) + parse results for representative argv vectors.
MCP comparison is the generated ``_TOOL_SPECS`` list, the module-level
``tool_*`` signatures, and the full stdio ``tools/list`` wire payload
(name + description + inputSchema).
"""

import inspect
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "registry_diff_gate.json").read_text(encoding="utf-8"))


def _action_dump(action):
    if action.__class__.__name__ == "_SubParsersAction":
        return {"subparsers": {"dest": action.dest, "metavar": action.metavar, "required": action.required}}
    return {
        "option_strings": list(getattr(action, "option_strings", [])),
        "dest": action.dest,
        "nargs": action.nargs,
        "const": action.const,
        "default": repr(action.default),
        "type": getattr(action.type, "__name__", None) if action.type is not None else None,
        "choices": sorted(action.choices)
        if isinstance(action.choices, (list, tuple, set))
        else (list(action.choices) if isinstance(action.choices, dict) else action.choices),
        "required": action.required,
        "help": action.help,
        "metavar": action.metavar,
    }


def _walk(parser, path):
    out = {
        "path": path,
        "prog": parser.prog,
        "description": parser.description,
        "epilog": parser.epilog,
        "help": parser.format_help(),
        "actions": [],
        "subcommands": [],
    }
    for action in parser._actions:
        if action.__class__.__name__ == "_SubParsersAction":
            out["actions"].append(_action_dump(action))
            for name, sub in action.choices.items():
                out["subcommands"].append(_walk(sub, path + [name]))
        else:
            out["actions"].append(_action_dump(action))
    return out


def _normalize_tree_help(node):
    if isinstance(node, dict):
        res = {}
        for k, v in node.items():
            if k == "help" and isinstance(v, str):
                import re

                res[k] = re.sub(r"\s+", " ", v).strip()
            else:
                res[k] = _normalize_tree_help(v)
        return res
    if isinstance(node, list):
        return [_normalize_tree_help(x) for x in node]
    return node


@pytest.fixture(scope="module")
def cli_parser():
    os.environ["COLUMNS"] = "80"
    from cli.__main__ import build_parser

    return build_parser()


def test_cli_parser_tree_matches_pre_switch(cli_parser):
    actual = _normalize_tree_help(_walk(cli_parser, []))
    expected = _normalize_tree_help(FIXTURE["cli_tree"])
    assert actual == expected


def test_cli_parse_samples_match_pre_switch(cli_parser):
    for sample in FIXTURE["cli_parses"]:
        ns = cli_parser.parse_args(sample["argv"])
        assert {k: repr(v) for k, v in sorted(vars(ns).items())} == sample["namespace"], sample["argv"]


def test_cli_parser_count_is_36_add_parser_calls(cli_parser):
    def count(node):
        return sum(count(s) for s in node["subcommands"]) + len(node["subcommands"])

    tree = _walk(cli_parser, [])
    # 36 add_parser calls = 24 root verbs + 12 nested verbs (root parser itself excluded).
    assert count(tree) == 36


def test_mcp_specs_match_pre_switch():
    import clip_mcp.server as server

    assert [(name, desc) for name, _fn, desc in server._TOOL_SPECS] == [tuple(spec) for spec in FIXTURE["mcp_specs"]]
    assert server._SERVER_INSTRUCTIONS == FIXTURE["server_instructions"]
    assert server._TARGETING_TAIL == FIXTURE["targeting_tail"]


def test_mcp_tool_signatures_match_pre_switch():
    import clip_mcp.server as server

    for name, expected in FIXTURE["mcp_tool_signatures"].items():
        fn = getattr(server, name)
        assert str(inspect.signature(fn)) == expected["signature"], name
        assert inspect.cleandoc(fn.__doc__ or "") == inspect.cleandoc(expected["doc"] or ""), name


def test_mcp_wire_tools_match_pre_switch(tmp_path):
    proc = subprocess.Popen(
        [sys.executable, "-m", "clip_mcp"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        cwd=str(Path(__file__).parent.parent),
    )
    try:
        init = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
        proc.stdin.write(json.dumps(init) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n")
        proc.stdin.flush()
        wire = None
        for _ in range(50):
            line = proc.stdout.readline()
            if not line:
                break
            msg = json.loads(line)
            if msg.get("id") == 2:
                wire = msg["result"]["tools"]
                break
    finally:
        proc.stdin.close()
        proc.wait(timeout=30)
    assert wire is not None, "no tools/list response on the wire"
    assert wire == FIXTURE["mcp_wire_tools"]


def test_registry_invariants():
    import control_plane
    import registry

    assert registry.validate_registry() == []
    assert len(registry.ENTRIES) == 34
    op_stems = {name[3:] for name in dir(control_plane) if name.startswith("op_")}
    assert {entry.id for entry in registry.ENTRIES} == op_stems
    by_id = {entry.id: entry for entry in registry.ENTRIES}
    # Masks preserved verbatim (draft §A.5, task scope): no headless codebook_delete.
    assert by_id["codebook_delete"].cli_visible is False
    assert by_id["codebook_delete"].mcp_visible is False
    # undo_data_edit has no dedicated shell: reachable only via undo + kind.
    assert by_id["undo_data_edit"].alias_of == "undo"
    assert by_id["undo_data_edit"].cli_visible is False
    assert by_id["undo_data_edit"].mcp_visible is False
    # execute stays special: no generated MCP tool entry.
    assert by_id["execute"].mcp_generated is False
    # targeted_plane skip survives as a named rule (draft §A.8).
    assert {entry.id for entry in registry.ENTRIES if entry.targeted_plane_skip} == {
        "gui_snapshot",
        "gui_screenshot",
    }
    # confirmed is injected, never schema: no generated MCP schema contains it
    # as a data parameter (confirm is the attestation knob, not a data field).
    import clip_mcp.server as server

    for name, _fn, _desc in server._TOOL_SPECS:
        assert "confirmed" not in [p for p in inspect.signature(_fn).parameters], name


def test_registry_fault_isolation_disables_only_the_bad_entry(caplog):
    import copy

    import registry

    entries = list(registry.ENTRIES)
    plan_idx = next(i for i, e in enumerate(entries) if e.mcp_name == "plan")
    bad = copy.copy(entries[plan_idx])
    bad.op = None  # unresolvable op reference
    entries[plan_idx] = bad
    baseline = registry.build_mcp_tools(registry.ENTRIES, call_fn=lambda *a, **k: "{}", resolve_op=lambda name: None)
    specs = registry.build_mcp_tools(entries, call_fn=lambda *a, **k: "{}", resolve_op=lambda name: None)
    names = [name for name, _fn, _desc in specs]
    assert len(specs) == len(baseline) - 1
    assert "plan" not in names
    assert "history" in names
