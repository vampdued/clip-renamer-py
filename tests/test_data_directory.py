"""Tests for the Data Directory resolver and legacy artefact migration."""

import os
import sys
import tempfile
from pathlib import Path

import pytest

import data_directory
from data_directory import (
    APP_DIR_NAME,
    DATABASE_NAME,
    ENV_OVERRIDE,
    LEGACY_PORTABLE_MARKER,
    PORTABLE_DATA_DIRNAME,
    PORTABLE_MARKER,
    PORTABLE_MARKER_TXT,
    SETTINGS_NAME,
    TMDB_CACHE_NAME,
    DataDirectory,
    default_root,
    get_data_directory,
    migrate_legacy_data,
    portable_marker,
    reset_data_directory,
    resolve_data_dir,
    set_data_directory,
)


# --- DataDirectory ---------------------------------------------------------


def test_file_returns_named_artefact_inside_root(tmp_path):
    directory = DataDirectory(tmp_path)
    assert directory.file(DATABASE_NAME) == tmp_path / DATABASE_NAME
    assert directory.file(SETTINGS_NAME).parent == tmp_path


def test_root_is_absolute_and_expands_user(tmp_path):
    directory = DataDirectory("~")
    assert Path(directory.root).is_absolute()
    assert directory.root == Path(os.path.abspath(os.path.expanduser("~")))


def test_ensure_creates_the_directory(tmp_path):
    target = tmp_path / "nested" / "data"
    assert not target.exists()
    returned = DataDirectory(target).ensure()
    assert target.is_dir()
    assert returned.root == target


def test_root_does_not_require_existence(tmp_path):
    missing = tmp_path / "not-created-yet"
    assert not missing.exists()
    assert DataDirectory(missing).file(DATABASE_NAME).name == DATABASE_NAME


# --- Resolution precedence -------------------------------------------------


def test_flag_beats_env_and_marker(tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER).write_text("", encoding="utf-8")
    from_flag = tmp_path / "from-flag"
    from_env = tmp_path / "from-env"

    resolved = resolve_data_dir(
        argv=["--data-dir", str(from_flag)],
        env={ENV_OVERRIDE: str(from_env)},
        app_dir=app_dir,
    )

    assert resolved.root == Path(os.path.abspath(from_flag))


def test_flag_equals_form_is_accepted(tmp_path):
    target = tmp_path / "from-flag"
    resolved = resolve_data_dir(argv=[f"--data-dir={target}"], env={}, app_dir=tmp_path)
    assert resolved.root == Path(os.path.abspath(target))


def test_env_beats_marker(tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER).write_text("", encoding="utf-8")
    from_env = tmp_path / "from-env"

    resolved = resolve_data_dir(argv=[], env={ENV_OVERRIDE: str(from_env)}, app_dir=app_dir)

    assert resolved.root == Path(os.path.abspath(from_env))


def test_marker_beside_application_means_portable(tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER).write_text("", encoding="utf-8")

    resolved = resolve_data_dir(argv=[], env={}, app_dir=app_dir)

    assert resolved.root == Path(os.path.abspath(app_dir / PORTABLE_DATA_DIRNAME))
    assert resolved.mode == "portable"


def test_portable_txt_marker_resolves_to_subfolder(tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER_TXT).write_text("portable mode", encoding="utf-8")

    resolved = resolve_data_dir(argv=[], env={}, app_dir=app_dir)

    assert resolved.root == Path(os.path.abspath(app_dir / PORTABLE_DATA_DIRNAME))
    assert resolved.mode == "portable"


def test_read_only_portable_media_triggers_fallback(tmp_path, monkeypatch):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER_TXT).write_text("portable mode", encoding="utf-8")

    # Simulate read-only storage failure in write probe
    monkeypatch.setattr(data_directory, "_test_directory_writable", lambda target: False)

    fake_env = {"APPDATA": str(tmp_path / "appdata")}
    resolved = resolve_data_dir(argv=[], env=fake_env, app_dir=app_dir)

    assert resolved.mode == "fallback"
    assert resolved.original_target == Path(os.path.abspath(app_dir / PORTABLE_DATA_DIRNAME))
    assert resolved.root == default_root(fake_env)


def test_no_signal_falls_back_to_per_user_default(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))

    resolved = resolve_data_dir(
        argv=[],
        env={"XDG_DATA_HOME": str(tmp_path / "xdg")},
        app_dir=tmp_path / "app",
    )

    assert resolved.root == Path(os.path.abspath(tmp_path / "xdg" / "clip-renamer"))


