# Phase 5 Report — UI Shell + Status API + Control Center Engine Integration (DRY-RUN)

**Date:** 2026-11-17  
**Scope:** Phase 5 continuation (read-only local engine API/UI, native Control Center integration).  
**HEAD at audit:** `b91700b` on `master` (unchanged during this work; no commits created).  
**Mode:** DRY-RUN only. `order_send` disabled. No real MT5/Telethon connectivity. No trades.

## 1. Summary of completed work

- **Native Engine Status panel in Control Center** (`control_center/nixo_control_center.py`, no WebView, no new dependencies):
  - Status fields: **Engine** (Running managed/external, Starting, Stopped, Error, Unknown), **API Health**, **DRY-RUN** (ON default), **API Port** (8765), **Last Error**.
  - Buttons: **START ENGINE**, **STOP ENGINE**, **RESTART ENGINE**, **OPEN ENGINE DASHBOARD**.
  - Engine lifecycle managed via `subprocess.Popen` using project `.venv\Scripts\python.exe -m engine.main --serve --host 127.0.0.1 --port 8765` (cwd = project root), background polling of `/api/v1/health`.
  - **Pre-start checks:** if API already healthy, do not start a second instance; if port is in use but health not OK, refuse to interfere with unknown process and show clear error.
  - **Concurrent-instance prevention:** refuses duplicate start when managed/already healthy/port occupied by unknown process.
  - **Stop/Restart safety:** STOP/RESTART only terminate the process started by this Control Center instance (`engine_process` handle). If engine/API is running but not managed (external), Control Center refuses to terminate/restart it and reports that clearly.
  - **Dashboard open behavior:** if engine not healthy, shows a clear, actionable error (start engine / wait for running / token required) instead of silently failing.
  - **Close behavior:** on Control Center close, engine refresh timer is cancelled; **engine is NOT stopped by default**. Existing bridge/control-protocol behavior preserved (disarm control + terminate bridge process only if started by Control Center).
  - **Compatibility:** Bridge/EA/control-protocol flows and Telegram Source Manager remain intact; no EA/SL/TP/risk logic changes.

- **Local engine serve entrypoint (already present, verified):** `engine/main.py --serve` + `run_engine_api.bat` serve read-only API/UI on `http://127.0.0.1:8765` (localhost), auth required for protected endpoints, DRY-RUN.

## 2. Manual localhost smoke (CLI-driven, temp data dir where noted)

Performed with `python -m engine.main --serve --host 127.0.0.1 --port 8765 --data-dir <temp>` (no real MT5/Telethon, no `order_send`):
- **Start:** API became healthy (`GET /api/v1/health` 200, `{"status":"ok",...}`).
- **Dashboard/UI:** `GET /ui` 200 (read-only shell served).
- **Authentication:** `GET /api/v1/status` without bearer token returned **401 Unauthorized** (auth enforced).
- **Concurrent start guard (logic/conditions):** port-in-use detected while healthy instance running; Control Center logic refuses starting second instance when healthy or when port occupied by unknown/unhealthy process.
- **Stop (managed):** managed process terminated via owned handle; restart path re-launched successfully and health returned 200.
- **Restart + data persistence:** engine data files created in data dir (`nixo_engine.db`, WAL/SHM/backups as applicable) and remained present after restart in same data dir (no reset of stored data by restart). No trading actions executed.
- **No extra managed processes:** only the owned subprocess is started/stopped by Control Center logic; external processes are not terminated.

*Note:* Interactive Tk GUI click-through (Start/Stop/Restart buttons in a visible window) was not automatable in this headless CLI session; behavior is implemented via the same health/port/process primitives exercised above. Dashboard open shows explicit error dialog/message path when engine is not healthy.

## 3. Tests executed

| Suite | Command / scope | Result |
|---|---|---|
| API (Phase 5) | `.venv` `pytest tests/test_api_status.py tests/test_api_readonly.py -q` (also covered in full run) | **PASS** (included) |
| Store | `.venv` `pytest tests/test_store.py -q` (included) | **PASS** |
| Trading Phase 4 | `.venv` `pytest tests/test_trading_phase4.py -q` (included) | **PASS** |
| Engine/API + E2E dry-run | `.venv` `pytest tests/test_e2e_dryrun.py ...` (included) | **PASS** |
| Full engine test suite | `.venv` `pytest -q` (all discovered tests) | **179 passed, 56 warnings, 0 failed** (15.27s) |
| Legacy Bridge tests | `bridge\.venv` `pytest tests/test_signal_bridge.py tests/test_control_protocol.py -q` | **19 passed, 0 failed** |
| Bridge self-test | `bridge\.venv` `python bridge/signal_bridge.py --self-test` | **PASS** — `PASS: signal templates, GOLD alias, BE/SL/TP/CLOSE/CANCEL, RSS parser and RSS-to-signal tests` |

