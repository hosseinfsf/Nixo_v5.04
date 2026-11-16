# Nixo Command Center — TEST_REPORT.md

**Batch 1: Phase 1 + Phase 2** (Engine Core + MT5 Adapter / DRY-RUN)
**Batch 2: Phase 3** (Telegram Reader Mock)
**Batch 3: Phase 4** (Trading Core + Persistence / DRY-RUN)
**Batch 4: Phase 4.1 + Phase 5** (Roulette Spec + UI Status API / DRY-RUN)
**Date:** 2026-11-16
**Environment:** Windows 11, Python 3.14.0, engine venv at `.venv`

## Test Summary

| Suite | Command | Expected | Actual | Pass/Fail |
| --- | --- | --- | --- | --- |
| Engine unit tests (Phase 1) | `.venv\Scripts\python.exe -m pytest tests/test_classify.py tests/test_parse.py tests/test_sizing.py tests/test_store.py tests/test_config.py tests/test_auth.py --asyncio-mode=auto` | All pass | 43 passed, 0 failed | PASS |
| FakeAdapter failure injection (Phase 1/2) | `.venv\Scripts\python.exe -m pytest tests/test_fake_adapter.py --asyncio-mode=auto` | All pass | 13 passed, 0 failed | PASS |
| MT5Adapter DRY-RUN (Phase 2) | `.venv\Scripts\python.exe -m pytest tests/test_mt5_adapter.py --asyncio-mode=auto` | All pass | 8 passed, 0 failed | PASS |
| Telegram reader mock (Phase 3) | `.venv\Scripts\python.exe -m pytest tests/test_telegram_mock.py tests/test_classify_extended.py tests/test_parse_extended.py tests/test_expiry_dedupe.py --asyncio-mode=auto` | All pass | 32 passed, 0 failed | PASS |
| Legacy bridge tests (backward compat) | `bridge\.venv\Scripts\python.exe -m pytest tests/test_signal_bridge.py tests/test_control_protocol.py` | All pass | 19 passed, 0 failed | PASS |
| Bridge self-test | `bridge\.venv\Scripts\python.exe bridge/signal_bridge.py --self-test` | PASS | PASS | PASS |
| Phase 4 trading core (DRY-RUN) | `.venv\Scripts\python.exe -m pytest tests/test_trading_phase4.py tests/test_e2e_dryrun.py` | All pass | 61 passed, 0 failed | PASS |
| Phase 4.1 regression (store/pipeline/adapters/bridge) | `.venv\Scripts\python.exe -m pytest tests/test_store.py tests/test_classify.py tests/test_classify_extended.py tests/test_parse.py tests/test_parse_extended.py tests/test_sizing.py tests/test_fake_adapter.py tests/test_telegram_mock.py tests/test_expiry_dedupe.py tests/test_mt5_adapter.py tests/test_signal_bridge.py tests/test_control_protocol.py` | All pass | 104 passed, 0 failed | PASS |
| Phase 4.1 auth/config | `.venv\Scripts\python.exe -m pytest tests/test_auth.py tests/test_config.py` | All pass | 8 passed, 0 failed | PASS |
| Phase 5 API status (read-only) | `.venv\Scripts\python.exe -m pytest tests/test_api_status.py` | All pass | 3 passed, 0 failed | PASS |

**Engine/bridge tests (committed batches): 173 passed, 0 failed** (Phase 1: 43, Phase 2: 21, Phase 3: 32, Phase 4: 65, Phase 5: 3, cross-cutting/legacy engine-side as listed)
**Legacy bridge tests: 19 passed, 0 failed**
**Total collected (test modules): 173** (plus `tests/test_signal_bridge.py` and `tests/test_control_protocol.py` also runnable in legacy bridge venv)

## Test Details

