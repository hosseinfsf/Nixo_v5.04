# Nixo Command Center — Project Checklist

**Folder:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`
**Checkpoint:** `d33f5e9` (Phase 1 + Phase 2 DRY-RUN milestone)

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

## Phase 4–7 (NOT STARTED)

- [ ] Position management, roulette, limits, reconciliation
- [ ] UI shell + remaining pages
- [ ] Diagnostics, tray, autostart, installer
- [ ] 14-day demo soak

## Security rules (verified)

- [ ] `.env.local`, `*.session` not committed (gitignored)
- [ ] No secrets in logs, code, or tests
- [ ] Default mode DRY-RUN → no order_send
- [ ] Legacy bridge untouched

## Test Summary (committed)

- **115 engine tests pass, 0 failed** (Phase 1: 43, Phase 2: 21, Phase 3: 32 + cross-cutting)
- **19 legacy bridge tests pass, 0 failed**
- Bridge self-test: **PASS**