def test_portable_marker_path_sits_beside_the_application(tmp_path):
    assert portable_marker(tmp_path) == tmp_path / PORTABLE_MARKER_TXT
    (tmp_path / LEGACY_PORTABLE_MARKER).write_text("", encoding="utf-8")
    assert portable_marker(tmp_path) == tmp_path / LEGACY_PORTABLE_MARKER
    (tmp_path / PORTABLE_MARKER_TXT).write_text("", encoding="utf-8")
    assert portable_marker(tmp_path) == tmp_path / PORTABLE_MARKER_TXT


# --- Per-user default ------------------------------------------------------


def test_windows_default_uses_appdata(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", r"C:\Users\someone\AppData\Roaming")
    assert default_root(dict(os.environ)) == Path(r"C:\Users\someone\AppData\Roaming") / APP_DIR_NAME


def test_windows_default_without_appdata_falls_back_to_home(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert default_root({}) == Path(os.path.expanduser("~")) / APP_DIR_NAME


def test_macos_default_uses_application_support(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    expected = Path(os.path.expanduser("~/Library/Application Support")) / APP_DIR_NAME
    assert default_root({}) == expected


def test_linux_default_uses_xdg_data_home(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert default_root({"XDG_DATA_HOME": "/home/someone/.data"}) == Path("/home/someone/.data") / "clip-renamer"


# --- Legacy migration ------------------------------------------------------


def test_migration_moves_legacy_artefacts(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / DATABASE_NAME).write_text("db", encoding="utf-8")
    (legacy / TMDB_CACHE_NAME).write_text("cache", encoding="utf-8")
    (legacy / ".thumbnails").mkdir()
    (legacy / ".thumbnails" / "a.jpg").write_text("x", encoding="utf-8")

    target = DataDirectory(tmp_path / "data")
    moved = migrate_legacy_data(target, [legacy])

    assert {path.name for path in moved} == {DATABASE_NAME, TMDB_CACHE_NAME, ".thumbnails"}
    assert (target.root / DATABASE_NAME).read_text(encoding="utf-8") == "db"
    assert (target.root / ".thumbnails" / "a.jpg").exists()
    assert not (legacy / DATABASE_NAME).exists()


def test_migration_never_overwrites_an_existing_artefact(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / DATABASE_NAME).write_text("legacy", encoding="utf-8")
    target = DataDirectory(tmp_path / "data")
    target.ensure()
    (target.root / DATABASE_NAME).write_text("current", encoding="utf-8")

    moved = migrate_legacy_data(target, [legacy])

    assert moved == []
    assert (target.root / DATABASE_NAME).read_text(encoding="utf-8") == "current"
    assert (legacy / DATABASE_NAME).read_text(encoding="utf-8") == "legacy"


def test_migration_skips_the_target_used_as_a_source(tmp_path):
    target = DataDirectory(tmp_path / "data")
    target.ensure()
    (target.root / DATABASE_NAME).write_text("here", encoding="utf-8")

    moved = migrate_legacy_data(target, [target.root])

    assert moved == []
    assert (target.root / DATABASE_NAME).read_text(encoding="utf-8") == "here"


def test_migration_ignores_absent_artefacts(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    assert migrate_legacy_data(DataDirectory(tmp_path / "data"), [legacy]) == []


def test_migration_accepts_an_explicit_name_subset(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / DATABASE_NAME).write_text("db", encoding="utf-8")
    (legacy / SETTINGS_NAME).write_text("{}", encoding="utf-8")
    target = DataDirectory(tmp_path / "data")

    moved = migrate_legacy_data(target, [legacy], names=[SETTINGS_NAME])

    assert [path.name for path in moved] == [SETTINGS_NAME]
    assert (legacy / DATABASE_NAME).exists()


def test_migrate_legacy_data_atomic_sqlite_tuples(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / DATABASE_NAME).write_text("main_db", encoding="utf-8")
    (legacy / f"{DATABASE_NAME}-wal").write_text("wal_data", encoding="utf-8")
    (legacy / f"{DATABASE_NAME}-shm").write_text("shm_data", encoding="utf-8")
    target = DataDirectory(tmp_path / "data")

    moved = migrate_legacy_data(target, [legacy])

    moved_names = {path.name for path in moved}
    assert DATABASE_NAME in moved_names
    assert f"{DATABASE_NAME}-wal" in moved_names
    assert f"{DATABASE_NAME}-shm" in moved_names
    assert not (legacy / DATABASE_NAME).exists()
    assert not (legacy / f"{DATABASE_NAME}-wal").exists()
    assert not (legacy / f"{DATABASE_NAME}-shm").exists()


def test_migrate_legacy_data_skipped_on_fallback(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / DATABASE_NAME).write_text("db", encoding="utf-8")
    target = DataDirectory(tmp_path / "data", mode="fallback")

    moved = migrate_legacy_data(target, [legacy])

    assert moved == []
    assert (legacy / DATABASE_NAME).exists()


def test_canary_write_probe_real_filesystem(tmp_path):
    target = tmp_path / "writable_dir"
    assert data_directory._test_directory_writable(target) is True
    # Verify no dangling canary probe files left behind
    assert not any(p.name.startswith(".write_test_") for p in target.iterdir())


def test_instances_dir_uses_shared_default_root_in_portable_mode(tmp_path, monkeypatch):
    import instance_registry

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("XDG_DATA_HOME", str(home))
    monkeypatch.setenv("APPDATA", str(home))

    portable_root = tmp_path / "app" / PORTABLE_DATA_DIRNAME
    portable_dir = DataDirectory(portable_root, mode="portable")
    set_data_directory(portable_dir)

    scoped_dir = instance_registry.instances_dir()
    assert scoped_dir == default_root() / "instances"


def test_application_dir_unfrozen_module_entrypoint(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "cli").mkdir(parents=True)
    (repo / "clip_mcp").mkdir(parents=True)
    cli_main = repo / "cli" / "__main__.py"
    mcp_main = repo / "clip_mcp" / "__main__.py"
    cli_main.write_text("", encoding="utf-8")
    mcp_main.write_text("", encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setattr(sys, "argv", [str(cli_main)])
    assert data_directory.application_dir() == repo
    monkeypatch.setattr(sys, "argv", [str(mcp_main)])
    assert data_directory.application_dir() == repo


# --- Process-wide accessor -------------------------------------------------


def test_set_overrides_and_reset_reresolves(tmp_path, monkeypatch):
    first = set_data_directory(tmp_path / "one")
    assert get_data_directory() == first

    second = set_data_directory(tmp_path / "two")
    assert get_data_directory() == second

    monkeypatch.setenv(ENV_OVERRIDE, str(tmp_path / "from-env"))
    reset_data_directory()
    assert get_data_directory().root == Path(os.path.abspath(tmp_path / "from-env"))

    reset_data_directory()


def test_data_directory_is_hashable_and_comparable(tmp_path):
    assert DataDirectory(tmp_path) == DataDirectory(tmp_path)
    assert len({DataDirectory(tmp_path), DataDirectory(tmp_path)}) == 1


@pytest.fixture(autouse=True)
def _restore_data_directory():
    """Keep the process-wide override from leaking between tests."""
    yield
    reset_data_directory()


def test_module_exposes_the_expected_artefact_names():
    assert data_directory.TMDB_CACHE_NAME == "tmdb_cache.db"
    assert data_directory.HISTORY_JSON_NAME == "rename_history.json"
    assert data_directory.LOG_NAME == "app.log"
    for name in (DATABASE_NAME, SETTINGS_NAME, TMDB_CACHE_NAME):
        assert name in data_directory.LEGACY_ARTEFACTS


# --- locate ----------------------------------------------------------------


def test_locate_prefers_the_data_directory(tmp_path):
    target = DataDirectory(tmp_path / "data")
    target.ensure()
    (target.root / SETTINGS_NAME).write_text("data", encoding="utf-8")
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / SETTINGS_NAME).write_text("legacy", encoding="utf-8")

    found = data_directory.locate(SETTINGS_NAME, target, [legacy])

    assert found == target.root / SETTINGS_NAME


def test_locate_falls_back_to_a_legacy_copy(tmp_path):
    target = DataDirectory(tmp_path / "data")
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / SETTINGS_NAME).write_text("{}", encoding="utf-8")

    found = data_directory.locate(SETTINGS_NAME, target, [legacy])

    assert found == legacy / SETTINGS_NAME


def test_locate_returns_none_when_absent_everywhere(tmp_path):
    assert data_directory.locate(SETTINGS_NAME, DataDirectory(tmp_path / "data"), [tmp_path]) is None


# --- Entry-point argument handling ----------------------------------------


def test_main_style_invocation_honours_the_data_dir_flag(tmp_path):
    """`main(["--data-dir", path])` must use that path — not silently drop the flag."""
    from rename_app import _application_args

    target = tmp_path / "explicit"
    args = _application_args(["--data-dir", str(target)])
    assert args == ["--data-dir", str(target)]

    resolved = resolve_data_dir(argv=args)
    assert resolved.root == target.resolve()


def test_main_style_invocation_accepts_the_equals_form(tmp_path):
    from rename_app import _application_args

    target = tmp_path / "explicit"
    resolved = resolve_data_dir(argv=_application_args([f"--data-dir={target}"]))
    assert resolved.root == target.resolve()


def test_gui_fallback_prompt_quit_exits_without_writing(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    import rename_app

    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / PORTABLE_MARKER_TXT).write_text("portable mode", encoding="utf-8")

    # Storage is not writable -> fallback mode
    monkeypatch.setattr(data_directory, "_test_directory_writable", lambda target: False)
    monkeypatch.setattr(data_directory, "application_dir", lambda: app_dir)
    monkeypatch.delenv(ENV_OVERRIDE, raising=False)

    # Force offscreen check to run
    monkeypatch.setenv("QT_QPA_PLATFORM", "windows")

    clicked = []

    def fake_exec(self):
        for btn in self.buttons():
            if btn.text() == "Quit":
                self._clicked = btn
                clicked.append("Quit")
                break
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: getattr(self, "_clicked", None))

    rc = rename_app.main(argv=[])
    assert rc == 0
    assert clicked == ["Quit"]


def test_application_args_default_to_the_real_command_line(monkeypatch):
    from rename_app import _application_args

    monkeypatch.setattr(sys, "argv", ["rename_app.py", "--data-dir", "X", "--verbose"])
    assert _application_args(None) == ["--data-dir", "X", "--verbose"]


# --- Ephemeral guard -------------------------------------------------------


def test_is_ephemeral_detects_the_system_temp_directory():
    assert data_directory.is_ephemeral(tempfile.gettempdir()) is True
    assert data_directory.is_ephemeral(Path(tempfile.gettempdir()) / "some" / "subdir") is True


def test_is_ephemeral_allows_a_permanent_location(tmp_path, monkeypatch):
    permanent = tmp_path / "permanent"
    monkeypatch.setattr(data_directory, "ephemeral_roots", lambda: [str(tmp_path / "tmp")])
    assert data_directory.is_ephemeral(permanent) is False
    assert data_directory.is_ephemeral(tmp_path / "tmp" / "inside") is True


def test_is_ephemeral_does_not_confuse_a_sibling_of_temp(tmp_path, monkeypatch):
    monkeypatch.setattr(data_directory, "ephemeral_roots", lambda: [str(tmp_path / "tmp")])
    # "tmp-other" must not be treated as living inside "tmp".
    assert data_directory.is_ephemeral(tmp_path / "tmp-other") is False


def test_is_ephemeral_covers_every_temp_root(tmp_path, monkeypatch):
    """A machine has several temp roots: CI splits TMP/TEMP from %LOCALAPPDATA%\\Temp."""
    scratch = tmp_path / "scratch"
    user_temp = tmp_path / "Temp"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(scratch))
    monkeypatch.setenv("TEMP", str(scratch))
    monkeypatch.setenv("TMP", str(scratch))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    # The user temp is ephemeral even though TMP/TEMP point at the scratch disk.
    assert data_directory.is_ephemeral(user_temp / "pytest-of-runner" / "test_x") is True
    assert data_directory.is_ephemeral(scratch / "nested") is True
    # On POSIX, /tmp itself is an ephemeral root, so pytest's tmp_path can
    # never host a non-ephemeral case — use a path outside every root instead.
    elsewhere = tmp_path / "elsewhere" if os.name == "nt" else Path("/opt/clip-renamer-elsewhere")
    assert data_directory.is_ephemeral(elsewhere) is False


def test_pytest_tmp_path_would_be_treated_as_ephemeral(tmp_path):
    """Regression guard: this is exactly the trap that moved real data once."""
    assert data_directory.is_ephemeral(tmp_path) is True, (
        f"tmp_path={tmp_path!s} gettempdir={tempfile.gettempdir()!s} roots={data_directory.ephemeral_roots()!r}"
    )


# --- TMDB defaults live in the Data Directory -----------------------------


def test_tmdb_defaults_resolve_inside_the_data_directory(tmp_path):
    import tmdb

    target = DataDirectory(tmp_path / "data")
    set_data_directory(target)

    assert Path(tmdb.default_cache_path()) == target.file("tmdb_cache.db")
    assert Path(tmdb.default_photo_dir()) == target.file("tmdb_photos")
    assert Path(tmdb.thumbnail_dir()) == target.file("tmdb_photos") / ".thumbs"
    assert Path(tmdb.default_settings_path()) == target.file("settings.json")
    assert os.path.isabs(tmdb.default_cache_path())


def test_default_tmdb_client_writes_its_cache_into_the_data_directory(tmp_path):
    """Regression guard: the default client must never create a cache in the cwd."""
    import tmdb

    target = DataDirectory(tmp_path / "data").ensure()
    set_data_directory(target)
    tmdb._DEFAULT_CLIENT = None

    client = tmdb.get_default_client()
    try:
        assert Path(client.db_path) == target.file("tmdb_cache.db")
        assert (target.root / "tmdb_cache.db").exists()
        assert not (Path(os.getcwd()) / "tmdb_cache.db").exists()
    finally:
        client.close()
        tmdb._DEFAULT_CLIENT = None
