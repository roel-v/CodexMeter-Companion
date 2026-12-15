"""Signed stable Windows companion updates. Firmware is never downloaded."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid

from .persistence import atomic_write_json
from .settings import APP_DIR
from .updates import APP_VERSION, CURRENT_RELEASE, REPOSITORY, UpdateStore, release_key

PUBLIC_KEY = bytes.fromhex("d389374d5a72ff19cf7f3fdd2ba12d5b3065ffde270a58376bafaa4771095ccb")
MAX_BINARY = 128 * 1024 * 1024
WORKER = APP_DIR / "updater" / "install-worker.exe"


def version_key(version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){3}", version):
        raise ValueError("Invalid app version")
    return tuple(map(int, version.split(".")))


def verify_manifest(raw, signature, tag):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).verify(signature, raw)
    info = json.loads(raw)
    if (info["release_tag"] != tag or release_key(tag) <= release_key(CURRENT_RELEASE)
            or version_key(info["version"]) <= version_key(APP_VERSION)
            or info["repository"] != REPOSITORY or info["platform"] != "windows-x64"):
        raise ValueError("Not a newer Windows companion release")
    asset = info["artifacts"]["CodexMeter.exe"]
    if (type(asset["bytes"]) is not int or not 0 < asset["bytes"] <= MAX_BINARY
            or not re.fullmatch("[0-9a-f]{64}", asset["sha256"])):
        raise ValueError("Invalid signed artifact")
    return info["version"], asset


def check_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc not in {
            "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"}:
        raise ValueError("Unexpected update origin")


class ReleaseRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_asset(tag, name, limit):
    release_key(tag)
    url = f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}"
    with urllib.request.build_opener(ReleaseRedirects()).open(url, timeout=30) as response:
        check_url(response.url)
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversized asset")
        return data


def download(tag, allowed, fetch=fetch_asset):
    def get(name, limit):
        if not allowed():
            raise InterruptedError("Automatic updates disabled")
        return fetch(tag, name, limit)

    version, asset = verify_manifest(get("manifest.json", 65536), get("manifest.sig", 64), tag)
    data = get("CodexMeter.exe", asset["bytes"])
    if len(data) != asset["bytes"] or hashlib.sha256(data).hexdigest() != asset["sha256"]:
        raise ValueError("Executable does not match signed manifest")
    return version, data


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def stage(target, data):
    # A same-volume replacement leaves the registered startup path intact.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".codexmeter-", suffix=".tmp",
                                     delete=False) as out:
        path = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            path.unlink(missing_ok=True)
            raise
    if digest(path) != hashlib.sha256(data).digest():
        path.unlink(missing_ok=True)
        raise OSError("Staged update failed verification")
    return path


def spawn(command, **extra):
    env = dict(os.environ)
    env.pop("NUITKA_ONEFILE_PARENT", None)
    env.pop("CODEXMETER_BACKGROUND_ISOLATED", None)
    env.update(extra)
    return subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)


def launch_update(store, tag):
    if sys.platform != "win32" or "__compiled__" not in globals():
        raise RuntimeError("Automatic installation requires the standalone Windows app")
    target = Path(sys.argv[0]).resolve()
    WORKER.parent.mkdir(parents=True, exist_ok=True)
    if target == WORKER:
        raise ValueError("Invalid application path")
    temp = stage(WORKER, target.read_bytes())
    try:
        temp.replace(WORKER)
    finally:
        temp.unlink(missing_ok=True)
    if store.mode() != "automatic":
        return
    store.record_install(tag, "pending", "Verifying the signed Windows update…")
    args = sys.argv[2:] if sys.argv[1:2] == ["--daemon"] else []
    spawn([str(WORKER), "--apply-update", tag, str(target), str(os.getpid()), *args])


def request(kind):
    from .events import send_event
    return asyncio.run(send_event({"type": kind}))


def replace_when_closed(source, target, timeout=45):
    deadline = time.monotonic() + timeout
    while True:
        try:
            source.replace(target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.5)


def start_and_check(target, args, version):
    nonce = uuid.uuid4().hex
    command = [str(target), "--daemon", "--foreground", *args]
    child = spawn(command, CODEXMETER_UPDATE_START=nonce)
    deadline = time.monotonic() + 60
    successes = 0
    while child.poll() is None and time.monotonic() < deadline:
        time.sleep(1)
        try:
            state = request("ping")
            if (state.get("ok") and state.get("update_start") == nonce
                    and state.get("app_version") == version):
                successes += 1
                if successes >= 3 and child.poll() is None:
                    return True
            else:
                successes = 0
        except (OSError, ValueError, TimeoutError, RuntimeError):
            successes = 0
    if child.poll() is None:
        # Only the failed bootstrap we just launched and its onefile child.
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"),
                        "/PID", str(child.pid), "/T", "/F"], timeout=15,
                       capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        child.wait(timeout=15)
    return False


def install(target, candidate, version, args, stop, expected_hash, start=start_and_check):
    backup = stage(target, target.read_bytes())
    replaced = False
    try:
        if not stop():
            raise RuntimeError("Bridge did not acknowledge the update")
        try:
            replace_when_closed(candidate, target)
            replaced = True
            if digest(target) != expected_hash or not start(target, args, version):
                raise RuntimeError("New companion failed its startup check")
        except Exception:
            if replaced:
                replace_when_closed(backup, target)
            if not start(target, args, APP_VERSION):
                raise RuntimeError("Previous companion could not restart")
            return False
        return True
    finally:
        # The worker is also an independent copy of the previous executable.
        backup.unlink(missing_ok=True)


def worker(tag, target, pid, *args):
    store = UpdateStore()
    target = Path(target)
    def allowed():
        pending = store.install_status()
        return (store.mode() == "automatic" and pending.get("tag") == tag
                and pending.get("status") == "pending")

    def stop():
        live = request("ping")
        if any(d.get("maintenance") for d in live["devices"]["devices"]):
            raise RuntimeError("Display maintenance in progress")
        return (allowed() and live.get("app_pid") == int(pid)
                and live.get("app_path") == str(target)
                and live.get("app_version") == APP_VERSION and digest(target) == digest(WORKER)
                and request("shutdown").get("ok"))

    try:
        if (Path(sys.argv[0]).resolve() != WORKER.resolve() or not target.is_absolute()
                or target.suffix.lower() != ".exe" or target.resolve() == WORKER.resolve()
                or not allowed() or digest(target) != digest(WORKER)):
            raise ValueError("Unexpected install target")
        version, data = download(tag, allowed)
        candidate = stage(target, data)
        try:
            success = install(target, candidate, version, args, stop, hashlib.sha256(data).digest())
        finally:
            candidate.unlink(missing_ok=True)
        if not success:
            store.record_install(tag, "failed", "Update failed. The previous companion was restarted.")
            return 1
        store.record_install(tag, "installed", f"Installed Windows companion {version}.")
        return 0
    except Exception as exc:
        store.record_install(tag, "failed", f"Update failed ({type(exc).__name__}). Check the release or retry.")
        return 1
