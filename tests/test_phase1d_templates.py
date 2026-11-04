"""Phase 1d (unified-plane design): template preset saves through the plane.

The GUI's template dialog used to be the second preset writer (whole-dict
settings save); now its diff routes through add / revision-checked edit /
revision-checked delete, and window settings saves re-read presets from
disk instead of overwriting them with stale memory.
"""

import os
import sys

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from control_plane import (
    ControlPlaneError,
    NotFoundError,
    RevisionMismatchError,
    build_control_plane,
    op_template_add,
    op_template_delete,
    op_template_edit,
    op_templates_detail,
    op_undo_data_edit,
)

app = QApplication.instance() or QApplication([])


@pytest.fixture
def plane(tmp_path):
    p = build_control_plane(data_dir=str(tmp_path / "data"))
    yield p
    p.db.close()


def _detail(plane, name):
    for e in op_templates_detail(plane)["presets"]:
        if e["name"] == name:
            return e
    raise AssertionError(f"preset {name!r} missing")


def test_template_delete_and_undo_restore(plane):
    op_template_add(plane, name="P", pattern="{title}", confirmed=True)
    rev = _detail(plane, "P")["revision"]
    result = op_template_delete(plane, name="P", expected_revision=rev, confirmed=True)
    assert result["deleted"] == "P"
    assert _detail_missing(plane, "P")
    row = plane.history_repo.get_data_edit(result["data_edit_id"])
    assert row.operation == "template.delete" and row.inverse["pattern"] == "{title}"

    op_undo_data_edit(plane, result["data_edit_id"], confirmed=True)
    assert _detail(plane, "P")["pattern"] == "{title}"


def _detail_missing(plane, name):
    return all(e["name"] != name for e in op_templates_detail(plane)["presets"])


def test_template_delete_refusals(plane):
    with pytest.raises(ControlPlaneError, match="factory"):
        op_template_delete(plane, name="Canonical (Default)", expected_revision="0" * 64, confirmed=True)
    with pytest.raises(NotFoundError):
        op_template_delete(plane, name="Nope", expected_revision="0" * 64, confirmed=True)
    op_template_add(plane, name="P", pattern="{title}", confirmed=True)
    with pytest.raises(RevisionMismatchError):
        op_template_delete(plane, name="P", expected_revision="0" * 64, confirmed=True)
    with pytest.raises(ControlPlaneError, match="confirm"):
        op_template_delete(plane, name="P", expected_revision=_detail(plane, "P")["revision"])


def test_template_delete_undo_refused_when_name_retaken(plane):
    op_template_add(plane, name="P", pattern="{title}", confirmed=True)
    rev = _detail(plane, "P")["revision"]
    deleted = op_template_delete(plane, name="P", expected_revision=rev, confirmed=True)
    op_template_add(plane, name="P", pattern="{year}", confirmed=True)
    with pytest.raises(ControlPlaneError, match="already exists"):
        op_undo_data_edit(plane, deleted["data_edit_id"], confirmed=True)


# --- Window-level dialog routing ---------------------------------------------


class _FakeTemplateDialog:
    """Stands in for TemplateBuilderDialog: exec accepted, returns a fixed dict."""

    def __init__(self, presets, preset_name="Canonical (Default)", pattern="{title} ({year})"):
        self._presets = dict(presets)
        self._preset_name = preset_name
        self._pattern = pattern

    def exec(self):
        return 1

    def get_custom_presets(self):
        return dict(self._presets)

    def get_preset_name(self):
        return self._preset_name

    def get_pattern(self):
        return self._pattern


@pytest.fixture
def window(tmp_path):
    import rename_app as rename_app_module
    from data_directory import DataDirectory
    from rename_app import ClipRenamerApp

    win = ClipRenamerApp(data_dir=DataDirectory(tmp_path / "data"))
    win._queue_probe_batch = lambda filepaths: None
    yield win, rename_app_module
    win.close()


def test_dialog_add_delete_route_through_plane(window, monkeypatch):
    win, module = window
    plane = win._build_plane()
    op_template_add(plane, name="Old", pattern="{title}", confirmed=True)
    win.custom_naming_presets = {"Old": "{title}"}

    monkeypatch.setattr(module, "TemplateBuilderDialog", lambda **kwargs: _FakeTemplateDialog({"New": "{year}"}))
    win.show_template_dialog()

    assert win.custom_naming_presets == {"New": "{year}"}
    detail = {e["name"]: e["pattern"] for e in op_templates_detail(plane)["presets"] if e["source"] == "custom"}
    assert detail == {"New": "{year}"}
    ops = {e.operation for e in plane.history_repo.list_data_edits()}
    assert "template.add" in ops and "template.delete" in ops


def test_dialog_concurrent_edit_refuses_and_reloads(window, monkeypatch):
    win, module = window
    plane = win._build_plane()
    op_template_add(plane, name="P", pattern="{title}", confirmed=True)
    win.custom_naming_presets = {"P": "{title}"}

    stale_detail = op_templates_detail(plane)
    # A concurrent writer changes P while the dialog is (conceptually) open.
    op_template_edit(
        plane, name="P", expected_revision=_detail(plane, "P")["revision"], pattern="{year}", confirmed=True
    )

    calls = {"n": 0}
    real_detail = module.op_templates_detail

    def _detail_spy(plane_arg):
        calls["n"] += 1
        if calls["n"] == 1:
            return stale_detail  # revisions as of dialog-open: stale now
        return real_detail(plane_arg)

    monkeypatch.setattr(module, "op_templates_detail", _detail_spy)
    monkeypatch.setattr(
        module, "TemplateBuilderDialog", lambda **kwargs: _FakeTemplateDialog({"P": "{title} ({year})"})
    )
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: warnings.append(args))
    win.show_template_dialog()

    assert warnings, "a refused preset edit must surface, not silently drop"
    assert win.custom_naming_presets == {"P": "{year}"}  # reloaded from disk, not the dialog's
    detail = {e["name"]: e["pattern"] for e in op_templates_detail(plane)["presets"] if e["source"] == "custom"}
    assert detail == {"P": "{year}"}


def test_save_settings_preserves_plane_presets(window):
    win, _module = window
    plane = win._build_plane()
    assert win.custom_naming_presets == {}
    op_template_add(plane, name="P", pattern="{title}", confirmed=True)
    win.save_settings()  # must not clobber P with the window's stale empty dict
    detail = {e["name"]: e["pattern"] for e in op_templates_detail(plane)["presets"] if e["source"] == "custom"}
    assert detail == {"P": "{title}"}
