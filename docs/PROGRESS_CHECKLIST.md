# Nixo Command Center â€” Project Checklist

**Folder:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`
**Checkpoint:** `209ab27` (Phase 4.1, tag `phase4-dryrun`)

## Phase 0 â€” Audit (APPROVED)

- [x] Read entire repository
- [x] Run existing tests: 19 passed
- [x] Bridge self-test: PASS
- [x] Documented real roulette rules from EA
- [x] `docs/AUDIT.md`, `docs/MIGRATION_PLAN.md`, `docs/PROGRESS_CHECKLIST.md`
- [x] Gate: owner approval

## Phase 1 â€” Engine Core (COMPLETE â€” committed d33f5e9)

- [x] Package skeleton (`engine/`)
- [x] Async event bus (`engine/core/events.py`)
- [x] SQLite store + migrations + backup-before-migrate (`engine/store/db.py`)
- [x] Repositories + config layers + schema-driven settings (`engine/core/config.py`)
- [x] Secrets via Windows Credential Manager / keyring (`engine/security/__init__.py`)
- [x] FakeAdapter (`engine/adapters/execution/fake.py`)
- [x] Pipeline: classify, parse, validate, expiry, dedupe, risk, execute (`engine/pipeline/`)
- [x] Classifier / parser / sizing unit tests
- [x] Supervisor service lifecycle (`engine/supervisor/service.py`)
- [x] FastAPI API v1 with auth (`engine/api/app.py`)
- [x] Addendum A: plugin/manifest, LocalAuth, audit log, fake Hub
- [x] First-run import of `config/sources.json` + `bridge_state.json`
- [x] TEST_REPORT.md with Phase 1 results

## Phase 2 â€” MT5 Adapter + DRY-RUN (COMPLETE â€” committed d33f5e9)

- [x] MT5Adapter (`engine/adapters/execution/mt5.py`) â€” graceful degradation when MT5 not installed
- [x] Pre-trade validation: symbol mapping/suffixes, visible/tradable, market open, spread, stops/freeze level, volume min/step/max, margin, order_check
- [x] Risk sizing integrated into pipeline (`engine/pipeline/risk.py`)
- [x] Symbol handling (XAUUSD â†’ XAUUSD.m)
- [x] order_check implemented; order_send DISABLED (DRY-RUN only)
- [x] Failure injection tests: requote, off quotes, market closed, invalid stops, no money, disconnect mid-order, partial fill, terminal restart
- [x] NO order_send, no demo orders, no real orders â€” verified by tests
- [x] Legacy bridge and EA untouched
- [x] TEST_REPORT.md updated with Phase 2 results
- [x] Gate: owner approval required before any order_send

## B7 Configuration Decisions (ANSWERED by owner 2026-11-15 â€” Phase 3 APPROVED)

- [x] **Default SL:** ATR-based, M5, period 14, multiplier 1.5; applied only when signal has no SL; valid signal SL preserved; volume recalculated from actual SL distance; invalid SL rejected; broker stop-levels respected
- [x] **Trading symbols:** demo and production whitelists separate; no auto-enable symbols; BTC != XAUUSD; explicit symbol approval before live execution
- [x] **Tunnel:** Tailscale proposed; FastAPI not exposed publicly; auth mandatory
- [x] **AI credentials:** Keyring only; never hardcoded/committed; AI disabled until configured
- [x] **AI automation:** Suggest-only by default; no autonomous trade decisions; human approval for consequential actions

## Phase 3 â€” Telegram Reader (COMPLETE â€” mocked only)

- [x] `docs/PHASE3_DESIGN.md` (architecture, mock sessions, parsing, expiry, dedupe, reconnect, audit)
- [x] SourceProvider interface (`engine/adapters/sources/base.py`)
- [x] MockTelegramSourceProvider (`engine/adapters/sources/mock.py`)
- [x] SourceManager (`engine/adapters/sources/manager.py`)
- [x] Test fixtures (`tests/fixtures/telegram/signals.json`)
- [x] Mock provider + extended classifier/parser/expiry/dedupe tests
- [x] **Mocked Telegram sessions ONLY â€” no real login, no live network polling, no real MT5 orders**
- [x] Legacy bridge and EA untouched
- [x] TEST_REPORT.md updated with Phase 3 results
- [x] Gate: owner approval for real Telegram connectivity still PENDING

## Phase 4 â€” Trading Core (COMPLETE â€” committed 55d28ce)

- [x] `engine/trading/position_manager.py` â€” expand signal into sub-orders, broker-side SL/TP per sub-order
- [x] `engine/trading/roulette.py` â€” volume + order roulette, per-source state, account-wide B2 trigger
- [x] `engine/trading/limits.py` â€” max positions, open risk %, daily loss, drawdown, trades/day, exposure
- [x] `engine/trading/reconciliation.py` â€” magic-based matching, orphans, EA conflict guard
- [x] `engine/pipeline/defaults.py` â€” default SL (ATR) + TP 1:3 when absent
- [x] Failure-injection + restart/crash DRY-RUN E2E tests (`tests/test_e2e_dryrun.py`)
- [x] **NO order_send â€” all trading logic DRY-RUN verified**

## Phase 4.1 â€” Persistence + Spec (COMPLETE â€” committed 209ab27, tag `phase4-dryrun`)

- [x] v2 schema: `signal_decisions`, `order_sets`, `sub_orders`, `roulette_states`, `trade_history`
- [x] `PositionManager.restore_from_db()` + per-operation persistence
- [x] `RouletteManager.restore_from_db()` + per-operation persistence
- [x] `docs/ROULETTE_SPEC.md` â€” EA-sourced roulette rules, worked examples, deviations
- [x] `reuse_last_tp` documented (count > TP levels reuses last TP, never invents TPs)
- [x] Break-even / ATR trailing respect broker `stops_level`
- [x] Test total: **173 passed, 0 failed**

## Phase 5 — UI Shell + Status API (COMPLETE — accepted 2026-11-17)

- [x] `engine/api/status.py` — read-only status builder (no order_send path)
- [x] `GET /api/v1/status` — authenticated, read-only engine/mode/adapter/services snapshot
- [x] `GET /ui` — local read-only HTML shell (token in header, localhost only)
- [x] `GET /api/v1/sources`, `/signals`, `/signal-decisions`, `/orders`, `/order-sets`, `/order-sets/{id}/sub-orders`, `/positions`, `/roulette`, `/roulette-states`, `/limits`, `/audit-log` — authenticated read-only data endpoints
- [x] `tests/test_api_status.py`, `tests/test_api_readonly.py` — Phase 5 API coverage (6 passed)
- [x] Pagination (`offset`/`limit`) + audit filters (`action`, `actor_id`) in API/UI with Prev/Next paging controls
- [x] `engine/main.py` wires `PositionManager`, `LimitManager`, `RouletteManager` (DRY-RUN) for read-only API snapshots
- [x] Basic table rendering in `/ui` for list responses (read-only)
- [x] Local launcher: `run_engine_api.bat`, `engine.main --serve` (127.0.0.1:8765)
- [x] Native Control Center engine integration (no WebView/new deps): **Engine Status** panel (Running/Stopped/Error, API Health, DRY-RUN, port, last error) + **START/STOP/RESTART/OPEN ENGINE DASHBOARD**; subprocess-managed owned process; port/health pre-start checks; no duplicate instances; refuses to stop/restart external/unowned process; clear error when engine unavailable; engine not stopped on Control Center close by default; bridge/EA flows preserved
- [x] Manual localhost smoke (CLI): health 200, UI 200, `/api/v1/status` 401 without auth, port/health concurrent-start guard conditions verified, managed stop/restart OK, DB files persist across restart in same data dir (DRY-RUN, no order_send/MT5/Telethon)
- [x] `docs/PHASE5_REPORT.md` added; README updated
- [x] Interactive acceptance (2026-11-17, headless-driven Control Center harness): Control Center launch OK; initial state observed; START on healthy external refused duplicate (info shown, no second instance); Running/external + API health OK verified; OPEN ENGINE DASHBOARD opened `http://127.0.0.1:8765/ui` when healthy; STOP/RESTART on external refused (ownership protection) without terminating; Control Center close did not stop external engine (health remained 200). Managed start/stop/restart lifecycle and no-extra-process/data-persistence previously smoke-verified (CLI, DRY-RUN).

