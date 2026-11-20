#!/usr/bin/env python3
"""First Windows Control Center slice: Demo-gated external signal ON/OFF."""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

ROOT = Path(__file__).resolve().parents[1]
BRIDGE_DIR = ROOT / "bridge"
CONFIG_FILE = ROOT / "config" / "sources.json"

ENGINE_HOST = "127.0.0.1"
ENGINE_PORT = 8765
ENGINE_BASE = f"http://{ENGINE_HOST}:{ENGINE_PORT}"
ENGINE_POLL_MS = 4000
ENGINE_DASHBOARD_PATH = "/ui"


def resolve_common_files() -> Path:
    configured = os.environ.get("MT5_COMMON_FILES", "").strip()
    if not configured:
        env_file = BRIDGE_DIR / ".env.local"
        try:
            for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if line.startswith("MT5_COMMON_FILES="):
                    configured = line.split("=", 1)[1].strip().strip("\"'")
                    break
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise RuntimeError(f"Could not read the MT5 Common Files setting: {exc}") from exc
    if not configured:
        try:
            config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Could not read the bridge configuration: {exc}") from exc
        if not isinstance(config, dict):
            raise RuntimeError("The bridge configuration must contain a JSON object.")
        configured = str(config.get("mt5_common_files", "")).strip()
    if configured:
        return Path(configured).expanduser().resolve()
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "MetaQuotes" / "Terminal" / "Common" / "Files"
    return Path.home() / "AppData" / "Roaming" / "MetaQuotes" / "Terminal" / "Common" / "Files"


COMMON_FILES = resolve_common_files()
NIXO_FILES = COMMON_FILES / "NixoBridge"

sys.path.insert(0, str(ROOT))
from shared.control_protocol import read_control, write_control, is_master_armed, nixo_bridge_dir


def read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def heartbeat_is_fresh(data: dict | None, key: str, max_age: int = 15) -> bool:
    if data is None:
        return False
    try:
        age = time.time() - int(data[key])
    except (KeyError, TypeError, ValueError):
        return False
    return 0 <= age <= max_age


def _engine_python() -> str:
    venv_py = ROOT / ".venv" / "Scripts" / "python.exe"
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def _engine_health(timeout: float = 1.5) -> tuple[bool, dict | str | None]:
    url = f"{ENGINE_BASE}/api/v1/health"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(body)
            except Exception:
                data = body
            return resp.status == 200, data
    except Exception as exc:
        return False, str(exc)


def _port_listening(host: str = ENGINE_HOST, port: int = ENGINE_PORT, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


ENGINE_PROFILE_PATH = ROOT / "data" / "engine.local.json"


def _read_engine_profile(path: Path | None = None) -> dict:
    target = Path(path) if path else ENGINE_PROFILE_PATH
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}
    return {}


def _profile_mode(profile: dict) -> str:
    mode = str(profile.get("engine.mode") or "dry_run").lower()
    return mode if mode in ("dry_run", "demo", "real") else "dry_run"


def _profile_startup_text(profile: dict) -> str:
    mode = _profile_mode(profile)
    whitelist = profile.get("mt5.symbol_whitelist") or []
    chats = profile.get("telegram.chat_allowlist") or []
    lines = [
        f"Execution mode: {mode.upper()}",
        f"MT5 adapter: {'ENABLED' if profile.get('mt5.enabled') else 'disabled'}",
        f"MT5 symbols: {', '.join(str(s) for s in whitelist) if whitelist else 'none (execution denied)'}",
        f"Telegram reader: {'ENABLED' if profile.get('telegram.enabled') else 'disabled'}"
        + (f" ({len(chats)} chat(s) allowlisted)" if chats else " (no chats configured)"),
        f"Signal processing: {'ENABLED' if profile.get('engine.signal_processing_enabled') else 'disabled'}",
        f"DEMO order_send: {'ENABLED' if profile.get('engine.allow_demo_orders') else 'disabled (check-only)'}",
        "REAL execution: OFF (never enabled silently)",
        f"Profile: {ENGINE_PROFILE_PATH}",
    ]
    if mode in ("demo", "real") and not profile.get("engine.allow_demo_orders"):
        lines.append("Note: DEMO orders are disabled in this profile; signals are checked only.")
    return "\n".join(lines)