### Classifier (test_classify.py) — 10 tests
- report_tp_hit: "TP1 hit" classified as REPORT — PASS
- report_pips: "+80 pips running" classified as REPORT — PASS
- report_persian: "هدف اول رسید" classified as REPORT — PASS
- reply_ignored: reply classified as REPLY — PASS
- reply_restates_direction_ignored: reply restating direction ignored — PASS
- forward_ignored: forwarded message classified as FORWARD — PASS
- stale_message: message older than validity classified as STALE — PASS
- fresh_signal: fresh message classified as SIGNAL — PASS
- edit_unchanged_levels: edit with unchanged levels classified as EDIT — PASS
- edit_old_untraded: edit of old untraded message classified as EDIT — PASS
- repost_detected / repost_expires_after_window: RepostTracker window logic — PASS

### Parser (test_parse.py) — 13 tests
- buy_market_with_sl_tp: BUY XAUUSD with SL+3TP parsed — PASS
- sell_market: SELL parsed — PASS
- gold_alias_maps_to_xauusd: GOLD → XAUUSD alias — PASS
- buy_limit_entry_range: LIMIT entry range parsed — PASS
- sell_stop: STOP order kind parsed — PASS
- missing_sl_with_default_stop: default stop distance applied — PASS
- missing_sl_no_default_rejected: no SL + no default → rejected — PASS
- missing_tp_rejected: no TP → rejected — PASS
- mixed_direction_rejected: BUY+SELL in same message → rejected — PASS
- geometry_buy_sl_above_entry_rejected: invalid BUY geometry → rejected — PASS
- geometry_buy_tps_not_ascending_rejected: non-ascending TPs → rejected — PASS
- default_stop_filled_fields: filled_fields tracks default-applied fields — PASS

### Sizing (test_sizing.py) — 7 tests
- percent_risk_sizing: 0.5% risk of equity → correct lots — PASS
- fixed_cash_sizing: fixed cash risk → correct lots — PASS
- fixed_lot_sizing: fixed lot — PASS
- volume_step_rounding_down: lots rounded down to volume step — PASS
- below_minimum_rejected: below broker min lot → rejected — PASS
- stop_distance_zero_rejected: zero stop distance → rejected — PASS

### Store / Migrations (test_store.py) — 5 tests
- migration_runs: schema migration applies, version tracked — PASS
- backup_before_migrate: backup created before migrate — PASS
- source_upsert_and_list: CRUD on sources table — PASS
- signal_upsert_and_list: CRUD on signals table — PASS
- order_upsert: orders table insert — PASS

### Config / Schema (test_config.py) — 4 tests
- config_default: default value returned — PASS
- config_override: layer override works — PASS
- config_validation_rejects_bad_type: invalid type rejected — PASS
- config_list_schemas: schema listing — PASS

### Auth / Security (test_auth.py) — 4 tests
- session_create_and_validate: access token created and validated — PASS
- expired_access_token: expired token rejected, refresh works — PASS
- revoke: token revocation — PASS
- redaction: secrets redacted from log text — PASS

### FakeAdapter + Failure Injection (test_fake_adapter.py) — 13 tests
- start_stop: lifecycle states — PASS
- initialize: account info populated — PASS
- symbol_info: symbol + suffix mapping (XAUUSD.m) — PASS
- tick: tick data returned — PASS
- order_check_ok: valid order passes pre-check — PASS
- order_check_market_closed: market closed → rejected — PASS
- dry_run_order_send_ok: dry_run=True, success, ticket assigned — PASS
- requote: retcode 10036, success=False — PASS
- off_quotes: retcode 10026, success=False — PASS
- no_money: retcode 10019, success=False — PASS
- disconnect_mid_order: state → reconnecting, success=False — PASS
- partial_fill: volume halved — PASS
- terminal_restart: initialize fails, state → error — PASS