## Phase 6 — Diagnostics, Tray, Autostart, Installer, AI Center (COMPLETE — pending owner acceptance)

- [x] **Diagnostics (core, read-only, redacted):** `engine/diagnostics/{__init__,redact,collector}.py` deep-redacts secrets (keys/tokens/bearer/URL creds/inline & JSON `*_json` blobs) before display/export; `collect_diagnostics`/`export_diagnostics_json` produce safe snapshot (DRY-RUN flags, status/config masked, counts, recent audit/system events, service status) with no `order_send`/trading actions. `engine/store/db.py` read helpers `list_system_events`,`list_service_status`. Authenticated `GET /api/v1/diagnostics` (`engine/api/app.py`). Control Center **EXPORT DIAGNOSTICS** button saves redacted JSON locally. Tests: `tests/test_diagnostics.py`, `tests/test_diagnostics_api.py` (6 passed).
- [x] **Autostart (user-level, reversible):** `engine/autostart.py` manages HKCU Run entry (enable/disable/status/default command), Windows-only, no admin, idempotent/reversible. Control Center autostart status + **TOGGLE AUTOSTART**. Tests: `tests/test_autostart.py` (3 passed, mocked registry — no real system changes).
- [x] **System Tray (low-risk, native, no deps):** `engine/tray.py` (ctypes Win32 tray) integrated in Control Center: show/hide, open dashboard, export diagnostics, exit UI only; tray tooltip reflects engine state. **Does not stop engine by default/on hide/close-tray actions.** HIDE TO TRAY UI action; graceful fallback if unavailable. Tests: `tests/test_tray.py` (3 passed).
- [x] **Installer (local, idempotent, reversible):** `installer/{install_local.ps1,uninstall_local.ps1,install_local.bat,uninstall_local.bat,README.md}` creates/removes user Desktop shortcuts (Control Center, Engine API DRY-RUN) and optional autostart hook; no downloads/bundling/admin, no MT5/Telethon/trading actions; uninstall preserves project files and `data/`. PowerShell parse + `tests/test_installer_artifacts.py` (3 passed).
- [x] **AI Center (Suggest-only):** `engine/ai/{__init__,assistant}.py` disabled by default, `mode=suggest_only` (coerced), no network/LLM/MT5/Telethon, no `order_send`/trading/actions. Local deterministic suggestions only; records metadata to `ai_calls` via `engine/store/db.py` (`insert_ai_call`,`list_ai_calls`) — no secrets. Config defaults `ai.enabled=false`,`ai.mode=suggest_only` (`engine/main.py`). Auth read-only endpoints: `GET /api/v1/ai/status`, `POST /api/v1/ai/suggest`, `GET /api/v1/ai/calls` (`engine/api/app.py`). **Control Center UI panel** (`control_center/nixo_control_center.py`): shows enabled/disabled + suggest-only status, safety notice (no real LLM/network, no MT5/Telethon, no trading/orders, DRY-RUN), in-memory token input, REFRESH status/history, GENERATE LOCAL SUGGESTION, suggestion text and `ai_calls` history display — uses only existing allowed AI API endpoints, no sensitive config/trading actions. Keys (future) only via keyring/SecretStore. Tests: `tests/test_ai_center.py`, `tests/test_ai_center_api.py`, `tests/test_ai_center_ui.py` (8 passed).

