"""Single executable entry point and packaged-runtime diagnostic."""
from __future__ import annotations

import json
from pathlib import Path
import sys


def self_test(output: Path) -> int:
    import subprocess
    import time
    import traceback
    result = {"ok": False, "compiled": "__compiled__" in globals()}
    root = None
    try:
        import bleak.backends.winrt.client
        import bleak.backends.winrt.scanner
        from winrt.windows.devices.radios import Radio, RadioState
        import serial
        import tkinter as tk
        from .ipc import _dpapi
        from .launch import app_command
        from .windows_app import MeterApp

        assert _dpapi(_dpapi(b"CodexMeter package check"), decrypt=True) == b"CodexMeter package check"
        root = tk.Tk()
        root.withdraw()
        app = MeterApp(root)
        root.update()
        from .panel_diagnostics import check_panel
        result["external_panel"] = check_panel(root, app)
        from .sleep_guard import SleepPreference
        import tempfile
        from .desktop_wrapper import bundled_binary
        with tempfile.TemporaryDirectory(prefix="codexmeter-wrapper-check-") as scratch:
            helper = Path(scratch) / "CodexMeterDesktopCLI.exe"
            helper.write_bytes(bundled_binary())
            import os
            snapshot = subprocess.run([str(helper), "--meter-snapshot"], input="[]", capture_output=True,
                                      text=True, timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
                                      env={**os.environ, "CODEX_HOME": scratch})
            assert json.loads(snapshot.stdout)["health"] == "inactive"
        result["desktop_wrapper"] = True
        live_preference = app.sleep_preference
        try:
            with tempfile.TemporaryDirectory(prefix="codexmeter-power-check-") as scratch:
                app.sleep_preference = SleepPreference(Path(scratch))
                app.show_sleep_status({})
                app.sleep_checkbox.invoke()
                assert not SleepPreference(Path(scratch)).enabled()
                app.sleep_checkbox.invoke()
                assert SleepPreference(Path(scratch)).enabled()
                result["keep_awake_checkbox"] = True
        finally:
            app.sleep_preference = live_preference
        from .pricing import PricingStore
        assert PricingStore().revisions()[-1]["prices"], "Bundled pricing seed missing"
        app.open_pricing()
        root.update()
        for child_window in root.winfo_children():
            if isinstance(child_window, tk.Toplevel):
                child_window.destroy()
        result["pricing_panel"] = True
        from .device_dialog import show_devices
        show_devices(root)
        root.update()
        display_dialog = next(w for w in root.winfo_children()
                              if isinstance(w, tk.Toplevel) and w.title().endswith("Displays"))
        widget_names = {str(w).split('.')[-1] for frame in display_dialog.winfo_children()
                        for w in frame.winfo_children()}
        assert {'connection_mode', 'apply_mode', 'auto_connect', 'maintenance_pause', 'maintenance_resume'} <= widget_names
        result['connection_maintenance_controls'] = True
        display_dialog.withdraw()
        root.update()
        display_dialog.destroy()
        result["displays_panel"] = True
        from .device_dialog_diagnostics import check_device_commands
        result['display_command_results'] = check_device_commands(root)
        # Constructed controls are checked without invoking live maintenance/mode changes.
        from .device_dialog import device_row
        fixture = device_row({'device_id':'codexmeter-000000000001', 'connected':True,
            'transport':'usb', 'connection_mode':'usb_only', 'connection_state':'usb_active'})
        assert fixture[5:7] == ('usb', 'usb_only')
        result['transport_status_projection'] = True
        from .update_dialog import show_updates
        from .updates import UpdateStore
        with tempfile.TemporaryDirectory(prefix="codexmeter-preference-check-") as scratch:
            store = UpdateStore(Path(scratch) / "updates.json")
            dialog = show_updates(root, store)
            root.update()
            modes = {w.winfo_name(): w for frame in dialog.winfo_children()
                     for w in frame.winfo_children() if w.winfo_name().startswith("updates_")}
            for mode in ("automatic", "disabled", "notify"):
                modes["updates_" + mode].invoke()
                assert UpdateStore(store.path).mode() == mode
            from .auto_update import PUBLIC_KEY
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            assert Ed25519PublicKey.from_public_bytes(PUBLIC_KEY).public_bytes_raw() == PUBLIC_KEY
            dialog.destroy()
        result["update_preference_checkbox"] = True
        command = app_command("cli", "devices", "list")
        child = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                               timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        if child.returncode:
            raise RuntimeError(child.stderr or child.stdout or f"Child exited {child.returncode}")
        json.loads(child.stdout)
        # Exercise the real GUI worker, subprocess launcher and result polling.
        app.command("devices", "list")
        deadline = time.monotonic() + 60
        while app.busy and time.monotonic() < deadline:
            root.update()
            time.sleep(0.02)
        assert not app.busy, "GUI command timed out"
        assert not app.status.get().startswith("Operation failed"), app.output.get("1.0", "end")
        json.loads(app.output.get("1.0", "end"))
        result.update(ok=True, tkinter=tk.TkVersion, bleak_winrt=True, dpapi=True,
                      gui_command=True, child_command=command, executable=sys.executable,
                      entrypoint=sys.argv[0])
        root.destroy()
        root = None
        from .tray_diagnostics import check_tray
        result["tray"] = check_tray()
    except Exception:
        result["ok"] = False
        result["error"] = traceback.format_exc()
    finally:
        if root is not None:
            root.destroy()
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "--apply-update":
        from .auto_update import worker
        return worker(*args[1:])
    if args and args[0] == "--daemon":
        from .daemon import main as daemon_main
        return daemon_main(args[1:])
    if args and args[0] == "--cli":
        from .cli import main as cli_main
        return cli_main(args[1:])
    if args and args[0] == "--self-test":
        if len(args) != 2:
            raise SystemExit("Usage: CodexMeter.exe --self-test OUTPUT.json")
        return self_test(Path(args[1]))
    if args:
        raise SystemExit("Use --daemon, --cli COMMAND, or no arguments for the control panel.")
    from .windows_tray import open_existing_panel
    if open_existing_panel():
        return 0
    from .daemon import main as daemon_main
    return daemon_main(["--show-control-panel"])