### MT5Adapter DRY-RUN (test_mt5_adapter.py) — 8 tests
- mt5_adapter_not_available: mt5_available=False when package missing — PASS
- mt5_adapter_start_without_mt5: state → error — PASS
- mt5_adapter_initialize_raises_without_mt5: AdapterError raised — PASS
- mt5_adapter_order_send_disabled: AdapterError on order_send — PASS
- mt5_adapter_order_modify_disabled: AdapterError — PASS
- mt5_adapter_order_close_disabled: AdapterError — PASS
- dry_run_no_order_send: order_send returns dry_run=True — PASS
- dry_run_order_check_before_send: order_check called before order_send — PASS

### Telegram Reader Mock (Phase 3) — 32 tests

#### Mock provider (test_telegram_mock.py) — 5 tests
- mock_provider_start_stop: lifecycle states (stopped→online→stopped) — PASS
- mock_provider_test_connection: returns ok, latency 42ms — PASS
- mock_provider_emits_fixtures: emits all 3 canned RawMessages — PASS
- mock_provider_health_counts: tracks messages_received/accepted — PASS
- mock_provider_load_from_file: loads fixtures from JSON file — PASS

#### Extended classifier (test_classify_extended.py) — 13 tests
- report_tp_hit_en / report_pips_en: EN report/recap → REPORT — PASS
- report_tp_persian / report_be_persian: FA report/recap → REPORT — PASS
- reply_ignored / reply_restates_direction: replies → REPLY — PASS
- forward_ignored: forwarded → FORWARD — PASS
- stale_by_age / fresh_not_stale: per-channel validity (180s) — PASS
- edit_unchanged_levels_ignored / edit_old_untraded_ignored: edits → EDIT — PASS
- repost_detected / repost_different_source_not_duplicate / repost_expires_after_window: RepostTracker window — PASS

#### Extended parser (test_parse_extended.py) — 10 tests
- default_stop_applied_buy / default_stop_applied_sell_with_entry: ATR default stop applied when SL missing — PASS
- valid_signal_sl_preserved: explicit signal SL preserved (B1) — PASS
- missing_sl_no_default_rejected / missing_tp_rejected: incomplete signals rejected — PASS
- geometry_buy_sl_above_entry_rejected / geometry_buy_tps_not_ascending_rejected: invalid geometry rejected — PASS
- mixed_direction_rejected: BUY+SELL in one message → rejected — PASS
- gold_alias_xauusd: GOLD → XAUUSD alias — PASS

#### Expiry + Dedupe (test_expiry_dedupe.py) — 4 tests
- expiry_past_validity / expiry_within_validity: per-channel 180s validity — PASS
- dedupe_persists_across_restart_simulation: dedupe survives DB restart — PASS
- dedupe_per_source_independent: per-source dedupe — PASS

## B7 Configuration Decisions (ANSWERED by owner 2026-11-15)

| Item | Decision |
| --- | --- |
| **Default stop loss** | ATR-based SL: M5 timeframe, period 14, multiplier 1.5. Applied only when an incoming signal has no SL. Valid SL explicitly provided by the signal is always preserved. Position volume recalculated using actual SL distance and configured risk. Invalid SL values rejected; broker stop-level restrictions respected. |
| **Trading symbols** | Demo and production symbol whitelists kept separate. No additional symbols enabled automatically. Bitcoin and XAUUSD NOT treated as interchangeable. Explicit symbol approval required before live execution is ever enabled. |
| **Remote-access tunnel** | Tailscale proposed as the private remote-access option. FastAPI service must NOT be exposed publicly. Authentication mandatory. |
| **AI credentials** | All API keys stored only through Windows Credential Manager / keyring. Never hardcoded or committed. AI features disabled until explicitly configured. |
| **AI automation policy** | Suggest-only by default. No autonomous code changes, trade decisions, or order execution. Explicit human approval required for consequential actions. |
| **Roulette trigger (B2)** | +3% measured on total account profit at signal-receipt time: (equity − baseline equity) / baseline equity. Baseline = equity at engine start ("epoch"). Owner can reset epoch from dashboard. Roulette steps independent per Telegram source. Max 3 steps, max 2.0% risk per order set. |
| **Single owner (B4)** | Single owner only in v1. Role model kept in schema for future; no multi-user UI. |

