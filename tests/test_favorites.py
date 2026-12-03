"""Tests for the editable-favorites persistence store."""

from __future__ import annotations

import fcntl
import json
import os
import threading

import backend.user_prefs as up
import pytest


def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(up, "_path", lambda: tmp_path / "settings.json")


def test_add_and_resolve(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    assert up.get_added() == set()
    up.add_favorite("firefox")
    assert "firefox" in up.get_added()
    assert up.resolve_favorite_ids(set()) == {"firefox"}


def test_remove_hides_auto_favorite(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    up.remove_favorite("dolphin")
    assert "dolphin" in up.get_removed()
    # An auto-detected favorite is hidden once removed.
    assert up.resolve_favorite_ids({"dolphin"}) == set()


def test_readd_clears_removed(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    up.remove_favorite("vlc")
    up.add_favorite("vlc")
    assert "vlc" not in up.get_removed()
    assert up.resolve_favorite_ids({"vlc"}) == {"vlc"}


def test_preserves_unrelated_keys(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    (tmp_path / "settings.json").write_text(json.dumps({"show-welcome": False}))
    up.add_favorite("gimp")
    data = json.loads((tmp_path / "settings.json").read_text())
    assert data["show-welcome"] is False  # untouched
    assert "gimp" in data["favorites-added"]


def test_resolve_union_minus_removed(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    up.add_favorite("kate")
    up.remove_favorite("steam")
    result = up.resolve_favorite_ids({"steam", "konsole"})
    assert result == {"kate", "konsole"}


def test_waits_for_another_window_writing(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    fd = os.open(tmp_path / "settings.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    released = threading.Event()

    def release():
        up._save({"show-welcome": False})
        released.set()
        os.close(fd)

    # Joined before the test ends, so a release after a failed wait never
    # writes into the next test's settings.
    timer = threading.Timer(0.1, release)
    timer.start()
    try:
        up.add_favorite("firefox")
    finally:
        timer.join()

    # It ran after the other writer, and kept that writer's change.
    assert released.is_set()
    assert "firefox" in up.get_added()
    assert up.get_show_welcome() is False


def test_gives_up_on_a_lock_held_too_long(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    fd = os.open(tmp_path / "settings.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(TimeoutError):
            up.add_favorite("firefox")
    finally:
        os.close(fd)
