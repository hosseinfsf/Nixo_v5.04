# Nixo Command Center — TEST_REPORT.md

**Batch 1: Phase 1 + Phase 2** (Engine Core + MT5 Adapter / DRY-RUN)
**Date:** 2026-11-14
**Environment:** Windows 11, Python 3.14.0, engine venv at `.venv`

## Test Summary

| Suite | Command | Expected | Actual | Pass/Fail |
| --- | --- | --- | --- | --- |
| Engine unit tests (Phase 1) | `.venv\Scripts\python.exe -m pytest tests/test_classify.py tests/test_parse.py tests/test_sizing.py tests/test_store.py tests/test_config.py tests/test_auth.py --asyncio-mode=auto` | All pass | 43 passed, 0 failed | PASS |
| FakeAdapter failure injection (Phase 1/2) | `.venv\Scripts\python.exe -m pytest tests/test_fake_adapter.py --asyncio-mode=auto` | All pass | 13 passed, 0 failed | PASS |
| MT5Adapter DRY-RUN (Phase 2) | `.venv\Scripts\python.exe -m pytest tests/test_mt5_adapter.py --asyncio-mode=auto` | All pass | 8 passed, 0 failed | PASS |
| Legacy bridge tests (backward compat) | `bridge\.venv\Scripts\python.exe -m pytest tests/test_signal_bridge.py tests/test_control_protocol.py` | All pass | 19 passed, 0 failed | PASS |
| Bridge self-test | `bridge\.venv\Scripts\python.exe bridge/signal_bridge.py --self-test` | PASS | PASS | PASS |

**Total new engine tests: 64 passed, 0 failed**
**Total legacy tests: 19 passed, 0 failed**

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

## NOT VERIFIED / NOT IMPLEMENTED

| Item | Reason |
| --- | --- |
| Live MT5 connection (MT5Adapter.initialize with real terminal) | MetaTrader5 package not installed; no MT5 terminal available. Adapter degrades gracefully (marks NOT VERIFIED). |
| order_send on MT5Adapter | Disabled by design in DRY-RUN. Raises AdapterError if called. Gate approval required before enabling. |
| DEMO/REAL mode order execution | Not implemented in Batch 1 (DRY-RUN only). Gate approval required for Phase 2 demo and Phase 4 demo acceptance. |
| Telegram reader (Phase 3) | Not started. Will use mocked/controlled sessions initially. |
| UI / desktop dashboard (Phases 5-7) | Not started. |
| Diagnostics self-test (Phase 7) | Not started. |
| AI Center (Phase 6) | Not started. |

## Safety Gates Verified

- **No order_send in Batch 1:** MT5Adapter.order_send raises AdapterError. FakeAdapter.order_send returns dry_run=True only.
- **DRY-RUN default:** engine mode defaults to `dry_run`. Full pipeline runs (order_check only), no orders placed.
- **Legacy bridge untouched:** `bridge/`, `mt5/*.mq5`, `config/sources.json`, `NixoBridge/` paths unchanged. Legacy tests still pass (19/19).
- **Secrets not committed:** `.env.local`, `*.session` are gitignored. No secrets in code, logs, or tests.
- **Backward compatibility:** `config/sources.json` import on first run implemented; legacy bridge keeps working.

## Decisions Needed from Owner (B7, before Phase 2 demo)

1. Default stop distance per symbol + list of traded symbols (setup wizard collects).
2. Remote-access tunnel choice (Cloudflare Tunnel vs Tailscale).
3. AI keys exist? Auto-complete missing stops or suggest only?
