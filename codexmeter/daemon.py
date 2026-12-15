"""CodexMeter macOS daemon."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import time
import threading
from collections.abc import Awaitable, Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TextIO

from .device_identity import DeviceIdentity
from .device_registry import DeviceConfig, DeviceRegistry
from .events import EventServer
from .limits import (
    UsageSnapshot,
    UsageSnapshotDecision,
    UsageSnapshotStabilizer,
    is_suspicious_initial_snapshot,
    merge_missing_token_activity,
)
from .device_manager import DeviceManager
from .payloads import Payload, build_activity_payload, build_usage_payload
from .persistence import atomic_write_json
from .provider import CodexUsageProvider
from .pricing import pricing_monitor_loop
from .updates import APP_VERSION, update_monitor_loop
from .queueing import put_latest
from .screen_policy import screen_policy_loop
from .settings import (
    ACTIVITY_SWEEP_INTERVAL_SEC,
    ACTIVITY_TTL_SEC,
    APP_DIR,
    AUTO_SCREEN_TIMEOUT_SEC,
    BLE_ACK_TIMEOUT_SEC,
    BLE_CONNECT_TIMEOUT_SEC,
    BLE_DISCONNECT_TIMEOUT_SEC,
    BLE_HEALTHCHECK_INTERVAL_SEC,
    BLE_NOTIFY_TIMEOUT_SEC,
    BLE_WRITE_TIMEOUT_SEC,
    DAEMON_LOCK_FILE,
    LOCK_POLL_INTERVAL_SEC,
    LOG_FILE,
    LOG_MAX_TOTAL_BYTES,
    POLL_INTERVAL_SEC,
)
from .supervision import supervise

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

USAGE_CACHE_FILE = APP_DIR / "last_usage_snapshot.json"
PayloadSink = Callable[[Payload], Awaitable[None]]


class DaemonAlreadyRunning(RuntimeError):
    pass


class DaemonLock:
    def __init__(self, path: Path = DAEMON_LOCK_FILE) -> None:
        self.path = path
        self.handle: TextIO | None = None

    def __enter__(self) -> "DaemonLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+", encoding="ascii")
        try:
            if sys.platform == "win32":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            raise DaemonAlreadyRunning("CodexMeter daemon is already running") from exc
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
        self.handle = handle
        return self

    def __exit__(self, *_exc: object) -> None:
        if self.handle is None:
            return
        handle = self.handle
        self.handle = None
        if sys.platform == "win32":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


async def quota_loop(
    provider: CodexUsageProvider,
    sink: PayloadSink,
    stop_event: asyncio.Event,
    poll_interval: int,
    resumed: asyncio.Event,
) -> None:
    from .compatibility import SupersededObservation
    cached_snapshot = load_cached_usage_snapshot()
    if cached_snapshot is not None:
        logging.info(
            "Loaded cached usage h5=%s d7=%s h5r=%s d7r=%s td=%s t7=%s status=%s",
            cached_snapshot.h5_remaining_percent,
            cached_snapshot.d7_remaining_percent,
            cached_snapshot.h5_resets_at,
            cached_snapshot.d7_resets_at,
            cached_snapshot.today_tokens,
            cached_snapshot.last_7d_tokens,
            cached_snapshot.status,
        )
    last_usage_payload = (
        build_usage_payload(cached_snapshot) if cached_snapshot is not None else None
    )
    stabilizer = UsageSnapshotStabilizer(trusted=cached_snapshot)
    replay_cached = cached_snapshot is not None
    while not stop_event.is_set():
        if replay_cached or resumed.is_set():
            resumed.clear()
            replay_cached = False
            if last_usage_payload is not None:
                await sink(build_stale_usage_payload(last_usage_payload))
        try:
            try:
                raw_snapshot = await provider.fetch()
            except (asyncio.CancelledError, SupersededObservation):
                raise
            except Exception:
                logging.exception("Failed to fetch Codex usage")
                raw_snapshot = UsageSnapshot("codex", None, None, None, None, "stale", int(time.time()))
            if resumed.is_set():
                continue  # A pre-sleep request cannot confirm post-resume freshness.
            if getattr(provider, "monitor", None) is None:
                raw_snapshot = merge_missing_token_activity(raw_snapshot, stabilizer.trusted)
            if stabilizer.trusted is None and is_suspicious_initial_snapshot(raw_snapshot):
                logging.warning(
                    "Rejected suspicious initial usage sample raw_h5=%s raw_d7=%s "
                    "raw_h5r=%s raw_d7r=%s",
                    raw_snapshot.h5_remaining_percent,
                    raw_snapshot.d7_remaining_percent,
                    raw_snapshot.h5_resets_at,
                    raw_snapshot.d7_resets_at,
                )
            else:
                decision = stabilizer.stabilize(raw_snapshot)
                snapshot = decision.snapshot
                if getattr(provider, "monitor", None) is not None:
                    from dataclasses import replace
                    snapshot = replace(snapshot, today_tokens=raw_snapshot.today_tokens,
                        last_7d_tokens=raw_snapshot.last_7d_tokens, token_details=raw_snapshot.token_details)
                payload = build_usage_payload(snapshot)
                last_usage_payload = payload
                await sink(payload)
                log_usage_decision(raw_snapshot, decision)
                if decision.accepted:
                    save_cached_usage_snapshot(snapshot)
        except SupersededObservation:
            pass  # A newer reader owns the result; do not publish stale data.
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Failed to fetch Codex usage")
            if last_usage_payload is not None:
                stale_payload = build_stale_usage_payload(last_usage_payload)
                await sink(stale_payload)
                logging.info("Queued stale usage heartbeat after fetch failure")

        try:
            if not stop_event.is_set():
                await asyncio.wait_for(resumed.wait(), timeout=poll_interval)
        except asyncio.TimeoutError:
            pass


def log_usage_decision(
    raw_snapshot: UsageSnapshot,
    decision: UsageSnapshotDecision,
) -> None:
    snapshot = decision.snapshot
    if decision.accepted or decision.reason == "quota_unavailable":
        logging.info(
            "Queued usage h5=%s d7=%s h5r=%s d7r=%s td=%s t7=%s status=%s decision=%s",
            snapshot.h5_remaining_percent,
            snapshot.d7_remaining_percent,
            snapshot.h5_resets_at,
            snapshot.d7_resets_at,
            snapshot.today_tokens,
            snapshot.last_7d_tokens,
            snapshot.status,
            decision.reason,
        )
        return

    logging.warning(
        "Rejected transient usage sample reason=%s raw_h5=%s raw_d7=%s "
        "raw_h5r=%s raw_d7r=%s queued_h5=%s queued_d7=%s queued_h5r=%s queued_d7r=%s",
        decision.reason,
        raw_snapshot.h5_remaining_percent,
        raw_snapshot.d7_remaining_percent,
        raw_snapshot.h5_resets_at,
        raw_snapshot.d7_resets_at,
        snapshot.h5_remaining_percent,
        snapshot.d7_remaining_percent,
        snapshot.h5_resets_at,
        snapshot.d7_resets_at,
    )


def load_cached_usage_snapshot(
    path: object = USAGE_CACHE_FILE,
) -> UsageSnapshot | None:
    path_obj = Path(path)
    try:
        with path_obj.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    snapshot = usage_snapshot_from_cache(data)
    if snapshot is not None and snapshot.status == "stale":
        return None  # Older companions could overwrite the cache during an outage.
    if snapshot is not None and is_suspicious_initial_snapshot(snapshot):
        logging.warning("Ignoring suspicious cached usage snapshot")
        return None
    return snapshot


def save_cached_usage_snapshot(
    snapshot: UsageSnapshot,
    path: object = USAGE_CACHE_FILE,
) -> None:
    path_obj = Path(path)
    try:
        atomic_write_json(path_obj, usage_snapshot_to_cache(snapshot))
    except OSError:
        logging.exception("Failed to save usage cache")


def usage_snapshot_to_cache(snapshot: UsageSnapshot) -> dict[str, object]:
    return {
        "source": snapshot.source,
        "h5_remaining_percent": snapshot.h5_remaining_percent,
        "h5_resets_at": snapshot.h5_resets_at,
        "d7_remaining_percent": snapshot.d7_remaining_percent,
        "d7_resets_at": snapshot.d7_resets_at,
        "status": snapshot.status,
        "generated_at": snapshot.generated_at,
        "today_tokens": snapshot.today_tokens,
        "last_7d_tokens": snapshot.last_7d_tokens,
        "token_details": snapshot.token_details,
    }


def usage_snapshot_from_cache(data: dict[str, object]) -> UsageSnapshot | None:
    source = data.get("source")
    status = data.get("status")
    generated_at = _cache_int(data.get("generated_at"))
    if not isinstance(source, str) or not isinstance(status, str) or generated_at is None:
        return None

    return UsageSnapshot(
        source=source,
        h5_remaining_percent=_cache_int(data.get("h5_remaining_percent")),
        h5_resets_at=_cache_int(data.get("h5_resets_at")),
        d7_remaining_percent=_cache_int(data.get("d7_remaining_percent")),
        d7_resets_at=_cache_int(data.get("d7_resets_at")),
        status=status,
        generated_at=generated_at,
        today_tokens=_cache_int(data.get("today_tokens")),
        last_7d_tokens=_cache_int(data.get("last_7d_tokens")),
        token_details=data.get("token_details") if isinstance(data.get("token_details"), dict) else None,
    )


def _cache_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def build_stale_usage_payload(payload: Payload, now: int | None = None) -> Payload:
    data = dict(payload.data)
    data["st"] = "stale"
    data["t"] = int(time.time() if now is None else now)
    return Payload("usage", data)


async def run_daemon(args: argparse.Namespace, desktop=None, diagnostics=None) -> None:
    validation_mode = getattr(args, "validation_mode", False)
    if validation_mode and not (APP_DIR / ".validation-profile").is_file():
        raise ValueError("Validation mode requires a disposable profile marker")
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stop() -> None:
        logging.info("Stopping CodexMeter daemon")
        stop_event.set()

    if desktop is not None:
        desktop.bind_shutdown(lambda: loop.call_soon_threadsafe(stop))

    signals = (signal.SIGINT, signal.SIGTERM) if threading.current_thread() is threading.main_thread() else ()
    for sig in signals:
        try:
            loop.add_signal_handler(sig, stop)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop())

    from .compatibility import CompatibilityMonitor
    monitor = CompatibilityMonitor(APP_DIR / "compatibility-incidents.json",
        components=None if sys.platform == "win32" else ["quota", "tokens"])
    from .pricing import PRICING_DIR
    provider = CodexUsageProvider(
        report_path=PRICING_DIR / "usage-report.json",
        monitor=monitor,
        codex_bin=args.codex_bin,
        timeout_sec=args.timeout,
        refresh_token=args.refresh_token,
    )
    registry = DeviceRegistry.load()

    def bind_identity(config: DeviceConfig, identity: DeviceIdentity) -> DeviceConfig:
        if (config.device_id == identity.device_id and config.name == identity.name
                and config.metadata == identity.metadata):
            return config
        updated = DeviceConfig(
            device_id=identity.device_id,
            short_id=identity.short_id,
            alias=config.alias,
            enabled=config.enabled,
            name=identity.name,
            macos_uuid=config.macos_uuid,
            legacy=False,
            metadata=identity.metadata,
            connection_mode=config.connection_mode,
            maintenance=config.maintenance,
        )
        registry.upsert(updated)
        try:
            registry.save()
        except OSError:
            logging.exception(
                "Failed to persist identity binding for CodexMeter %s", updated.label
            )
        else:
            logging.info(
                "Bound CodexMeter %s to identity %s",
                updated.label,
                identity.device_id,
            )
        return updated

    manager = DeviceManager(
        registry.devices,
        scan_timeout_sec=args.scan_timeout,
        scan_interval_sec=args.scan_interval,
        connect_timeout_sec=args.ble_connect_timeout,
        disconnect_timeout_sec=args.ble_disconnect_timeout,
        write_timeout_sec=args.ble_write_timeout,
        ack_timeout_sec=args.ble_ack_timeout,
        notify_timeout_sec=args.ble_notify_timeout,
        healthcheck_interval_sec=args.ble_healthcheck_interval,
        fallback_device_name=args.device_name,
        fallback_when_empty=not registry.devices,
        identity_observer=bind_identity,
        registry=registry,
        screen_timeout_sec=args.auto_screen_timeout,
    )
    from .chat_activity import ChatActivity
    recovery = None
    if sys.platform == "win32":
        from .bluetooth_recovery import BluetoothRecovery
        recovery = BluetoothRecovery(manager.bluetooth_status)
        manager.discovery.after_scan = recovery.observe
    chats = ChatActivity(monitor=monitor) if sys.platform == "win32" and not validation_mode else None
    await manager.broadcast(chats.payload if chats else build_activity_payload(0))

    async def sink(payload: Payload) -> None:
        if chats is not None and payload.kind == "activity":
            payload = chats.payload
        elif chats is not None and payload.kind == "alert":
            # Hook completion counts must not overwrite live desktop counts.
            payload = Payload(payload.kind, {k: v for k, v in payload.data.items() if k != "run"})
        await manager.broadcast(payload)

    from .sleep_guard import CodexSleepGuard, SleepPreference, observe_with_guard
    sleep_preference = SleepPreference(APP_DIR)
    guard = CodexSleepGuard(sleep_preference.enabled()) if chats and args.prevent_sleep else None

    wrapper_setup = None
    if chats is not None:
        from .desktop_wrapper import WrapperSetup
        wrapper_setup = WrapperSetup(APP_DIR)

    def sleep_status():
        return {"wrapper_setup_error": wrapper_setup.error if wrapper_setup else "",
                "wrapper_restart_needed": bool(chats and chats.status.get("reason") == "wrapper_inactive"),
                "preventing_sleep": bool(guard and guard.handle),
                "prevent_sleep_enabled": bool(guard and guard.enabled),
                "prevent_sleep_overridden": not args.prevent_sleep}

    def status_provider() -> dict[str, object]:
        snapshot = manager.status()
        for device in snapshot.get("devices", []):
            device["metric_validity"] = "supported" if "metric_validity" in device.get("capabilities", []) else "upgrade_required"
            if device["metric_validity"] != "supported":
                device["metric_validity_note"] = (
                    "Update display firmware for correct unknown/partial task counts. Older Ball firmware may show zero.")
        status = {"devices": snapshot, "compatibility": monitor.snapshot(), "validation_mode": validation_mode}
        status.update(app_version=APP_VERSION, app_pid=os.getpid(), app_path=str(Path(sys.argv[0]).resolve()),
                      update_start=os.environ.get("CODEXMETER_UPDATE_START"))
        if recovery is not None:
            status["bluetooth_recovery"] = recovery.status()
        if chats is not None:
            status["chat_activity"] = dict(chats.status, **sleep_status())
        if desktop is not None:
            status["tray"] = desktop.snapshot
        return status

    from .power_events import power_event_loop
    quota_resumed = asyncio.Event()

    async def compatibility_loop():
        from .compatibility_versions import local_versions
        next_versions = 0
        while not stop_event.is_set():
            try:
                if wrapper_setup is not None:
                    await asyncio.to_thread(wrapper_setup.reconcile)
                if time.monotonic() >= next_versions:
                    monitor.versions = await asyncio.to_thread(local_versions, args.codex_bin)
                    monitor.host_presence(monitor.versions.get("desktop_running"))
                    next_versions = time.monotonic() + 60
                if chats is not None:
                    chats.desktop_running = monitor.versions.get("desktop_running")
                if guard is not None:
                    guard.set_enabled(sleep_preference.enabled())
                monitor.tick()
                snapshot = monitor.snapshot()
                if desktop is not None:
                    desktop.commands.put(("compatibility_status", snapshot))
                    desktop.commands.put(("sleep_status", sleep_status()))
                    notice = monitor.notifications()
                    if notice:
                        desktop.commands.put(("compatibility_warning", notice))
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.warning("Compatibility monitor observation failed")
            await asyncio.sleep(1)

    async def tray_status_loop():
        while not stop_event.is_set():
            desktop.publish_status(manager.status())
            await asyncio.sleep(1)

    event_server = EventServer(
        sink,
        status_provider=status_provider,
        activity_ttl=args.activity_ttl,
        activity_sweep_interval=args.activity_sweep_interval,
        verify_task_starts=True,
        open_control_panel=desktop.open_control_panel if desktop is not None else None,
        device_controller=manager.control_device,
        device_operator=manager.device_operation,
        validation_mode=validation_mode,
    )

    await supervise(
        stop_event,
        {
            **({"diagnostics": diagnostics.heartbeat(stop_event, desktop)} if diagnostics else {}),
            **({"chat_activity": (observe_with_guard(chats, manager.broadcast, stop_event, guard)
                                if guard else chats.run(manager.broadcast, stop_event))} if chats else {}),
            **({"tray_status": tray_status_loop()} if desktop is not None else {}),
            **({"compatibility": compatibility_loop(),
                "power_events": power_event_loop(monitor, stop_event, on_resume=quota_resumed.set)} if not validation_mode else {}),
            "events": event_server.run(stop_event),
            **({"quota": quota_loop(provider, sink, stop_event, args.poll_interval, quota_resumed),
                "pricing": pricing_monitor_loop(stop_event, desktop),
                "updates": update_monitor_loop(stop_event, desktop)} if not validation_mode else {}),
            "screen_policy": screen_policy_loop(
                sink,
                stop_event,
                timeout_sec=args.auto_screen_timeout,
                poll_interval_sec=args.lock_poll_interval,
                connect_control_setter=manager.set_connect_control,
                policy=manager.policy,
            ),
            "devices": manager.run(stop_event),
        },
    )


def configure_logging(level: str, foreground: bool) -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [build_file_handler()]
    if foreground:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def build_file_handler(
    path: Path = LOG_FILE,
    total_bytes: int = LOG_MAX_TOTAL_BYTES,
) -> RotatingFileHandler:
    return RotatingFileHandler(
        path,
        maxBytes=total_bytes // 2,
        backupCount=1,
        encoding="utf-8",
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the CodexMeter host daemon.")
    parser.add_argument("--validation-mode", action="store_true", help="Isolated fixture profile only; disables live telemetry producers")
    parser.add_argument("--prevent-sleep", action=argparse.BooleanOptionalAction, default=True,
                        help="Keep Windows awake during active local Codex turns")
    parser.add_argument("--codex-bin", default="codex")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--poll-interval", type=int, default=POLL_INTERVAL_SEC)
    parser.add_argument("--scan-timeout", type=float, default=8.0)
    parser.add_argument("--scan-interval", type=float, default=8.0)
    parser.add_argument(
        "--ble-connect-timeout", type=float, default=BLE_CONNECT_TIMEOUT_SEC
    )
    parser.add_argument(
        "--ble-disconnect-timeout", type=float, default=BLE_DISCONNECT_TIMEOUT_SEC
    )
    parser.add_argument("--ble-write-timeout", type=float, default=BLE_WRITE_TIMEOUT_SEC)
    parser.add_argument("--ble-ack-timeout", type=float, default=BLE_ACK_TIMEOUT_SEC)
    parser.add_argument("--ble-notify-timeout", type=float, default=BLE_NOTIFY_TIMEOUT_SEC)
    parser.add_argument(
        "--ble-healthcheck-interval",
        type=float,
        default=BLE_HEALTHCHECK_INTERVAL_SEC,
    )
    parser.add_argument("--auto-screen-timeout", type=float, default=AUTO_SCREEN_TIMEOUT_SEC)
    parser.add_argument("--lock-poll-interval", type=float, default=LOCK_POLL_INTERVAL_SEC)
    parser.add_argument("--activity-ttl", type=float, default=ACTIVITY_TTL_SEC)
    parser.add_argument(
        "--activity-sweep-interval",
        type=float,
        default=ACTIVITY_SWEEP_INTERVAL_SEC,
    )
    parser.add_argument("--device-name", default="CodexMeter")
    parser.add_argument("--refresh-token", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--foreground", action="store_true")
    parser.add_argument("--show-control-panel", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    from .launch import detach_background_daemon
    if detach_background_daemon(argv):
        return 0
    args = parse_args(argv)
    configure_logging(args.log_level, foreground=args.foreground)
    try:
        with DaemonLock():
            from .diagnostics import RunDiagnostics
            with RunDiagnostics(APP_DIR / "diagnostics") as diagnostics:
                if sys.platform == "win32":
                    from .windows_tray import WindowsTray
                    desktop = WindowsTray(show_panel=args.show_control_panel)
                    desktop.run(lambda: asyncio.run(run_daemon(args, desktop, diagnostics)))
                else:
                    asyncio.run(run_daemon(args, diagnostics=diagnostics))
    except DaemonAlreadyRunning as exc:
        if sys.platform == "win32" and args.show_control_panel:
            from .windows_tray import open_existing_panel
            if open_existing_panel():
                return 0
        logging.error("%s", exc)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
