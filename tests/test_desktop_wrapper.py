import asyncio
import json
import sqlite3

import pytest

from codexmeter import desktop_wrapper as wrapper
from codexmeter.chat_activity import ChatActivity
from codexmeter.compatibility import ContractError


@pytest.mark.parametrize("legacy_file", [True, False])
def test_sqlite_desktop_counts_and_read_updates(tmp_path, legacy_file):
    key = "electron-thread-read-state-v1"

    def badges(ids):
        return {"unreadByIdentity": {"account": {"local:host": ids, "durable:host": ["remote"]}}}

    if legacy_file:
        (tmp_path / ".codex-global-state.json").write_text(json.dumps({
            "projectless-thread-ids": ["stale", "old"], key: badges(["old"])}))
    settings = tmp_path / ".codex-global-state.sqlite"
    with sqlite3.connect(settings) as db:
        db.execute("CREATE TABLE settings(scope, key, value, PRIMARY KEY(scope, key)) WITHOUT ROWID")
        db.executemany("INSERT INTO settings VALUES ('global', ?, ?)", [
            ("thread-project-assignments", json.dumps({"run": {"projectKind": "local"}, "old": {}})),
            ("projectless-thread-ids", '["wait", "remote"]'),
            ("pinned-thread-ids", '["done", "child", "archived"]'),
            (key, json.dumps(badges(["run", "wait", "done", "section", "archived", "child"])))])
        db.execute("INSERT INTO settings VALUES ('atom', 'pinned-thread-ids', 'invalid')")
    with sqlite3.connect(tmp_path / "state_5.sqlite") as db:
        db.executescript("CREATE TABLE threads(id, archived, source, thread_section_id);"
                         "CREATE TABLE thread_spawn_edges(child_thread_id);"
                         "INSERT INTO thread_spawn_edges VALUES ('child')")
        db.executemany("INSERT INTO threads VALUES (?, ?, 'vscode', ?)", [
            (t, int(t == "archived"), "s" if t == "section" else None)
            for t in ("run", "wait", "done", "old", "remote", "stale", "section", "child", "archived")])
    with sqlite3.connect(tmp_path / "thread_history_1.sqlite") as db:
        db.execute("CREATE TABLE thread_turns(thread_id, status, rollout_ordinal)")
        db.executemany("INSERT INTO thread_turns VALUES (?, 'completed', 1)",
                       [(t,) for t in ("run", "wait", "done", "old", "remote", "section", "child", "archived")])

    def snapshot(home, roots):
        assert roots == {"run", "wait", "done", "old", "remote", "section"}
        return "ok", {"run": "running", "wait": "waiting"}

    def sample():
        activity = ChatActivity(tmp_path)
        asyncio.run(activity._wrapper_sample(None, snapshot, wrapper.sidebar_roots))
        return tuple(activity.payload.data[k] for k in ("run", "wait", "done"))

    assert sample() == (1, 1, 2)
    with sqlite3.connect(settings) as db:
        db.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(badges([])), key))
    assert sample() == (1, 1, 0)


@pytest.mark.parametrize("value", [None, "bad json", "{}"])
def test_invalid_sqlite_settings_never_use_stale_json(tmp_path, value):
    (tmp_path / ".codex-global-state.json").write_text('{"pinned-thread-ids": ["stale"]}')
    with sqlite3.connect(tmp_path / ".codex-global-state.sqlite") as db:
        db.execute("CREATE TABLE settings(scope, key, value)")
        if value is not None:
            db.execute("INSERT INTO settings VALUES ('global', 'pinned-thread-ids', ?)", (value,))
    with pytest.raises(ContractError):
        wrapper.sidebar_roots(tmp_path)


def test_sidebar_filters_hidden_helpers_and_archived_chats(tmp_path):
    (tmp_path / ".codex-global-state.json").write_text(json.dumps({
        "thread-project-assignments": {"project": "folder"}, "pinned-thread-ids": ["pin", "archived"],
        "projectless-thread-ids": ["plain", "pin"]}))
    with sqlite3.connect(tmp_path / "state_5.sqlite") as db:
        db.executescript("CREATE TABLE threads(id, archived, source); CREATE TABLE thread_spawn_edges(child_thread_id)")
        db.executemany("INSERT INTO threads VALUES (?, 0, 'vscode')", [(t,) for t in ("project", "pin", "plain", "helper")])
    assert wrapper.sidebar_roots(tmp_path) == {"project", "pin", "plain"}


def test_native_sidebar_chats_and_legacy_assignments_are_counted_together(tmp_path):
    (tmp_path / ".codex-global-state.json").write_text(json.dumps({"projectless-thread-ids": ["legacy"]}))
    with sqlite3.connect(tmp_path / "state_5.sqlite") as db:
        db.executescript("CREATE TABLE threads(id, archived, source, thread_section_id, project_id, is_pinned);"
                         "CREATE TABLE thread_spawn_edges(child_thread_id);"
                         "INSERT INTO thread_spawn_edges VALUES ('child')")
        db.executemany("INSERT INTO threads VALUES (?, ?, 'vscode', ?, ?, ?)", [
            ("legacy", 0, None, None, 0), ("section", 0, "s", None, 0),
            ("folder", 0, None, "p", 0), ("pin", 0, None, None, 1),
            ("hidden", 0, None, None, 0), ("child", 0, "s", None, 0), ("archived", 1, "s", None, 0)])
    assert wrapper.sidebar_roots(tmp_path) == {"legacy", "section", "folder", "pin"}