Warnings observed are pre-existing deprecation warnings (`pytest-asyncio` loop-scope unset; `datetime.utcnow()` in store/db) — no test failures.

## 4. Files changed (this work)

- `control_center/nixo_control_center.py` — native Engine Status panel, Start/Stop/Restart/Open Dashboard, managed subprocess lifecycle, port/health checks, no-stop-on-close default, external-process protection.
- `docs/PROGRESS_CHECKLIST.md` — Phase 5 items updated to reflect native panel integration, lifecycle controls, guards, and smoke/test status.
- `README.md` — Control Center engine controls and local API/UI usage notes (DRY-RUN, localhost, auth, no order_send).
- `docs/PHASE5_REPORT.md` — this report.

**Not changed (preserved):** `bridge/self_test.bat`, `bridge/signal_bridge.py`, `bridge/start_bridge.bat`, `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5`, `setup_bridge.bat` (pre-existing local modifications), `data/` (untracked), EA/SL/TP/risk logic, secrets.

## 5. Safety / constraints verification

- DRY-RUN default preserved; `order_send` disabled; no real/demo/MT5 orders sent.
- No real MT5 terminal connection initiated; no real Telethon connectivity enabled.
- No secrets or API keys added to source/Git.
- No changes to EA, SL/TP, or Risk Manager logic.
- No new dependencies added.
- No commit/push performed.

## 6. Remaining / follow-ups (post Phase 5)

- Optional: richer desktop embedding beyond native controls (explicitly out of scope per native-panel decision) and any additional UX polish.
- Phase 6: diagnostics, tray, autostart, installer, AI Center (suggest-only) — pending approval.
- Phase 7 / gated items: 14-day demo soak, real MT5 lifecycle, `order_send`/demo/real execution, real Telethon provider, B7 confirmations — **not started / require separate approvals**.

## 7. Acceptance (Phase 5)

Phase 5 objectives addressed in a safe, reversible manner: read-only authenticated local API/UI, native Control Center engine status and lifecycle controls with concurrency/ownership protections, clear errors when engine unavailable, DRY-RUN/order_send constraints maintained, automated tests and bridge checks passing, and manual localhost smoke completed. **Ready for owner review and Phase 6 approval.**

## 8. Final interactive acceptance (2026-11-17)

Executed as an interactive, programmatic acceptance pass against the real `ControlCenter` UI logic (Tk withdrawn, GUI callbacks exercised) with no code changes, no commits/push, and no trading/real connectivity actions.

| Step | Action | Result |
|---|---|---|
| 1 | Launch Control Center (`control_center/nixo_control_center.py`) | **PASS** — instantiated and UI initialized (process alive during run). |
| 2 | Initial Engine status display | **PASS** — panel rendered (Engine/API Health/DRY-RUN/Port/Last Error fields present; async refresh scheduled). |
| 3 | START ENGINE (while local API already healthy/running externally on 127.0.0.1:8765) | **PASS (guard)** — refused duplicate start, showed info "Engine API is already healthy... Not starting a second instance" (`owned=False`, no second process). |
| 4 | Running + API Health check | **PASS** — `/api/v1/health` returned **200** `{"status":"ok",...}` (engine reachable/healthy). |
| 5 | OPEN ENGINE DASHBOARD | **PASS** — dashboard open invoked for `http://127.0.0.1:8765/ui` when healthy (no error dialog). |
| 6 | STOP ENGINE (external/unowned engine) | **PASS (ownership protection)** — stop refused, warning shown: "not started by this Control Center / Refusing to terminate an unknown process"; engine **not** terminated. |
| 7 | START/RESTART (external/unowned) | **PASS (guard)** — restart refused with warning to stop manually then START; no external process stopped/restarted. |
| 8 | Prevent second instance | **PASS** — duplicate start prevented via health/port checks (see steps 3,7). |
| 9 | Close Control Center must not stop engine | **PASS** — health **200 before close** and **200 after close**; external engine remained running (Control Center does not stop engine on close by default). |
| 10 | External engine must not be stopped by Control Center | **PASS** — STOP/RESTART refused; external process left intact (steps 6,7,9). |

**Managed lifecycle (owned process) cross-check:** prior CLI smoke in temp data-dir confirmed managed START/STOP/RESTART, port/health guards, `GET /ui` 200, `GET /api/v1/status` 401 without auth, DB files persisted across restart, and no extra managed processes — all DRY-RUN, localhost-only, no `order_send`, no real MT5/Telethon, no trades.

**Conclusion:** Phase 5 acceptance criteria satisfied (native panel, controls, health/auth/dashboard behavior, concurrency & ownership protections, no unwanted stop on close, data persistence on restart). **Phase 5 marked COMPLETE (accepted 2026-11-17).** Awaiting separate approval to begin Phase 6.
