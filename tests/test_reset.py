"""Behavioural tests for the rewritten reset engine."""

from __future__ import annotations

import os
import subprocess
import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import pytest

import backend.reset_manager as rm
from backend.reset_manager import ResetMode, ResetStatus
from data.app_registry import AppEntry
from conftest import make_tree


def _entry(app_id="app", config=("~/.config/app",), skel=()):
    return AppEntry(
        app_id=app_id,
        name=app_id.title(),
        icon="",
        binary="/bin/true",
        category="system",
        config_paths=list(config),
        skel_paths=list(skel),
    )


# --------------------------------------------------------------------------- #
# Program default
# --------------------------------------------------------------------------- #
def test_program_default_removes_config(fake_home):
    make_tree(fake_home / ".config" / "app", {"a": "1", "b": "2"})
    res = rm.reset_app(_entry(), ResetMode.PROGRAM_DEFAULT)
    assert res.status is ResetStatus.SUCCESS
    assert not (fake_home / ".config" / "app").exists()


def test_program_default_missing_config_is_success(fake_home):
    res = rm.reset_app(_entry(), ResetMode.PROGRAM_DEFAULT)
    assert res.status is ResetStatus.SUCCESS
    assert res.removed_paths == []


# --------------------------------------------------------------------------- #
# BigLinux default (skel)
# --------------------------------------------------------------------------- #
def test_biglinux_default_restores_skel(fake_home, fake_skel, monkeypatch):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config", {"apprc": "USER"})
    entry = _entry(
        config=["~/.config/apprc"], skel=[str(fake_skel / ".config" / "apprc")]
    )
    res = rm.reset_app(entry, ResetMode.BIGLINUX_DEFAULT)
    assert res.status is ResetStatus.SUCCESS
    assert (fake_home / ".config" / "apprc").read_text() == "SKEL"


def test_biglinux_default_refuses_structural_skel(fake_home, fake_skel, monkeypatch):
    """A skel that maps to ~/.config must never wipe the whole directory."""
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config" / "firefox", {"prefs.js": "keepme"})
    entry = _entry(
        config=["~/.config/apprc"], skel=[str(fake_skel / ".config")]
    )  # structural dest ~/.config
    rm.reset_app(entry, ResetMode.BIGLINUX_DEFAULT)
    # Unrelated app config survives.
    assert (fake_home / ".config" / "firefox" / "prefs.js").read_text() == "keepme"


def test_no_defaults_for_structural_skel(fake_home, fake_skel, monkeypatch):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"x": "y"})
    entry = _entry(skel=[str(fake_skel / ".config")])
    assert rm.has_biglinux_defaults(entry) is False


def test_defaults_for_specific_skel(fake_home, fake_skel, monkeypatch):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "y"})
    entry = _entry(skel=[str(fake_skel / ".config" / "apprc")])
    assert rm.has_biglinux_defaults(entry) is True


def test_skel_outside_root_ignored(fake_home, fake_skel, tmp_path, monkeypatch):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    outside = tmp_path / "outside" / "evil"
    make_tree(outside.parent, {"evil": "x"})
    entry = _entry(skel=[str(outside)])
    assert rm.has_biglinux_defaults(entry) is False


@pytest.fixture
def look(tmp_path, monkeypatch):
    """Shipped themes and layouts and the installation's choice of them."""
    make_tree(tmp_path / "themes", {"biglinux": {}, "biglinux-dark": {}})
    make_tree(tmp_path / "kdebiglinux", {"new": {}, "classic": {}})
    make_tree(tmp_path / "defaults", {"theme": "biglinux\n", "desktop": "new\n"})
    monkeypatch.setattr(rm, "THEMES_ROOT", str(tmp_path / "themes"))
    monkeypatch.setattr(rm, "LAYOUTS_ROOT", str(tmp_path / "kdebiglinux"))
    monkeypatch.setattr(rm, "DEFAULT_CONFIG", str(tmp_path / "defaults"))
    return tmp_path / "defaults"


def _look_entry(fake_skel):
    return replace(_entry(config=["~/.config/apprc"], skel=[str(fake_skel / ".config" / "apprc")]),
                   biglinux_look=True)


@pytest.mark.parametrize("theme, layout, desktop, expected", [
    (None, None, "new", "biglinux new"),
    (None, None, "startkde-biglinux new", "biglinux new"),
    ("biglinux-dark", "classic", "new", "biglinux-dark classic"),
    ("orchis", "kunity", "new", "biglinux new"),
    ("../themes/biglinux-dark", "", "new", "biglinux new"),
])
def test_biglinux_default_requests_look_in_use(fake_home, fake_skel, look, monkeypatch, theme, layout, desktop, expected):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    (look / "desktop").write_text(desktop + "\n")
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config", {"apprc": "USER", "big_reset_plasma_look": "old request\n"})
    if theme is not None:
        (fake_home / ".big_desktop_theme").write_text(theme + "\n")
    if layout is not None:
        make_tree(fake_home / ".kdebiglinux", {"lastused": layout + "\n"})
    res = rm.reset_app(_look_entry(fake_skel), ResetMode.BIGLINUX_DEFAULT)
    assert res.status is ResetStatus.SUCCESS
    assert (fake_home / ".config" / "apprc").read_text() == "SKEL"
    assert (fake_home / ".config" / "big_reset_plasma_look").read_text() == expected + "\n"


