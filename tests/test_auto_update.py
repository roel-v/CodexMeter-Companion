import hashlib
import json
from types import SimpleNamespace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from codexmeter import auto_update as auto
from codexmeter.updates import UpdateStore, CURRENT_RELEASE, APP_VERSION, REPOSITORY


TAG = "windows-c6-2099.12.31"
VERSION = "99.0.0.1"
DATA = b"companion fixture"
HASH = hashlib.sha256(DATA).digest()


def release():
    return dict(tag_name=TAG, prerelease=False, draft=False)


@pytest.fixture
def signed(monkeypatch):
    private = Ed25519PrivateKey.generate()
    monkeypatch.setattr(auto, "PUBLIC_KEY", private.public_key().public_bytes_raw())

    def build(**changes):
        manifest = dict(version=VERSION, release_tag=TAG, repository=REPOSITORY, platform="windows-x64",
                        artifacts={"CodexMeter.exe": {"bytes": len(DATA), "sha256": HASH.hex()}})
        manifest.update(changes)
        raw = json.dumps(manifest).encode()
        return {"manifest.json": raw, "manifest.sig": private.sign(raw), "CodexMeter.exe": DATA}
    return build


def test_preferences_preserve_explicit_consent(tmp_path):
    store = UpdateStore(tmp_path / "updates.json")
    assert store.mode() == "notify"
    for value, expected in [(False, "disabled"), (True, "notify")]:
        store.preferences_path.write_text(json.dumps({"automatic_checks": value}))
        assert store.mode() == expected
    for mode in ("automatic", "notify", "disabled"):
        store.set_mode(mode)
        assert UpdateStore(store.path).mode() == mode
    store.preferences_path.write_text('{"automatic_checks":true,"install_updates":"yes"}')
    assert store.mode() == "notify"
    store.preferences_path.write_text("{")
    assert store.mode() == "disabled"


def test_offer_is_explicit_and_never_loops_after_rollback(tmp_path):
    store = UpdateStore(tmp_path / "updates.json")
    calls = []

    def launch(store, tag):
        calls.append(tag)
        store.record_install(tag, "pending", "installing")

    state = store.check(fetch=release)
    for mode in ("notify", "disabled"):
        store.set_mode(mode)
        assert not store.maybe_install(state, launch)
    store.set_mode("automatic")
    assert not store.maybe_install(dict(state, tag=CURRENT_RELEASE), launch)
    assert not store.maybe_install(dict(state, current="old"), launch)
    assert store.maybe_install(state, launch)
    assert store.maybe_install(state, launch)
    assert store.display_message() == "installing"
    store.record_install(TAG, "failed", "rolled back")
    assert not store.maybe_install(state, launch)
    assert store.display_message() == "rolled back"
    assert calls == [TAG]
    store.record_install(None, "retry", "")
    assert store.maybe_install(state, launch)
    assert calls == [TAG, TAG]


def test_download_checks_signature_before_requesting_executable(signed):
    files = signed()
    calls = []

    def fetch(tag, name, size):
        assert tag == TAG
        calls.append(name)
        return files[name]
    assert auto.download(TAG, lambda: True, fetch) == (VERSION, DATA)
    assert calls == ["manifest.json", "manifest.sig", "CodexMeter.exe"]
    calls.clear()
    files["manifest.json"] += b" "
    with pytest.raises(InvalidSignature):
        auto.download(TAG, lambda: True, fetch)
    assert "CodexMeter.exe" not in calls


@pytest.mark.parametrize("changes", [
    {"version": APP_VERSION}, {"version": "0.0.0.1"}, {"version": "9"},
    {"platform": "other"}, {"repository": "fork"}, {"release_tag": CURRENT_RELEASE},
    {"artifacts": {"CodexMeter.exe": {"bytes": auto.MAX_BINARY+1, "sha256": HASH.hex()}}},
])
def test_even_signed_mismatches_are_rejected(signed, changes):
    files = signed(**changes)
    with pytest.raises(ValueError):
        auto.download(TAG, lambda: True, lambda tag, name, limit: files[name])


@pytest.mark.parametrize("data", [DATA[:-1], DATA + b"x", b"x" * len(DATA)])
def test_bad_executable(signed, data):
    files = signed()
    files["CodexMeter.exe"] = data
    with pytest.raises(ValueError):
        auto.download(TAG, lambda: True, lambda tag, name, limit: files[name])


def test_cancel_before_binary(signed):
    files = signed()
    enabled = iter([True, True, False])
    with pytest.raises(InterruptedError):
        auto.download(TAG, lambda: next(enabled), lambda tag, name, limit: files[name])


