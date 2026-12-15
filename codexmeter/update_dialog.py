"""Release status and shared notification landing dialog, on the Tk thread."""
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

from .updates import UpdateStore, CURRENT_RELEASE, APP_VERSION


def show_updates(root, store=None):
    store = store if store is not None else UpdateStore()
    dialog = tk.Toplevel(root)
    dialog.title("CodexMeter — Updates")
    dialog.resizable(False, False)
    frame = ttk.Frame(dialog, padding=20)
    frame.pack()
    ttk.Label(frame, text=f"Windows app {APP_VERSION}\nRelease baseline: {CURRENT_RELEASE}").pack(anchor="w")
    status = tk.StringVar(value=store.display_message())
    ttk.Label(frame, textvariable=status, wraplength=500).pack(anchor="w", pady=14)
    mode = tk.StringVar(value=store.mode())
    def save_preference():
        try:
            store.set_mode(mode.get())
            refresh()
        except OSError:
            mode.set(store.mode())
            messagebox.showerror("Update checks", "Could not save this preference.", parent=dialog)
    for value, label in [
            ("automatic", "Automatic — verify, install and restart the Windows companion"),
            ("notify", "Notify only — check daily and let me install releases"),
            ("disabled", "Disabled — check only when I click Check now")]:
        ttk.Radiobutton(frame, text=label, variable=mode, value=value,
                        command=save_preference, name="updates_" + value).pack(anchor="w", pady=2)
    ttk.Label(frame, text="Automatic installation requires the standalone Windows app. It briefly pauses display updates. Firmware is always manual. Pricing checks are separate.",
              wraplength=480).pack(anchor="w", pady=(8, 0))
    actions = ttk.Frame(frame)
    actions.pack(pady=(16, 0))
    results = queue.Queue()
    def check():
        button.configure(state="disabled")
        status.set("Checking GitHub releases…")
        def worker():
            try:
                results.put(store.check(force=True)["message"])
            except Exception:
                results.put("Release check could not be saved. Try again later.")
        threading.Thread(target=worker, daemon=True).start()
        def poll():
            if not dialog.winfo_exists():
                return
            try:
                status.set(results.get_nowait())
                button.configure(state="normal")
            except queue.Empty:
                dialog.after(100, poll)
        dialog.after(100, poll)
    button = ttk.Button(actions, text="Check now", command=check)
    button.pack(side="left", padx=4)
    def refresh():
        status.set(store.display_message())
        last = store.install_status()
        can_retry = (store.mode() == "automatic" and last.get("status") == "failed"
                     and last.get("tag") == store.status().get("tag"))
        retry_button.configure(state="normal" if can_retry else "disabled")

    def retry():
        try:
            store.record_install(None, "retry", "")
            check()
        except OSError:
            status.set("Could not save the retry request.")

    retry_button = ttk.Button(actions, text="Retry install", command=retry)
    retry_button.pack(side="left", padx=4)
    def tick():
        if dialog.winfo_exists():
            if not button.instate(["disabled"]) and store.mode() == "automatic":
                refresh()
            dialog.after(2000, tick)
    tick()
    ttk.Button(actions, text="Open GitHub release", command=lambda: webbrowser.open(store.release_url())).pack(side="left", padx=4)
    ttk.Button(actions, text="Close", command=dialog.destroy).pack(side="left", padx=4)
    dialog.lift()
    dialog.focus_force()
    return dialog


def show_notifications(root, pricing, updates, *, compatibility=None, snapshot=None):
    # Windows balloon callbacks carry no per-notification ID. Show both statuses
    # so an older pricing balloon can never silently route to an update instead.
    from .pricing import PricingStore
    dialog = tk.Toplevel(root)
    dialog.title("CodexMeter — Notifications")
    frame = ttk.Frame(dialog, padding=20)
    frame.pack()
    if compatibility is not None:
        from .compatibility_dialog import summary
        ttk.Label(frame, text="Codex data", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(frame, text=summary(snapshot or {}), wraplength=520).pack(anchor="w", pady=8)
        ttk.Button(frame, text="Codex data details…", command=compatibility).pack(anchor="w")
        ttk.Separator(frame).pack(fill="x", pady=12)
    ttk.Label(frame, text="Pricing source", font=("Segoe UI", 11, "bold")).pack(anchor="w")
    ttk.Label(frame, text=PricingStore().review_summary(), wraplength=520).pack(anchor="w", pady=8)
    ttk.Button(frame, text="Pricing details…", command=pricing).pack(anchor="w")
    ttk.Separator(frame).pack(fill="x", pady=12)
    ttk.Label(frame, text="App releases", font=("Segoe UI", 11, "bold")).pack(anchor="w")
    ttk.Label(frame, text=UpdateStore().display_message(), wraplength=520).pack(anchor="w", pady=8)
    ttk.Button(frame, text="Update details…", command=updates).pack(anchor="w")
    ttk.Button(frame, text="Close", command=dialog.destroy).pack(anchor="e", pady=(12, 0))
    dialog.lift()
    dialog.focus_force()
    return dialog