@pytest.mark.parametrize("theme, desktop", [(None, None), ("missing", "new"), ("biglinux", "missing")])
def test_biglinux_default_needs_shipped_look(fake_home, fake_skel, look, monkeypatch, theme, desktop):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config", {"apprc": "USER"})
    for name, text in (("theme", theme), ("desktop", desktop)):
        if text is None:
            (look / name).unlink()
        else:
            (look / name).write_text(text + "\n")
    entry = _look_entry(fake_skel)
    assert rm.has_biglinux_defaults(entry) is False
    res = rm.reset_app(entry, ResetMode.BIGLINUX_DEFAULT)
    assert res.status is ResetStatus.FAILED
    assert (fake_home / ".config" / "apprc").read_text() == "USER"
    assert not (fake_home / ".config" / "big_reset_plasma_look").exists()


def test_program_default_drops_look_request(fake_home, fake_skel, look):
    make_tree(fake_home / ".config", {"apprc": "USER", "big_reset_plasma_look": "biglinux new\n"})
    res = rm.reset_app(_look_entry(fake_skel), ResetMode.PROGRAM_DEFAULT)
    assert res.status is ResetStatus.SUCCESS
    assert not (fake_home / ".config" / "apprc").exists()
    assert not (fake_home / ".config" / "big_reset_plasma_look").exists()


def test_import_drops_look_request(fake_home, fake_skel, look, monkeypatch):
    import backend.backup_manager as bm
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config", {"apprc": "MINE"})
    monkeypatch.setattr(bm, "APP_REGISTRY", [_look_entry(fake_skel)])
    res = rm.reset_app(_look_entry(fake_skel), ResetMode.BIGLINUX_DEFAULT, backup_first=True)
    assert (fake_home / ".config" / "big_reset_plasma_look").exists()
    restored = bm.import_backup(res.backup_path)
    assert restored.success, restored.message
    assert (fake_home / ".config" / "apprc").read_text() == "MINE"
    assert not (fake_home / ".config" / "big_reset_plasma_look").exists()


def test_no_look_through_linked_config(fake_home, fake_skel, look, tmp_path):
    make_tree(tmp_path / "dotfiles", {"apprc": "USER"})
    (fake_home / ".config").symlink_to(tmp_path / "dotfiles")
    assert rm.has_biglinux_defaults(_look_entry(fake_skel)) is False


# --------------------------------------------------------------------------- #
# Rollback
# --------------------------------------------------------------------------- #
def test_reset_rollback_on_skel_failure(fake_home, fake_skel, monkeypatch):
    monkeypatch.setattr(rm, "SKEL_ROOT", str(fake_skel))
    make_tree(fake_skel / ".config", {"apprc": "SKEL"})
    make_tree(fake_home / ".config", {"apprc": "USER"})
    entry = _entry(
        config=["~/.config/apprc"], skel=[str(fake_skel / ".config" / "apprc")]
    )

    def boom(*a, **k):
        raise OSError("copy failed")

    monkeypatch.setattr(rm.shutil, "copy2", boom)

    res = rm.reset_app(entry, ResetMode.BIGLINUX_DEFAULT)
    assert res.status is ResetStatus.FAILED
    # Failed staging never touched the original user config.
    assert (fake_home / ".config" / "apprc").read_text() == "USER"
    leftovers = [
        p for p in os.listdir(fake_home) if p.startswith(".biglinux-config-reset")
    ]
    assert leftovers == []


# --------------------------------------------------------------------------- #
# Backup before reset
# --------------------------------------------------------------------------- #
def test_backup_first_creates_backup(fake_home, tmp_path, monkeypatch):
    make_tree(fake_home / ".config" / "app", {"a": "data"})
    res = rm.reset_app(_entry(), ResetMode.PROGRAM_DEFAULT, backup_first=True)
    assert res.status is ResetStatus.SUCCESS
    assert res.backup_path and os.path.exists(res.backup_path)
    # And it is a valid, importable backup.
    import backend.backup_manager as bm

    assert bm.verify_backup(res.backup_path)[0] is True


# --------------------------------------------------------------------------- #
# Precise process matching (uses our own child process)
# --------------------------------------------------------------------------- #
def _executable_dir(tmp_path):
    """A private copy of sleep is needed so that no unrelated process of the
    user can match (the shared /usr/bin/sleep would). /tmp is often mounted
    noexec, so fall back to a private directory next to the tests."""
    if not os.statvfs(tmp_path).f_flag & os.ST_NOEXEC:
        return tmp_path, None
    tests = os.path.dirname(__file__)
    if not os.statvfs(tests).f_flag & os.ST_NOEXEC:
        directory = tempfile.mkdtemp(prefix=".exec-", dir=tests)
        return Path(directory), directory
    pytest.skip("no private directory allows execution (noexec mounts)")


def test_get_running_pids_and_kill(fake_home, tmp_path):
    directory, cleanup = _executable_dir(tmp_path)
    executable = directory / "private-sleeper"
    shutil.copy2(shutil.which("sleep"), executable)
    sleeper = subprocess.Popen([str(executable), "30"])
    try:
        entry = AppEntry(
            app_id="sleep",
            name="Sleep",
            icon="",
            binary=str(executable),
            category="system",
            config_paths=[],
            process_name="sleep",
        )
        time.sleep(0.2)
        pids = rm.get_running_pids(entry)
        assert sleeper.pid in pids
        assert rm.kill_app(entry) is True
        time.sleep(0.2)
        assert sleeper.poll() is not None
    finally:
        if sleeper.poll() is None:
            sleeper.kill()
        sleeper.wait(timeout=2)
        if cleanup:
            shutil.rmtree(cleanup)


def test_get_running_pids_no_false_positive(fake_home):
    # A binary that is not running must yield no pids.
    entry = AppEntry(
        app_id="nope",
        name="Nope",
        icon="",
        binary="/usr/bin/this-binary-does-not-exist-xyz",
        category="system",
        config_paths=[],
        process_name="this-binary-xyz-nope",
    )
    assert rm.get_running_pids(entry) == []