@pytest.mark.parametrize("url", ["http://github.com/x", "https://github.com.evil.example/x",
                                 "file:///local", "https://github.com@other.example/x"])
def test_redirect_allowlist(url):
    with pytest.raises(ValueError):
        auto.check_url(url)


@pytest.mark.parametrize("failure", [None, "launch", "health", "tamper", "busy"])
def test_install_and_recovery(tmp_path, failure):
    target = tmp_path / "CodexMeter.exe"
    target.write_bytes(b"old")
    prefs = tmp_path / "preferences"
    prefs.write_bytes(b"unchanged")
    candidate = auto.stage(target, DATA)
    starts = []

    def stop():
        if failure == "tamper":
            candidate.write_bytes(b"not signed")
        return failure != "busy"

    def start(exe, args, version):
        assert args == ["--no-prevent-sleep"]
        starts.append((exe.read_bytes(), version))
        if version == VERSION and failure == "launch":
            raise OSError("Unable to start")
        return version == APP_VERSION or failure != "health"

    def run():
        return auto.install(target, candidate, VERSION, ["--no-prevent-sleep"], stop, HASH, start)
    if failure == "busy":
        with pytest.raises(RuntimeError):
            run()
        assert not starts
    else:
        assert run() is (failure is None)
        assert starts[-1] == ((DATA, VERSION) if not failure else (b"old", APP_VERSION))
        assert not candidate.exists()
    assert target.read_bytes() == (b"old" if failure else DATA)
    assert prefs.read_bytes() == b"unchanged"


def test_start_checks_only_new_instance(monkeypatch):
    starts = {}
    child = SimpleNamespace(poll=lambda: None)

    def spawn(command, **env):
        starts.update(env)
        return child
    monkeypatch.setattr(auto, "spawn", spawn)
    monkeypatch.setattr(auto.time, "sleep", lambda _: None)
    replies = iter(["stale", "new", "new", "new"])

    def ping(kind):
        nonce = starts["CODEXMETER_UPDATE_START"] if next(replies) == "new" else "stale"
        return dict(ok=True, app_version=VERSION, update_start=nonce)
    monkeypatch.setattr(auto, "request", ping)
    assert auto.start_and_check("any", [], VERSION)
    assert list(replies) == []


@pytest.mark.parametrize("reason", ["ok", "maintenance", "wrong_process", "opt_out", "bad_signature"])
def test_worker_checks_live_daemon_before_shutdown(tmp_path, monkeypatch, signed, reason):
    store = UpdateStore(tmp_path / "updates.json")
    store.set_mode("automatic")
    store.record_install(TAG, "pending", "checking")
    target = tmp_path / "CodexMeter.exe"
    helper = tmp_path / "worker.exe"
    target.write_bytes(b"old")
    helper.write_bytes(b"old")
    monkeypatch.setattr(auto, "WORKER", helper)
    monkeypatch.setattr(auto.sys, "argv", [str(helper)])
    monkeypatch.setattr(auto, "UpdateStore", lambda: store)
    files = signed()
    if reason == "bad_signature":
        files["manifest.sig"] = bytes(64)
    download = auto.download
    monkeypatch.setattr(auto, "download", lambda tag, allowed:
                        download(tag, allowed, lambda tag, name, limit: files[name]))
    commands = []

    def request(kind):
        commands.append(kind)
        if reason == "opt_out":
            store.set_mode("notify")
        return {"ok": True, "app_pid": 43 if reason == "wrong_process" else 42,
                "app_version": APP_VERSION, "app_path": str(target),
                "devices": {"devices": [{"maintenance": reason == "maintenance"}]}}

    monkeypatch.setattr(auto, "request", request)
    install = auto.install
    monkeypatch.setattr(auto, "install", lambda *args: install(*args, start=lambda *a: True))
    success = reason == "ok"
    assert auto.worker(TAG, str(target), "42") == (0 if success else 1)
    assert ("shutdown" in commands) == success
    assert target.read_bytes() == (DATA if success else b"old")
    assert store.install_status()["status"] == ("installed" if success else "failed")
    assert not list(tmp_path.glob("*.tmp"))


def test_release_baseline_matches_release_notes():
    from pathlib import Path
    from codexmeter.updates import release_key
    root = Path(__file__).parents[1]
    tags = ["windows-c6-" + path.stem.removeprefix("release-").replace("-", ".")
            for path in (root / "docs").glob("release-20*.md")]
    assert max(tags, key=release_key) == CURRENT_RELEASE
    assert APP_VERSION in (root / "CHANGELOG.txt").read_text(encoding="utf-8").split("\n\n")[2]
