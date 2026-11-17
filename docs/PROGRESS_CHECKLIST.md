# Nixo Command Center — Project Checklist

**Folder:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`
**Checkpoint:** `209ab27` (Phase 4.1, tag `phase4-dryrun`)

## Phase 0 — Audit (APPROVED)

- [x] Read entire repository
- [x] Run existing tests: 19 passed
- [x] Bridge self-test: PASS
- [x] Documented real roulette rules from EA
- [x] `docs/AUDIT.md`, `docs/MIGRATION_PLAN.md`, `docs/PROGRESS_CHECKLIST.md`
- [x] Gate: owner approval

## Phase 1 — Engine Core (COMPLETE — committed d33f5e9)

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

## Phase 2 — MT5 Adapter + DRY-RUN (COMPLETE — committed d33f5e9)

- [x] MT5Adapter (`engine/adapters/execution/mt5.py`) — graceful degradation when MT5 not installed
- [x] Pre-trade validation: symbol mapping/suffixes, visible/tradable, market open, spread, stops/freeze level, volume min/step/max, margin, order_check
- [x] Risk sizing integrated into pipeline (`engine/pipeline/risk.py`)
- [x] Symbol handling (XAUUSD → XAUUSD.m)
- [x] order_check implemented; order_send DISABLED (DRY-RUN only)
- [x] Failure injection tests: requote, off quotes, market closed, invalid stops, no money, disconnect mid-order, partial fill, terminal restart
- [x] NO order_send, no demo orders, no real orders — verified by tests
- [x] Legacy bridge and EA untouched
- [x] TEST_REPORT.md updated with Phase 2 results
- [x] Gate: owner approval required before any order_send

## B7 Configuration Decisions (ANSWERED by owner 2026-11-15 — Phase 3 APPROVED)

- [x] **Default SL:** ATR-based, M5, period 14, multiplier 1.5; applied only when signal has no SL; valid signal SL preserved; volume recalculated from actual SL distance; invalid SL rejected; broker stop-levels respected
- [x] **Trading symbols:** demo and production whitelists separate; no auto-enable symbols; BTC != XAUUSD; explicit symbol approval before live execution
- [x] **Tunnel:** Tailscale proposed; FastAPI not exposed publicly; auth mandatory
- [x] **AI credentials:** Keyring only; never hardcoded/committed; AI disabled until configured
- [x] **AI automation:** Suggest-only by default; no autonomous trade decisions; human approval for consequential actions

## Phase 3 — Telegram Reader (COMPLETE — mocked only)

- [x] `docs/PHASE3_DESIGN.md` (architecture, mock sessions, parsing, expiry, dedupe, reconnect, audit)
- [x] SourceProvider interface (`engine/adapters/sources/base.py`)
- [x] MockTelegramSourceProvider (`engine/adapters/sources/mock.py`)
- [x] SourceManager (`engine/adapters/sources/manager.py`)
- [x] Test fixtures (`tests/fixtures/telegram/signals.json`)
- [x] Mock provider + extended classifier/parser/expiry/dedupe tests
- [x] **Mocked Telegram sessions ONLY — no real login, no live network polling, no real MT5 orders**
- [x] Legacy bridge and EA untouched
- [x] TEST_REPORT.md updated with Phase 3 results
- [x] Gate: owner approval for real Telegram connectivity still PENDING

## Phase 4 — Trading Core (COMPLETE — committed 55d28ce)

- [x] `engine/trading/position_manager.py` — expand signal into sub-orders, broker-side SL/TP per sub-order
- [x] `engine/trading/roulette.py` — volume + order roulette, per-source state, account-wide B2 trigger
- [x] `engine/trading/limits.py` — max positions, open risk %, daily loss, drawdown, trades/day, exposure
- [x] `engine/trading/reconciliation.py` — magic-based matching, orphans, EA conflict guard
- [x] `engine/pipeline/defaults.py` — default SL (ATR) + TP 1:3 when absent
- [x] Failure-injection + restart/crash DRY-RUN E2E tests (`tests/test_e2e_dryrun.py`)
- [x] **NO order_send — all trading logic DRY-RUN verified**

## Phase 4.1 — Persistence + Spec (COMPLETE — committed 209ab27, tag `phase4-dryrun`)

- [x] v2 schema: `signal_decisions`, `order_sets`, `sub_orders`, `roulette_states`, `trade_history`
- [x] `PositionManager.restore_from_db()` + per-operation persistence
- [x] `RouletteManager.restore_from_db()` + per-operation persistence
- [x] `docs/ROULETTE_SPEC.md` — EA-sourced roulette rules, worked examples, deviations
- [x] `reuse_last_tp` documented (count > TP levels reuses last TP, never invents TPs)
- [x] Break-even / ATR trailing respect broker `stops_level`
- [x] Test total: **173 passed, 0 failed**

## Phase 5 — UI Shell + Status API (IN PROGRESS)

- [x] `engine/api/status.py` — read-only status builder (no order_send path)
- [x] `GET /api/v1/status` — authenticated, read-only engine/mode/adapter/services snapshot
- [x] `GET /ui` — local read-only HTML shell (token in header, localhost only)
- [x] `GET /api/v1/sources`, `/signals`, `/signal-decisions`, `/orders`, `/order-sets`, `/order-sets/{id}/sub-orders`, `/positions`, `/roulette`, `/roulette-states`, `/limits`, `/audit-log` — authenticated read-only data endpoints
- [x] `tests/test_api_status.py`, `tests/test_api_readonly.py` — Phase 5 API coverage (6 passed)
- [x] Pagination (`offset`/`limit`) + audit filters (`action`, `actor_id`) in API/UI with Prev/Next paging controls
- [x] `engine/main.py` wires `PositionManager`, `LimitManager`, `RouletteManager` (DRY-RUN) for read-only API snapshots
- [x] Basic table rendering in `/ui` for list responses (read-only)
- [x] Local launcher + desktop link: `run_engine_api.bat`, `engine.main --serve` (127.0.0.1:8765), Control Center **OPEN ENGINE DASHBOARD** button, README note
- [ ] Richer desktop shell integration (embedded panel in control_center / desktop) and manual localhost smoke with running engine+API on localhost

## Phase 6–7 (NOT STARTED)

- [ ] Diagnostics, tray, autostart, installer
- [ ] AI Center (suggest-only)
- [ ] 14-day demo soak

## Security rules (verified)

- [ ] `.env.local`, `*.session` not committed (gitignored)
- [ ] No secrets in logs, code, or tests
- [ ] Default mode DRY-RUN → no order_send
- [ ] Legacy bridge untouched

## Test Summary (committed)

- **176 engine tests pass, 0 failed** (Phases 1–5 including API/read-only endpoint coverage)
- **19 legacy bridge tests pass, 0 failed**
- Bridge self-test: **PASS**