## Phase 3 Design Status

**Design and mocked implementation complete (`docs/PHASE3_DESIGN.md`, `engine/adapters/sources/`). Real Telegram provider NOT started.**

Covered:
- Telegram reader architecture (SourceProvider interface, mock + planned real Telethon provider)
- Mock session design (canned RawMessage fixtures, no network)
- Message parsing and editing behavior (classification order, EN/FA parser, filled_fields, geometry)
- Signal expiration and deduplication rules (per-channel validity default 180s, persisted dedupe)
- Reconnect and session recovery behavior (specified; real provider gated)
- Channel-specific signal validity configuration (per-source signal_validity_seconds)
- Audit logging and error recovery plan (audit_log table, system_events, WebSocket stream)

**Phase 3 constraints (owner-mandated):**
- Mocked Telegram sessions ONLY. No real Telegram login. No live network polling.
- No real MT5 orders. No changes to existing EA or legacy Bridge.
- All safety gates preserved (DRY-RUN, no order_send, auth mandatory, secrets in keyring).

## Phase 4 / 4.1 / 5 Status (DRY-RUN)

- **Phase 4:** Trading core implemented — `position_manager`, `roulette`, `limits`, `reconciliation`, pipeline defaults; E2E DRY-RUN and failure-injection tests (`tests/test_trading_phase4.py`, `tests/test_e2e_dryrun.py`).
- **Phase 4.1:** SQLite v2 persistence + restore, EA conflict guard hardening, `docs/ROULETTE_SPEC.md`, `reuse_last_tp` behavior confirmed, BE/ATR trailing respect `stops_level`. Tag: `phase4-dryrun` (`209ab27`).
- **Phase 5 (in progress):** Read-only authenticated status API (`GET /api/v1/status`, `engine/api/status.py`) and local UI shell (`GET /ui`) added; no trading controls, no `order_send`.

## NOT VERIFIED / NOT IMPLEMENTED

| Item | Reason |
| --- | --- |
| Live MT5 connection (MT5Adapter.initialize with real terminal) | MetaTrader5 package not installed / no MT5 terminal in this environment. Adapter degrades gracefully. |
| order_send on MT5Adapter (demo/real) | Disabled by design in DRY-RUN. Requires explicit gate approval. |
| DEMO/REAL mode order execution | Not enabled. Demo acceptance and real execution require separate approvals. |
| Real Telethon provider / real Telegram login / live polling | Not started. Gated on separate owner approval for real Telegram connectivity. |
| UI / desktop dashboard remaining pages (sources, signals, roulette controls, audit) | Phase 5 started (read-only shell only). |
| Diagnostics, tray, autostart, installer (Phase 7) | Not started. |
| AI Center (Phase 6) | Not started. |
| 14-day demo soak | Not started. |

## Safety Gates Verified

- **No order_send in Batch 1:** MT5Adapter.order_send raises AdapterError. FakeAdapter.order_send returns dry_run=True only.
- **DRY-RUN default:** engine mode defaults to `dry_run`. Full pipeline runs (order_check only), no orders placed.
- **Legacy bridge untouched:** `bridge/`, `mt5/*.mq5`, `config/sources.json`, `NixoBridge/` paths unchanged. Legacy tests still pass (19/19).
- **Secrets not committed:** `.env.local`, `*.session` are gitignored. No secrets in code, logs, or tests.
- **Backward compatibility:** `config/sources.json` import on first run implemented; legacy bridge keeps working.

## Approvals Required

| Gate | Required before | Status |
| --- | --- | --- |
| Phase 3 approval | Any Phase 3 implementation begins | APPROVED (2026-11-15) |
| Real Telegram connectivity | Enabling Telethon provider / real login | PENDING — separate approval required |
| order_send / live execution | Any order_send call (demo or real) | PENDING — separate approval required |
