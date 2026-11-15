# Nixo Command Center — Project Checklist

**Folder:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`

## Phase 0 — Audit (APPROVED)

- [x] Read entire repository
- [x] Run existing tests: 19 passed
- [x] Bridge self-test: PASS
- [x] Documented real roulette rules from EA
- [x] `docs/AUDIT.md`
- [x] `docs/MIGRATION_PLAN.md`
- [x] `docs/PROGRESS_CHECKLIST.md`
- [x] Gate: owner approval

## Phase 1 — Engine Core (COMPLETE — committed)

- [x] Package skeleton (`engine/`)
- [x] Async event bus (`engine/core/events.py`)
- [x] SQLite store + migrations + backup-before-migrate (`engine/store/db.py`)
- [x] Repositories (`engine/store/db.py`)
- [x] Config layers + schema-driven settings (`engine/core/config.py`)
- [x] Secrets via Windows Credential Manager / keyring (`engine/security/__init__.py`)
- [x] FakeAdapter (`engine/adapters/execution/fake.py`)
- [x] Pipeline: classify, parse, validate, expiry, dedupe, risk, execute (`engine/pipeline/`)
- [x] Classifier unit tests: reports, replies, forwards, reposts, stale, edits, Persian
- [x] Parser unit tests: EN/FA, symbol aliases, entry/SL/TP1-3, order kind, geometry, default stop, filled_fields
- [x] Sizing unit tests: percent risk, fixed cash, fixed lot, rounding, limits
- [x] Supervisor service lifecycle (`engine/supervisor/service.py`)
- [x] FastAPI API v1 with auth (`engine/api/app.py`)
- [x] Addendum A: plugin/manifest (`engine/plugins/__init__.py`), LocalAuth (`engine/auth/local_auth.py`), audit log (`engine/audit.py`), fake Hub (`engine/hub.py`)
- [x] First-run import of `config/sources.json` + `bridge_state.json` (`engine/main.py`)
- [x] TEST_REPORT.md with Phase 1 results

## Phase 2 — MT5 Adapter + DRY-RUN (COMPLETE — committed)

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

## Phase 3 — Telegram Reader (NOT STARTED)

- [ ] Telethon user client, multiple sources
- [ ] Login flow (API id/hash, phone, code, 2FA)
- [ ] Auto-reconnect with backoff + jitter, watchdog
- [ ] Proxy manager (MTProto/SOCKS5/HTTP)
- [ ] Classification before parsing
- [ ] Parser EN/FA with default stop
- [ ] UI Parse Tester
- [ ] Initially mocked/test sessions only — no real Telegram without approval

## Phase 4–7 (NOT STARTED)

- [ ] Position management, roulette, limits, reconciliation
- [ ] UI shell + remaining pages
- [ ] Diagnostics, tray, autostart, installer
- [ ] 14-day demo soak

## Open owner confirmations (B7, before Phase 2 demo)

- [ ] Default stop distance per symbol + list of traded symbols
- [ ] Remote-access tunnel choice (Cloudflare Tunnel vs Tailscale)
- [ ] AI keys exist? Auto-complete missing stops or suggest only?

## Security rules (verified)

- [ ] `.env.local`, `*.session` not committed (gitignored)
- [ ] No secrets in logs, code, or tests
- [ ] Default mode DRY-RUN → no order_send
- [ ] Legacy bridge untouched
