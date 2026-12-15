"""Exercise replacement and rollback with the actual onefile executable on Windows."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time


def exercise(binary, parent):
    with tempfile.TemporaryDirectory(dir=parent, prefix="update-check-") as work:
        root = Path(work).resolve()
        os.environ["USERPROFILE"] = str(root)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from codexmeter import auto_update as update
        if update.APP_DIR != root / ".codexmeter":
            raise RuntimeError("Refusing to use a live profile")
        update.APP_DIR.mkdir()
        (update.APP_DIR / ".validation-profile").touch()
        store = update.UpdateStore()
        store.set_mode("automatic")
        target = root / "CodexMeter.exe"
        shutil.copyfile(binary, target)
        args = ["--validation-mode", "--no-prevent-sleep"]
        data = target.read_bytes()
        expected = hashlib.sha256(data).digest()

        def ping():
            result = update.request("ping")
            assert result["validation_mode"] and result["app_path"] == str(target)
            return result["app_pid"]

        def stop():
            ping()
            return update.request("shutdown").get("ok")

        try:
            assert update.start_and_check(target, args, update.APP_VERSION)
            for label, payload, success in [
                    ("restart", data, True), ("rollback", b"invalid Windows image", False)]:
                old_pid = ping()
                candidate = update.stage(target, payload)
                result = update.install(target, candidate, update.APP_VERSION, args, stop,
                                        hashlib.sha256(payload).digest())
                assert result is success
                assert ping() != old_pid and update.digest(target) == expected
                assert store.mode() == "automatic"
                print(f"Packaged {label} passed, original path and preferences preserved", flush=True)
        finally:
            try:
                stop()
            except (OSError, ValueError):
                pass
            for _ in range(60):
                try:
                    target.unlink(missing_ok=True)
                    break
                except PermissionError:
                    time.sleep(.5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("scratch", type=Path)
    options = parser.parse_args()
    exercise(options.binary.resolve(), options.scratch.resolve())