class ControlCenter:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("NIXO CONTROL CENTER")
        self.root.geometry("760x720")
        self.root.minsize(680, 640)
        self.root.configure(bg="#101820")
        self.bridge_process: subprocess.Popen | None = None
        self.engine_process: subprocess.Popen | None = None
        self._engine_after_id: str | None = None
        self._engine_refresh_inflight = False
        self._tray = None
        self._tray_enabled = False
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:
            if read_control(COMMON_FILES) is None:
                write_control(COMMON_FILES, {"master_armed": False, "sources": []})
        except (OSError, ValueError) as exc:
            messagebox.showerror("Control Protocol unavailable", str(exc), parent=self.root)
        self.refresh()
        self._schedule_engine_refresh()
        self._init_tray()

    def _build_ui(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("TFrame", background="#101820")
        style.configure("TLabel", background="#101820", foreground="#e7edf2", font=("Segoe UI", 11))
        style.configure("Title.TLabel", font=("Segoe UI", 27, "bold"), foreground="#f2f6fa")
        style.configure("Muted.TLabel", foreground="#9caeba", font=("Segoe UI", 10))
        style.configure("Small.TLabel", foreground="#9caeba", font=("Segoe UI", 9))
        style.configure("Card.TFrame", background="#1a2731")
        style.configure("CardTitle.TLabel", background="#1a2731", foreground="#9caeba", font=("Segoe UI", 9, "bold"))
        style.configure("CardValue.TLabel", background="#1a2731", foreground="#f2f6fa", font=("Segoe UI", 13, "bold"))
        style.configure("TButton", font=("Segoe UI", 10, "bold"), padding=(12, 8))

        page = ttk.Frame(self.root, padding=24)
        page.pack(fill="both", expand=True)
        ttk.Label(page, text="NIXO", style="Title.TLabel").pack(anchor="w")
        ttk.Label(page, text="CONTROL CENTER  ·  v1.0  ·  DEMO ONLY", style="Muted.TLabel").pack(anchor="w", pady=(0, 16))

        self.state_label = ttk.Label(page, text="SYSTEM OFF", style="CardValue.TLabel", anchor="center")
        self.state_label.pack(fill="x", ipady=14, pady=(0, 10))
        self.toggle_button = ttk.Button(page, text="TURN SYSTEM ON", command=self.toggle)
        self.toggle_button.pack(fill="x", pady=(0, 14))

        cards = ttk.Frame(page)
        cards.pack(fill="x")
        self.status_values: dict[str, ttk.Label] = {}
        for column, (key, title) in enumerate((
            ("mt5", "MT5 / ACCOUNT"),
            ("telegram", "TELEGRAM BRIDGE"),
            ("ea", "NIXO EA"),
        )):
            card = ttk.Frame(cards, style="Card.TFrame", padding=14)
            card.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 8, 0))
            ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w")
            value = ttk.Label(card, text="Checking…", style="CardValue.TLabel")
            value.pack(anchor="w", pady=(10, 0))
            self.status_values[key] = value
            cards.columnconfigure(column, weight=1)

        ttk.Label(page, text="EXTERNAL SIGNAL SYSTEM", style="Muted.TLabel").pack(anchor="w", pady=(18, 6))
        self.detail_label = ttk.Label(
            page,
            text="OFF stops new signal intake. Existing positions, pending orders, SL/TP, and EA trade management are left untouched.",
            wraplength=680,
            justify="left",
        )
        self.detail_label.pack(anchor="w")

        ttk.Label(page, text="ENGINE API / DASHBOARD (LOCAL, READ-ONLY)", style="Muted.TLabel").pack(anchor="w", pady=(18, 6))
        engine_card = ttk.Frame(page, style="Card.TFrame", padding=12)
        engine_card.pack(fill="x")
        grid = ttk.Frame(engine_card, style="Card.TFrame")
        grid.pack(fill="x")
        self.engine_labels: dict[str, ttk.Label] = {}
        rows = [
            ("state", "Engine"),
            ("health", "API Health"),
            ("dry_run", "Execution"),
            ("mode", "Mode"),
            ("mt5", "MT5"),
            ("telegram", "Telegram"),
            ("signals", "Signals"),
            ("orders", "DEMO orders"),
            ("real", "REAL"),
            ("port", "API Port"),
            ("error", "Last Error"),
        ]
        for r, (key, title) in enumerate(rows):
            ttk.Label(grid, text=title + ":", style="CardTitle.TLabel").grid(row=r, column=0, sticky="w", padx=(0, 10), pady=2)
            lbl = ttk.Label(grid, text="Unknown", style="CardValue.TLabel", wraplength=520, justify="left")
            lbl.grid(row=r, column=1, sticky="w", pady=2)
            self.engine_labels[key] = lbl
        grid.columnconfigure(1, weight=1)

        engine_buttons = ttk.Frame(engine_card, style="Card.TFrame")
        engine_buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(engine_buttons, text="START ENGINE", command=self.start_engine).pack(side="left")
        ttk.Button(engine_buttons, text="STOP ENGINE", command=self.stop_engine).pack(side="left", padx=6)
        ttk.Button(engine_buttons, text="RESTART ENGINE", command=self.restart_engine).pack(side="left")
        ttk.Button(engine_buttons, text="EXPORT DIAGNOSTICS", command=self.export_diagnostics).pack(side="left", padx=6)
        ttk.Button(engine_buttons, text="OPEN ENGINE DASHBOARD", command=self.open_engine_dashboard).pack(side="right")

        self.engine_hint = ttk.Label(
            page,
            text=f"Engine runs locally at {ENGINE_BASE}. Default is DRY-RUN; a DEMO profile in data/engine.local.json requires one startup confirmation. REAL stays off. Control Center does not stop the engine on close.",
            style="Small.TLabel",
            wraplength=680,
            justify="left",
        )
        self.engine_hint.pack(anchor="w", pady=(6, 0))

        # --- Autostart (user-level, reversible) ---
        autostart_row = ttk.Frame(engine_card, style="Card.TFrame")
        autostart_row.pack(fill="x", pady=(8, 0))
        ttk.Label(autostart_row, text="Autostart (user):", style="CardTitle.TLabel").pack(side="left", padx=(0, 8))
        self.autostart_label = ttk.Label(autostart_row, text="Unknown", style="CardValue.TLabel")
        self.autostart_label.pack(side="left")
        ttk.Button(autostart_row, text="TOGGLE AUTOSTART", command=self.toggle_autostart).pack(side="right")
        self._refresh_autostart_status()

        # --- AI Center (Suggest-only, read-only, local API only) ---
        ttk.Label(page, text="AI CENTER (SUGGEST-ONLY, LOCAL/READ-ONLY)", style="Muted.TLabel").pack(anchor="w", pady=(18, 6))
        ai_card = ttk.Frame(page, style="Card.TFrame", padding=12)
        ai_card.pack(fill="x")
        self._ai_busy = False
        self.ai_token_var = tk.StringVar(value="")

        ai_notice = (
            "AI Center is suggest-only and disabled by default. "
            "No real LLM or network calls. No MT5/Telethon. No trading/orders executed. DRY-RUN preserved."
        )
        ttk.Label(ai_card, text=ai_notice, style="Small.TLabel", wraplength=680, justify="left").pack(anchor="w", pady=(0, 8))

        auth_row = ttk.Frame(ai_card, style="Card.TFrame")
        auth_row.pack(fill="x", pady=(0, 6))
        ttk.Label(auth_row, text="API Token (in-memory only):", style="CardTitle.TLabel").pack(side="left")
        self.ai_token_entry = ttk.Entry(auth_row, textvariable=self.ai_token_var, show="*", width=36)
        self.ai_token_entry.pack(side="left", padx=8)
        ttk.Button(auth_row, text="REFRESH AI STATUS/HISTORY", command=self.refresh_ai_center).pack(side="right")

        status_row = ttk.Frame(ai_card, style="Card.TFrame")
        status_row.pack(fill="x", pady=(0, 6))
        ttk.Label(status_row, text="Status:", style="CardTitle.TLabel").pack(side="left", padx=(0, 8))
        self.ai_status_label = ttk.Label(status_row, text="Unknown (click REFRESH AI STATUS/HISTORY)", style="CardValue.TLabel")
        self.ai_status_label.pack(side="left")

        action_row = ttk.Frame(ai_card, style="Card.TFrame")
        action_row.pack(fill="x", pady=(0, 6))
        ttk.Label(action_row, text="Task:", style="CardTitle.TLabel").pack(side="left")
        self.ai_task_var = tk.StringVar(value="general review")
        ttk.Entry(action_row, textvariable=self.ai_task_var, width=28).pack(side="left", padx=8)
        self.ai_suggest_btn = ttk.Button(action_row, text="GENERATE LOCAL SUGGESTION", command=self.generate_ai_suggestion)
        self.ai_suggest_btn.pack(side="left")

        ttk.Label(ai_card, text="Suggestion (local, not executed):", style="CardTitle.TLabel").pack(anchor="w", pady=(4, 2))
        self.ai_suggestion_text = tk.Text(ai_card, height=4, wrap="word", bg="#0f1a22", fg="#e7edf2", insertbackground="#e7edf2", relief="flat")
        self.ai_suggestion_text.pack(fill="x")
        self.ai_suggestion_text.insert("1.0", "No suggestion yet.")
        self.ai_suggestion_text.configure(state="disabled")

        ttk.Label(ai_card, text="AI Calls History (ai_calls, read-only):", style="CardTitle.TLabel").pack(anchor="w", pady=(8, 2))
        self.ai_history_text = tk.Text(ai_card, height=5, wrap="word", bg="#0f1a22", fg="#c8d6e0", insertbackground="#e7edf2", relief="flat")
        self.ai_history_text.pack(fill="x")
        self.ai_history_text.insert("1.0", "No history loaded.")
        self.ai_history_text.configure(state="disabled")

        buttons = ttk.Frame(page)
        buttons.pack(fill="x", side="bottom", pady=(18, 0))
        ttk.Button(buttons, text="MANAGE TELEGRAM SOURCES", command=self.open_sources).pack(side="left")
        self.hide_tray_btn = ttk.Button(buttons, text="HIDE TO TRAY", command=self._hide_to_tray)
        self.hide_tray_btn.pack(side="left", padx=8)
        ttk.Button(buttons, text="OPEN COMMON FILES", command=self.open_common_files).pack(side="right")

    def _engine_owned_running(self) -> bool:
        return self.engine_process is not None and self.engine_process.poll() is None

    def _set_engine_status(
        self,
        state: str,
        health: str,
        dry_run: str,
        error: str,
        state_color: str = "#9caeba",
        components: dict | None = None,
    ) -> None:
        def apply() -> None:
            self.engine_labels["state"].configure(text=state, foreground=state_color)
            self.engine_labels["health"].configure(text=health)
            self.engine_labels["dry_run"].configure(text=dry_run)
            self.engine_labels["port"].configure(text=str(ENGINE_PORT))
            self.engine_labels["error"].configure(text=(error or "-")[:400])
            for key, value in (components or {}).items():
                label = self.engine_labels.get(key)
                if label is not None:
                    label.configure(text=str(value))
        try:
            self.root.after(0, apply)
        except Exception:
            pass

    def _schedule_engine_refresh(self) -> None:
        self._refresh_engine_status_async()
        try:
            self._engine_after_id = self.root.after(ENGINE_POLL_MS, self._schedule_engine_refresh)
        except Exception:
            self._engine_after_id = None

    def _refresh_engine_status_async(self) -> None:
        if self._engine_refresh_inflight:
            return
        self._engine_refresh_inflight = True

        def worker() -> None:
            try:
                ok, data = _engine_health(timeout=1.2)
                owned = self._engine_owned_running()
                port_open = _port_listening()
                if ok:
                    health_txt = "Healthy"
                    err = "-"
                    state = "Running (managed)" if owned else "Running (external)"
                    color = "#39d98a"
                    components = None
                    if isinstance(data, dict) and data.get("status") != "ok":
                        err = f"Unexpected health response: {str(data)[:200]}"
                    if isinstance(data, dict):
                        eff = str(data.get("effective_mode") or data.get("mode") or "unknown").lower()
                        execution = "DRY-RUN" if eff == "dry_run" else eff.upper()
                        if data.get("startup_blocked"):
                            execution = f"{execution} (blocked)"
                            err = str(data.get("startup_blocked"))[:300]
                        if eff == "demo":
                            orders = "ENABLED" if data.get("order_send_enabled") else "OFF (check-only)"
                        else:
                            orders = "OFF"
                        components = {
                            "dry_run": execution,
                            "mode": str(data.get("mode") or "unknown"),
                            "mt5": "ENABLED" if data.get("mt5_enabled") else "disabled",
                            "telegram": "configured" if data.get("telegram_configured") else "not configured",
                            "signals": "ON" if data.get("signal_processing") else "OFF",
                            "orders": orders,
                            "real": "OFF",
                        }
                    self._set_engine_status(state, health_txt, "ON (default)", err, color, components)
                elif owned:
                    rc = self.engine_process.poll() if self.engine_process else None
                    if rc is not None:
                        self._set_engine_status("Error", "Unavailable", "ON (default)", f"Managed engine exited (code {rc}).", "#ff6b6b")
                    else:
                        self._set_engine_status("Starting", "Not ready", "ON (default)", "Waiting for API health...", "#ffb020")
                elif port_open:
                    self._set_engine_status("Unknown", "Port in use", "ON (default)", f"Port {ENGINE_PORT} is in use but /health not responding. Refusing to interfere with unknown process.", "#ffb020")
                else:
                    msg = "Engine is not running. Click START ENGINE to run local read-only API."
                    if isinstance(data, str) and data and ("refused" in data.lower() or "timed out" in data.lower() or "unreachable" in data.lower()):
                        msg = f"Engine is not running ({data})."
                    self._set_engine_status("Stopped", "Unavailable", "ON (default)", msg, "#ff6b6b")
            finally:
                self._engine_refresh_inflight = False

        threading.Thread(target=worker, daemon=True).start()

    def start_engine(self) -> None:
        if self._engine_owned_running():
            messagebox.showinfo("Engine already running", "The engine is already running (managed by this Control Center).", parent=self.root)
            return
        ok, _ = _engine_health(timeout=1.0)
        if ok:
            messagebox.showinfo("Engine already running", f"Engine API is already healthy at {ENGINE_BASE}. Not starting a second instance.", parent=self.root)
            self._refresh_engine_status_async()
            return
        if _port_listening():
            messagebox.showerror(
                "Port in use",
                f"Port {ENGINE_PORT} on {ENGINE_HOST} is already in use but API health is not OK.\n"
                "To avoid interfering with an unknown process, start was cancelled.\n"
                "Stop the process using this port and try again.",
                parent=self.root,
            )
            self._refresh_engine_status_async()
            return
        py = _engine_python()
        if not Path(py).exists():
            messagebox.showerror("Python not found", f"Engine Python not found: {py}\nCreate .venv or fix Python path.", parent=self.root)
            return

        # Single explicit startup confirmation (mode + enabled components)
        profile = _read_engine_profile()
        mode = _profile_mode(profile)
        confirm_args: list[str] = []
        if mode == "real":
            if not profile.get("engine.allow_real_orders"):
                messagebox.showerror(
                    "REAL not authorized",
                    "The local profile requests REAL mode, but engine.allow_real_orders is not enabled.\n"
                    "REAL execution needs a separate, deliberate authorization. Start cancelled.",
                    parent=self.root,
                )
                return
            if not messagebox.askyesno(
                "Confirm REAL start",
                _profile_startup_text(profile)
                + "\n\nThis profile can place orders on a REAL account. Continue?",
                icon="warning",
                parent=self.root,
            ):
                return
            confirm_args = ["--confirm-start", "--confirm-real"]
        elif mode == "demo":
            if not messagebox.askyesno(
                "Confirm DEMO start",
                _profile_startup_text(profile) + "\n\nStart the engine with this profile?",
                icon="question",
                parent=self.root,
            ):
                return
            confirm_args = ["--confirm-start"]
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW") else 0
            self.engine_process = subprocess.Popen(
                [py, "-m", "engine.main", "--serve", "--host", ENGINE_HOST, "--port", str(ENGINE_PORT), *confirm_args],
                cwd=str(ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        except Exception as exc:
            self.engine_process = None
            messagebox.showerror("Could not start engine", f"Failed to start engine:\n{exc}", parent=self.root)
            self._set_engine_status("Error", "Unavailable", "-", str(exc), "#ff6b6b")
            return
        self._set_engine_status(
            "Starting",
            "Not ready",
            mode.upper(),
            "Engine process started, waiting for health...",
            "#ffb020",
            {"mode": mode},
        )

    def stop_engine(self, quiet: bool = False) -> bool:
        if not self._engine_owned_running():
            ok, _ = _engine_health(timeout=0.8)
            if ok or _port_listening():
                if not quiet:
                    messagebox.showwarning(
                        "Cannot stop engine",
                        "An engine/API appears to be running but was not started by this Control Center.\n"
                        "Refusing to terminate an unknown process.",
                        parent=self.root,
                    )
                self._refresh_engine_status_async()
                return False
            if not quiet:
                messagebox.showinfo("Engine not running", "No managed engine process is running.", parent=self.root)
            self._refresh_engine_status_async()
            return True
        proc = self.engine_process
        try:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)
        except Exception as exc:
            if not quiet:
                messagebox.showerror("Stop failed", f"Failed to stop managed engine:\n{exc}", parent=self.root)
            return False
        finally:
            self.engine_process = None
        self._set_engine_status("Stopped", "Unavailable", "ON (default)", "Engine stopped by user.", "#ff6b6b")
        return True

    def restart_engine(self) -> None:
        if not self._engine_owned_running():
            ok, _ = _engine_health(timeout=0.8)
            if ok or _port_listening():
                messagebox.showwarning(
                    "Cannot restart",
                    "Engine/API is running but not managed by this Control Center. "
                    "Refusing to stop/restart an unknown process. Stop it manually, then use START ENGINE.",
                    parent=self.root,
                )
                self._refresh_engine_status_async()
                return
        else:
            if not self.stop_engine(quiet=True):
                return
            time.sleep(0.4)
        self.start_engine()

    def open_engine_dashboard(self) -> None:
        ok, _ = _engine_health(timeout=1.0)
        if not ok:
            messagebox.showerror(
                "Engine not running",
                f"Engine dashboard is unavailable because the local API is not healthy at {ENGINE_BASE}.\n\n"
                "Click START ENGINE, wait for Engine status to become Running, then open the dashboard again.\n"
                "The dashboard is read-only, local-only, and requires your API bearer token.",
                parent=self.root,
            )
            self._refresh_engine_status_async()
            return
        webbrowser.open(f"{ENGINE_BASE}{ENGINE_DASHBOARD_PATH}", new=2)

    def export_diagnostics(self) -> None:
        """Export redacted, read-only diagnostics JSON (no secrets, no trading actions)."""
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        default_dir = ROOT / "diagnostics"
        default_dir.mkdir(parents=True, exist_ok=True)
        default_path = str(default_dir / f"nixo_diagnostics_{ts}.json")
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export Diagnostics (redacted, read-only)",
            defaultextension=".json",
            initialdir=str(default_dir),
            initialfile=f"nixo_diagnostics_{ts}.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            from engine.diagnostics import export_diagnostics_json
            # Prefer default engine DB path; collection is read-only and fully redacted.
            db_path = ROOT / "data" / "nixo_engine.db"
            export_diagnostics_json(path, engine=None, db_path=db_path if db_path.exists() else None, recent_limit=20)
            messagebox.showinfo(
                "Diagnostics exported",
                f"Redacted diagnostics exported (read-only, DRY-RUN safe).\n\nSaved to:\n{path}\n\nNo secrets included. No order_send or trading actions performed.",
                parent=self.root,
            )
        except Exception as exc:
            messagebox.showerror("Diagnostics export failed", f"Could not export diagnostics:\n{exc}", parent=self.root)

    def _init_tray(self) -> None:
        """Start optional system tray icon (native ctypes, no deps). UI-only controls; never stops engine."""
        try:
            from engine.tray import TrayIcon
            tray = TrayIcon("Nixo Control Center (DRY-RUN)")
            tray.set_callbacks(
                on_show=lambda: self._ui_call(self._show_window),
                on_hide=lambda: self._ui_call(self._hide_to_tray),
                on_open_dashboard=lambda: self._ui_call(self.open_engine_dashboard),
                on_export=lambda: self._ui_call(self.export_diagnostics),
                on_exit=lambda: self._ui_call(self.exit_ui),
            )
            if tray.start():
                self._tray = tray
                self._tray_enabled = True
        except Exception:
            self._tray = None
            self._tray_enabled = False

    def _ui_call(self, fn):
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def _show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def _hide_to_tray(self) -> None:
        if self._tray_enabled:
            try:
                self.root.withdraw()
            except Exception:
                pass

    def exit_ui(self) -> None:
        """Exit Control Center UI only. Does NOT stop engine. Preserves safe bridge/control behavior via close()."""
        self.close()

    # ------------------------------ AI Center (suggest-only, local API) ------------------------------
    def _engine_api_json(self, method: str, path: str, payload: dict | None = None, timeout: float = 3.0):
        token = (self.ai_token_var.get() or "").strip()
        if not token:
            raise RuntimeError("API token is required (bearer token, kept in memory only).")
        ok, _ = _engine_health(timeout=1.0)
        if not ok:
            raise RuntimeError(f"Engine API is not healthy at {ENGINE_BASE}. Start engine first.")
        url = f"{ENGINE_BASE}{path}"
        data = None
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            try:
                return json.loads(body) if body else {}
            except Exception:
                return {"raw": body}

    def _set_ai_text(self, widget, text: str) -> None:
        try:
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", text or "")
            widget.configure(state="disabled")
        except Exception:
            pass

    def refresh_ai_center(self) -> None:
        if self._ai_busy:
            return
        self._ai_busy = True
        self.ai_status_label.configure(text="Loading...", foreground="#ffb020")
        self._set_ai_text(self.ai_suggestion_text, "Refreshing AI status/history...")

        def worker():
            try:
                status = self._engine_api_json("GET", "/api/v1/ai/status")
                calls = self._engine_api_json("GET", "/api/v1/ai/calls?limit=20&offset=0")
                def apply():
                    try:
                        enabled = bool(status.get("enabled", False))
                        mode = str(status.get("mode", "suggest_only"))
                        so = bool(status.get("suggest_only", True))
                        net = bool(status.get("network_calls", False))
                        ords = bool(status.get("order_send", False))
                        trad = bool(status.get("trading_actions", False))
                        txt = f"Enabled: {'Yes' if enabled else 'No (default)'} | Mode: {mode} | Suggest-only: {so} | Network: {net} | order_send: {ords} | trading_actions: {trad}"
                        self.ai_status_label.configure(text=txt, foreground="#39d98a" if not (net or ords or trad) else "#ffb020")
                        items = calls.get("items", []) if isinstance(calls, dict) else []
                        lines = []
                        for it in items[:20]:
                            created = it.get("created_at", "")
                            try:
                                ts = datetime.utcfromtimestamp(int(created)).strftime("%Y-%m-%d %H:%M:%S UTC") if created else ""
                            except Exception:
                                ts = str(created)
                            task = str(it.get("task", ""))[:60]
                            outj = it.get("output_json")
                            summary = ""
                            if isinstance(outj, dict):
                                summary = str(outj.get("summary", ""))[:120]
                            elif isinstance(outj, str):
                                summary = outj[:120]
                            lines.append(f"[{ts}] task={task} | {summary}")
                        if not lines:
                            lines.append("No AI calls recorded yet.")
                        self._set_ai_text(self.ai_history_text, "\n".join(lines))
                        self._set_ai_text(self.ai_suggestion_text, "Status/history refreshed. No network calls. No trading actions.")
                    finally:
                        self._ai_busy = False
                self.root.after(0, apply)
            except Exception as exc:
                msg = str(exc)
                def apply_err():
                    try:
                        self.ai_status_label.configure(text=f"Unavailable: {msg}", foreground="#ff6b6b")
                        self._set_ai_text(self.ai_history_text, f"Could not load AI history.\n{msg}")
                        self._set_ai_text(self.ai_suggestion_text, "Suggestion unavailable. Ensure engine is running and token is valid.")
                    finally:
                        self._ai_busy = False
                self.root.after(0, apply_err)

        threading.Thread(target=worker, daemon=True).start()

    def generate_ai_suggestion(self) -> None:
        if self._ai_busy:
            return
        task = (self.ai_task_var.get() or "general review").strip() or "general review"
        self._ai_busy = True
        self.ai_status_label.configure(text="Generating local suggestion...", foreground="#ffb020")
        self._set_ai_text(self.ai_suggestion_text, "Generating local suggest-only output (no network, no trading)...")

        def worker():
            try:
                result = self._engine_api_json("POST", "/api/v1/ai/suggest", {"task": task, "context": {"source": "control_center_ui"}})
                calls = self._engine_api_json("GET", "/api/v1/ai/calls?limit=20&offset=0")
                def apply():
                    try:
                        summary = str(result.get("summary", ""))
                        hints = result.get("hints") or []
                        lines = [f"Task: {result.get('task', task)}", f"Mode: {result.get('mode', 'suggest_only')} (local, not executed)", "", summary]
                        if hints:
                            lines.append("")
                            lines.append("Hints:")
                            for h in hints:
                                lines.append(f"- {h}")
                        lines.append("")
                        lines.append("Safety: no real LLM/network calls, no MT5/Telethon, no trading/orders.")
                        self._set_ai_text(self.ai_suggestion_text, "\n".join(lines))
                        # update history view
                        items = calls.get("items", []) if isinstance(calls, dict) else []
                        hlines = []
                        for it in items[:20]:
                            created = it.get("created_at", "")
                            try:
                                ts = datetime.utcfromtimestamp(int(created)).strftime("%Y-%m-%d %H:%M:%S UTC") if created else ""
                            except Exception:
                                ts = str(created)
                            tsk = str(it.get("task", ""))[:60]
                            outj = it.get("output_json")
                            sm = ""
                            if isinstance(outj, dict):
                                sm = str(outj.get("summary", ""))[:120]
                            elif isinstance(outj, str):
                                sm = outj[:120]
                            hlines.append(f"[{ts}] task={tsk} | {sm}")
                        self._set_ai_text(self.ai_history_text, "\n".join(hlines) if hlines else "No AI calls recorded yet.")
                        self.ai_status_label.configure(text=f"Suggestion generated (suggest_only, local). order_send=False network=False", foreground="#39d98a")
                    finally:
                        self._ai_busy = False
                self.root.after(0, apply)
            except Exception as exc:
                msg = str(exc)
                def apply_err():
                    try:
                        self.ai_status_label.configure(text=f"Suggestion failed: {msg}", foreground="#ff6b6b")
                        self._set_ai_text(self.ai_suggestion_text, f"Could not generate suggestion.\n{msg}\n\nNo network calls or trading actions were performed.")
                    finally:
                        self._ai_busy = False
                self.root.after(0, apply_err)

        threading.Thread(target=worker, daemon=True).start()
    # ------------------------------ Autostart (user-level, reversible) ------------------------------
    def _refresh_autostart_status(self) -> None:
        try:
            import engine.autostart as autostart
            st = autostart.get_status()
            if not st.get("supported", True):
                text = "Not supported"
                color = "#9caeba"
            elif st.get("enabled"):
                text = "Enabled (user)"
                color = "#39d98a"
            else:
                text = "Disabled"
                color = "#ffb020"
            if st.get("error"):
                text = f"Error: {st.get('error')}"
                color = "#ff6b6b"
        except Exception as exc:
            text = f"Unavailable ({exc})"
            color = "#ff6b6b"
        try:
            self.autostart_label.configure(text=text, foreground=color)
        except Exception:
            pass

    def toggle_autostart(self) -> None:
        try:
            import engine.autostart as autostart
            st = autostart.get_status()
            if not st.get("supported", True):
                messagebox.showinfo("Autostart", "Autostart is not supported on this platform.", parent=self.root)
                self._refresh_autostart_status()
                return
            if st.get("enabled"):
                ok, msg = autostart.disable()
            else:
                ok, msg = autostart.enable(root=ROOT)
            if ok:
                messagebox.showinfo("Autostart", msg, parent=self.root)
            else:
                messagebox.showerror("Autostart", msg, parent=self.root)
        except Exception as exc:
            messagebox.showerror("Autostart", f"Autostart operation failed:\n{exc}", parent=self.root)
        self._refresh_autostart_status()

    def _load_control_enabled(self) -> bool:
        try:
            return is_master_armed(COMMON_FILES)
        except (OSError, ValueError):
            return False

    def _ea_status(self) -> dict | None:
        try:
            return read_json(NIXO_FILES / "ea_status.json")
        except (OSError, ValueError):
            return None

    def _bridge_status(self) -> dict | None:
        try:
            return read_json(NIXO_FILES / "bridge_status.json")
        except (OSError, ValueError):
            return None

    def refresh(self) -> None:
        ea = self._ea_status()
        bridge = self._bridge_status()
        ea_fresh = heartbeat_is_fresh(ea, "heartbeat")
        bridge_fresh = heartbeat_is_fresh(bridge, "last_heartbeat", 12)
        enabled = self._load_control_enabled()

        if (
            enabled
            and ea_fresh
            and ea
            and ea.get("demo_account") is True
            and ea.get("system_enabled") is True
            and ea.get("signal_lab_enabled") is True
        ):
            self.state_label.configure(text="SYSTEM ON", foreground="#39d98a")
        elif enabled:
            self.state_label.configure(text="SYSTEM BLOCKED", foreground="#ff6b6b")
        else:
            self.state_label.configure(text="SYSTEM OFF", foreground="#ff6b6b")
        if enabled:
            self.toggle_button.configure(text="TURN SYSTEM OFF")
        else:
            self.toggle_button.configure(text="TURN SYSTEM ON")

        account = "DEMO" if ea and ea.get("demo_account") is True else (
            "REAL — BLOCKED" if ea and ea.get("demo_account") is False else "UNKNOWN"
        )
        self.status_values["mt5"].configure(
            text=account if ea_fresh else "MT5 OFFLINE",
            foreground="#39d98a" if ea_fresh and account == "DEMO" else "#ff6b6b",
        )
        self.status_values["telegram"].configure(
            text="Running" if bridge_fresh and bridge and bridge.get("running") else "Stopped",
            foreground="#39d98a" if bridge_fresh and bridge and bridge.get("running") else "#9caeba",
        )
        mode = str(ea.get("trading_mode", "Unknown")) if ea else "Unknown"
        version = str(ea.get("ea_version", "")) if ea else ""
        execution = "LIVE" if ea and ea.get("signal_live_enabled") is True else "PAPER"
        self.status_values["ea"].configure(
            text=f"{version} · {mode} · {execution}" if ea_fresh else "Not connected",
            foreground="#39d98a" if ea_fresh else "#ff6b6b",
        )
        try:
            self.root.after(2000, self.refresh)
        except Exception:
            pass
        # Update tray tooltip with engine state (best-effort)
        try:
            if self._tray is not None and hasattr(self, "engine_labels"):
                st = self.engine_labels.get("state").cget("text") if self.engine_labels.get("state") else ""
                self._tray.update_tooltip(f"Nixo Control Center — Engine: {st} (DRY-RUN)")
        except Exception:
            pass

    def _start_bridge(self) -> None:
        bridge = self._bridge_status()
        if (
            bridge is not None
            and bridge.get("running") is True
            and heartbeat_is_fresh(bridge, "last_heartbeat", 12)
        ):
            return
        if self.bridge_process is not None and self.bridge_process.poll() is None:
            return
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        session = BRIDGE_DIR / "nixo_telegram.session"
        if not session.exists():
            flags = 0
        self.bridge_process = subprocess.Popen(
            [sys.executable, str(BRIDGE_DIR / "signal_bridge.py")],
            cwd=BRIDGE_DIR,
            creationflags=flags,
        )

    def toggle(self) -> None:
        if self._load_control_enabled():
            try:
                write_control(COMMON_FILES, {"master_armed": False, "sources": []})
            except OSError as exc:
                messagebox.showerror("Could not stop Nixo", str(exc), parent=self.root)
                return
            self.refresh()
            return

        ea = self._ea_status()
        if not heartbeat_is_fresh(ea, "heartbeat") or not ea or ea.get("running") is not True:
            messagebox.showerror(
                "MT5 / Nixo EA unavailable",
                "Open MT5 and attach the Control Protocol-enabled Nixo EA. A fresh EA heartbeat is required.",
                parent=self.root,
            )
            return
        if ea.get("demo_account") is not True:
            messagebox.showerror(
                "Demo account required",
                "Nixo Control Center will not enable signal intake unless the EA confirms a Demo account.",
                parent=self.root,
            )
            return
        if ea.get("signal_lab_enabled") is not True:
            messagebox.showerror(
                "Signal Lab is disabled",
                "Enable InpSignalLabEnabled in the EA and reload it before turning the system on.",
                parent=self.root,
            )
            return
        try:
            self._start_bridge()
            write_control(COMMON_FILES, {"master_armed": True, "sources": []})
        except (OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("Could not start Nixo", str(exc), parent=self.root)
            return
        self.refresh()

    def open_common_files(self) -> None:
        NIXO_FILES.mkdir(parents=True, exist_ok=True)
        os.startfile(str(NIXO_FILES))

    def open_sources(self) -> None:
        SourceManager(self.root)

    def close(self) -> None:
        if self._engine_after_id is not None:
            try:
                self.root.after_cancel(self._engine_after_id)
            except Exception:
                pass
            self._engine_after_id = None
        # Stop tray icon (UI-only). Never stop engine by default.
        try:
            if self._tray is not None:
                self._tray.stop()
        except Exception:
            pass
        self._tray = None
        if self._load_control_enabled():
            try:
                write_control(COMMON_FILES, {"master_armed": False, "sources": []})
            except OSError as exc:
                messagebox.showerror("Could not stop Nixo", str(exc), parent=self.root)
                return
        if self.bridge_process is not None and self.bridge_process.poll() is None:
            self.bridge_process.terminate()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


class SourceManager(tk.Toplevel):
    def __init__(self, parent: tk.Tk) -> None:
        super().__init__(parent)
        self.title("Telegram Source Manager")
        self.geometry("760x420")
        self.configure(bg="#101820")
        self.sources: list[dict] = []
        self.tree = ttk.Treeview(
            self,
            columns=("name", "channel", "symbols", "enabled"),
            show="headings",
            selectmode="browse",
        )
        for column, title, width in (
            ("name", "SOURCE", 180),
            ("channel", "TELEGRAM CHANNEL", 180),
            ("symbols", "ALLOWED SYMBOLS", 210),
            ("enabled", "STATE", 90),
        ):
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, anchor="w")
        self.tree.pack(fill="both", expand=True, padx=16, pady=(16, 8))

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=16, pady=(0, 12))
        ttk.Button(actions, text="ADD CHANNEL", command=self.add_channel).pack(side="left")
        ttk.Button(actions, text="EDIT", command=self.edit_channel).pack(side="left", padx=6)
        ttk.Button(actions, text="ON / OFF", command=self.toggle_channel).pack(side="left")
        ttk.Button(actions, text="REMOVE", command=self.remove_channel).pack(side="left", padx=6)
        ttk.Button(actions, text="RELOAD", command=self.reload).pack(side="right")
        self.reload()

    def reload(self) -> None:
        try:
            data = read_json(CONFIG_FILE)
            if data is None or not isinstance(data.get("sources"), list):
                raise ValueError("config/sources.json must contain a sources list")
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not load sources", str(exc), parent=self)
            return
        self.sources = data["sources"]
        self.tree.delete(*self.tree.get_children())
        for source in self.sources:
            if str(source.get("source_type", "telegram")).lower() != "telegram":
                continue
            self.tree.insert(
                "",
                "end",
                iid=str(source.get("id", "")),
                values=(
                    source.get("name", ""),
                    source.get("channel", source.get("channel_id", "")),
                    ", ".join(source.get("allowed_symbols", [])),
                    "ON" if source.get("enabled") else "OFF",
                ),
            )

    def _selected(self) -> dict | None:
        selected = self.tree.selection()
        if not selected:
            messagebox.showinfo("Select a channel", "Choose a Telegram source first.", parent=self)
            return None
        source_id = selected[0]
        return next((source for source in self.sources if str(source.get("id")) == source_id), None)

    def add_channel(self) -> None:
        self._channel_form()

    def edit_channel(self) -> None:
        source = self._selected()
        if source is not None:
            self._channel_form(source)

    def _channel_form(self, source: dict | None = None) -> None:
        dialog = tk.Toplevel(self)
        dialog.title("Edit Telegram Source" if source else "Add Telegram Source")
        dialog.transient(self)
        dialog.grab_set()
        dialog.configure(bg="#101820")
        fields = (
            ("Display name", str(source.get("name", "")) if source else ""),
            ("Channel username OR numeric ID (join private channel first)", str(source.get("channel", source.get("channel_id", ""))) if source else ""),
            ("Allowed symbols (comma-separated)", ", ".join(source.get("allowed_symbols", [])) if source else "XAUUSD"),
        )
        entries: list[tk.Entry] = []
        for row, (label, initial) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=row, column=0, sticky="w", padx=12, pady=8)
            entry = tk.Entry(dialog, width=38)
            entry.insert(0, initial)
            entry.grid(row=row, column=1, padx=12, pady=8)
            entries.append(entry)

        def save() -> None:
            name, channel, symbols_text = (entry.get().strip() for entry in entries)
            channel = channel.strip().lstrip("@")
            channel_id = None
            if channel.startswith("-100") and channel[4:].isdigit():
                channel_id = int(channel[4:])
            elif channel.isdigit():
                channel_id = int(channel)
            elif not re.fullmatch(r"[A-Za-z0-9_]{3,}", channel):
                messagebox.showerror(
                    "Invalid channel",
                    "Enter a public channel username (with or without @), or a numeric channel ID. "
                    "For private channels, join the channel with the same Telegram account first; "
                    "invite links are not accepted here.",
                    parent=dialog,
                )
                return
            if channel_id is not None and channel_id <= 0:
                messagebox.showerror("Invalid channel ID", "Channel ID must be a positive number.", parent=dialog)
                return
            if not name:
                messagebox.showerror("Missing name", "Enter a display name.", parent=dialog)
                return
            symbols = list(dict.fromkeys(
                symbol.strip().upper()
                for symbol in symbols_text.split(",")
                if symbol.strip()
            ))
            if not symbols or any(not re.fullmatch(r"[A-Z0-9._-]{1,32}", symbol) for symbol in symbols):
                messagebox.showerror("Invalid symbols", "Enter one or more valid symbols, separated by commas.", parent=dialog)
                return
            source_key = f"private_{channel_id}" if channel_id is not None else channel
            source_id = re.sub(r"[^A-Za-z0-9_-]+", "_", source_key)[:32]
            try:
                config = read_json(CONFIG_FILE)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Could not load sources", str(exc), parent=dialog)
                return
            if config is None or not isinstance(config.get("sources"), list):
                messagebox.showerror("Could not load sources", "config/sources.json must contain a sources list.", parent=dialog)
                return
            if source is None and any(item.get("id") == source_id for item in config["sources"]):
                messagebox.showerror("Duplicate source", "A source with this ID already exists.", parent=dialog)
                return
            updated = dict(source) if source is not None else {}
            updated.update({
                "id": source_id if source is None else source["id"],
                "name": name,
                "source_type": "telegram",
                "enabled": False if source is None else bool(source.get("enabled")),
                "parser": "standard" if source is None else source.get("parser", "standard"),
                "allowed_symbols": symbols,
                "assume_single_symbol": (
                    len(symbols) == 1 and bool(source.get("assume_single_symbol"))
                    if source is not None
                    else False
                ),
            })
            if channel_id is not None:
                updated["channel_id"] = channel_id
                updated.pop("channel", None)
            else:
                updated["channel"] = channel
                updated.pop("channel_id", None)
            if source is None:
                config["sources"].append(updated)
            else:
                selected_id = str(source["id"])
                replaced = False
                new_sources = []
                for item in config["sources"]:
                    if str(item.get("id")) == selected_id:
                        new_sources.append(updated)
                        replaced = True
                    else:
                        new_sources.append(item)
                if not replaced:
                    messagebox.showerror("Source missing", "This source no longer exists in sources.json. Reload the list.", parent=dialog)
                    return
                config["sources"] = new_sources
            try:
                self._save_data(config)
            except (OSError, ValueError) as exc:
                messagebox.showerror("Could not save source", str(exc), parent=dialog)
                return
            dialog.destroy()
            self.reload()
            messagebox.showinfo(
                "Source saved",
                "Turn the system OFF and ON to apply source changes to the Bridge.",
                parent=self,
            )

        ttk.Button(dialog, text="SAVE", command=save).grid(row=len(fields), column=1, sticky="e", padx=12, pady=12)

    def _save_data(self, data: dict) -> None:
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".sources.", suffix=".tmp", dir=CONFIG_FILE.parent
        )
        temporary_path = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as config_file:
                json.dump(data, config_file, ensure_ascii=False, indent=2)
                config_file.write("\n")
                config_file.flush()
                os.fsync(config_file.fileno())
            os.replace(temporary_path, CONFIG_FILE)
        except BaseException:
            temporary_path.unlink(missing_ok=True)
            raise

    def toggle_channel(self) -> None:
        source = self._selected()
        if source is None:
            return
        try:
            data = read_json(CONFIG_FILE)
            if data is None:
                raise ValueError("config/sources.json is missing")
            data["sources"] = [
                {**item, "enabled": not bool(item.get("enabled"))}
                if item is source else item
                for item in self.sources
            ]
            self._save_data(data)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not update source", str(exc), parent=self)
            return
        self.reload()

    def remove_channel(self) -> None:
        source = self._selected()
        if source is None or not messagebox.askyesno(
            "Remove source", f"Remove '{source.get('name', source.get('id'))}'?", parent=self
        ):
            return
        try:
            data = read_json(CONFIG_FILE)
            if data is None:
                raise ValueError("config/sources.json is missing")
            data["sources"] = [item for item in self.sources if item is not source]
            self._save_data(data)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Could not remove source", str(exc), parent=self)
            return
        self.reload()


if __name__ == "__main__":
    ControlCenter().run()