**Phase 6 notes:** unit tests for new capabilities executed and passing; stabilization and full end-to-end/system regression reserved for final stabilization phase. No commit/push performed.

## Phase 7 — DEMO Enablement (PLANNING COMPLETE 2026-11-18, implementation not started)

Plan: `docs/PHASE7_PLAN.md` (owner directive, safety invariants, file-by-file changes,
mock verification matrix, open decisions D1-D5).

- [x] Plan written: DEMO-default personal profile (MT5 + Telethon + DEMO `order_send` + signal processing), one explicit startup confirmation, REAL stays off
- [x] Exact implementation-change list identified (`engine/main.py`, `engine/core/config.py`, `engine/adapters/execution/mt5.py`, new `engine/adapters/sources/telegram/provider.py`, new `engine/trading/guard.py`, `engine/pipeline/execute.py`, `engine/api/status.py`, Control Center, offline tests)
- [ ] Owner sign-off on D1 (dry-run shipped default vs local DEMO profile), D2 (DEMO symbol whitelist), D3 (MT5 login/server/terminal path), D4 (Telethon api_id/api_hash/session/chat allowlist), D5 (DEMO limit values)
- [ ] Implement fail-safe defaults + `data/engine.local.json` profile layer + startup confirmation gate
- [ ] Implement gated DEMO `order_send` (DEMO account check, symbol whitelist, `order_check` first, limits gate) — REAL remains disabled
- [ ] Implement Telethon provider (lazy import, keyring credentials, reconnect/backoff) — disabled until credentials configured
- [ ] Offline mock tests: startup confirmation, MT5 send/refusal, reconnection, signal ingestion, execution authorization, error handling, shutdown
- [ ] Status/Control Center reporting: mode + MT5 + Telegram + signals + DEMO orders + REAL off
- [ ] Diagnostics/tray/autostart/installer hardening & stabilization (as needed)
- [ ] 14-day demo soak
- [ ] Real MT5 account connection / real `order_send` / REAL execution — **separate approvals required**
- [ ] Real Telethon login/connectivity — **separate approval required**
- [ ] B7 confirmations (SL/symbol whitelist, tunnel, AI keys/policy) as applicable

## Security rules (verified)

- [ ] `.env.local`, `*.session` not committed (gitignored)
- [ ] No secrets in logs, code, or tests
- [ ] Default mode DRY-RUN â†’ no order_send
- [ ] Legacy bridge untouched

## Test Summary (committed)

- **176 engine tests pass, 0 failed** (Phases 1â€“5 including API/read-only endpoint coverage)
- **19 legacy bridge tests pass, 0 failed**
- Bridge self-test: **PASS**