@pytest.mark.parametrize("data", [{}, {"thread-project-assignments": []}, {"pinned-thread-ids": [1]}])
def test_changed_sidebar_contract_is_unknown(tmp_path, data):
    (tmp_path / ".codex-global-state.json").write_text(json.dumps(data))
    with pytest.raises(ContractError):
        wrapper.sidebar_roots(tmp_path)


@pytest.mark.parametrize("data", [{"health": "protocol"}, {"health": "ok"}, {"health": "ok", "states": {"x": "busy"}},
                                  {"health": "ok", "states": {"hidden": "running"}}])
def test_changed_protocol_never_becomes_zero(data):
    with pytest.raises(ContractError, match="wrapper_protocol"):
        wrapper.validate_snapshot(data, {"x"})


def test_verified_empty_and_disconnected_are_distinct():
    assert wrapper.validate_snapshot({"health": "ok", "states": {}}, set()) == ("ok", {})
    assert wrapper.validate_snapshot({"health": "inactive"}, set()) == ("wrapper_inactive", {})


@pytest.mark.parametrize("health,expected", [("ok", (1, 1, 1)), ("wrapper_inactive", (None, None, 2))])
def test_counts_and_independent_unread_fallback(monkeypatch, tmp_path, health, expected):
    from codexmeter import chat_activity
    monkeypatch.setattr(chat_activity, "read_unread_snapshot", lambda *_: ({"a", "c"}, "test"))
    c = ChatActivity(tmp_path)
    asyncio.run(c._wrapper_sample(None, lambda *_: (health, {"a": "running", "b": "waiting"}),
                                  lambda _: {"a", "b", "c"}))
    assert tuple(c.payload.data[k] for k in ("run", "wait", "done")) == expected


def test_protocol_change_then_two_fresh_readings(monkeypatch, tmp_path):
    from codexmeter import chat_activity
    from codexmeter.compatibility import CompatibilityMonitor
    monitor = CompatibilityMonitor()
    lease = monitor.reader(("inventory", "unread", "stream"))
    tracker = ChatActivity(tmp_path, monitor)
    monkeypatch.setattr(chat_activity, "read_unread_snapshot", lambda *_: (set(), "account"))

    def sample(data):
        tracker.payload = tracker._payload(False)
        asyncio.run(tracker._wrapper_sample(lease, lambda _, ids: wrapper.validate_snapshot(data, ids),
                                            lambda _: {"chat"}))

    sample({"health": "protocol"})
    assert tracker.payload.data["run"] is None
    assert monitor.records["stream"].reason == "wrapper_protocol"
    assert monitor.records["stream"].incident
    for _ in range(2):
        sample({"health": "ok", "states": {"chat": "running"}})
    assert monitor.records["stream"].incident is None
    assert tracker.payload.data["run"] == 1


@pytest.mark.skipif(__import__("sys").platform != "win32", reason="Windows registry opt-in")
def test_install_disable_and_conflict_are_scoped(monkeypatch, tmp_path):
    from contextlib import nullcontext
    import winreg
    registry = {}
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.delenv(wrapper.VARIABLE, raising=False)
    monkeypatch.setattr(wrapper, "configured_cli", lambda: registry.get(wrapper.VARIABLE, ""))
    monkeypatch.setattr(wrapper, "bundled_binary", lambda: b"test helper")
    monkeypatch.setattr(winreg, "CreateKeyEx", lambda *args: nullcontext(registry))
    monkeypatch.setattr(winreg, "SetValueEx", lambda key, name, _, kind, value: key.update({name: value}))
    monkeypatch.setattr(winreg, "DeleteValue", lambda key, name: key.pop(name))
    monkeypatch.setattr(wrapper.ctypes.windll.user32, "SendMessageTimeoutW", lambda *args: 1)
    wrapper.configure(True)
    assert wrapper.enabled()
    assert wrapper.installed_path().read_bytes() == b"test helper"
    wrapper.configure(False)
    assert not wrapper.enabled()
    registry[wrapper.VARIABLE] = str(tmp_path / "another.exe")
    with pytest.raises(RuntimeError, match="preserved"):
        wrapper.configure(True)
    wrapper.configure(False)
    assert registry[wrapper.VARIABLE].endswith("another.exe")


def test_default_setup_and_remembered_opt_out(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(wrapper, "configure", calls.append)
    setup = wrapper.WrapperSetup(tmp_path)
    setup.reconcile()
    setup.reconcile()
    assert calls == [True]
    setup.preference.save(False)
    setup.reconcile()
    wrapper.WrapperSetup(tmp_path).reconcile()
    assert calls == [True, False, False]
    setup.preference.save(True)
    setup.reconcile()
    assert calls[-1] is True


def test_failed_upgrade_retries_after_unlock(tmp_path, monkeypatch):
    now = [0]
    calls = []
    def configure(enabled):
        calls.append(enabled)
        if len(calls) == 1:
            raise PermissionError("locked")
    monkeypatch.setattr(wrapper, "configure", configure)
    monkeypatch.setattr(wrapper.time, "monotonic", lambda: now[0])
    setup = wrapper.WrapperSetup(tmp_path)
    setup.reconcile()
    assert setup.error == "locked"
    setup.reconcile()
    assert calls == [True]
    now[0] = 61
    setup.reconcile()
    assert calls == [True, True] and not setup.error
