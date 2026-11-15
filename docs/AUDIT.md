# Nixo Command Center — Phase 0 Audit

**Repo audited:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`
**Audited by:** Kilo (agent)
**Date:** 2026-11-14
**Scope:** Read-only. No code changed. Existing tests run as baseline.

## 1. What exists (verified by reading the tree)

| Path | Role | Condition |
| --- | --- | --- |
| `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5` | Primary Nixo EA (~7,820 lines) | Present, not compiled in repo. Signal-copy models A_BASE/B_ORDER/C_VOLUME/D_COMBINED, volume + order roulette, risk ladder, SEEN/NEW dedupe via MT5 GlobalVariables. |
| `mt5/Nixo_v5.03_Telegram_DualRoulette_Runner.mq5` | Secondary EA variant | Present (~3,700+ lines scanned), same roulette primitives with different defaults (`InpRouletteTrigger = 0.50`). |
| `bridge/signal_bridge.py` | Telethon + RSS reader → `NixoBridge\inbox\*.sig` | 732 lines. Parser, classifier (NEW/EDIT/CLOSE/CANCEL/BE), atomic event writer, state in `bridge_state.json`. |
| `bridge/control_protocol.py` | Legacy control.json bridge gate | Older schema (`protocol_version`, `system_enabled`, `demo_only`). |
| `shared/control_protocol.py` | Shared fail-closed gate | `allow_new_intake()`: master_armed + fresh ea_status heartbeat (<15s) + trade_mode DEMO. |
| `control_center/` | Tkinter Control Center | `nixo_control_center.py`, `source_wizard.py`, `sources_store.py`, etc. Master ON/OFF writes `control.json`. |
| `reporting/nixo_report.py` | Reporting | Present. |
| `config/sources.json` | Source config | 2 Telegram sources (`prime_fx_accadmy97`, `LFT_Journals`), both XAUUSD. |
| `NixoBridge/control.json` | Control state | `master_armed: true`, 2 sources enabled. |
| `tests/` | pytest suite | `test_signal_bridge.py` (10 tests), `test_control_protocol.py` (6 tests). |
| `bridge/.env.local` | Secrets | **Contains live Telegram API ID and API hash** (seen during audit). Never to be printed or committed. Already gitignored. |
| `bridge/nixo_telegram.session` | Telethon session | Present. Secret. Gitignored. |
| `README.md`, `README_FA.md`, `DEMO_SAFE_CHECKLIST.md`, `CHANGELOG_FA.md`, `CHANGELOG_FA_v5.04.md` | Docs | Present. |
| `memory-bank/` | Agent context | `activeContext.md`, `progress.md`, `productContext.md`. |
| `samples/telegram_signal_examples.md` | Signal samples | Persian/English examples. |

No `docs/`, no `engine/`, no `desktop/`, no `scripts/`, no installer, no SQLite store, no API, no WebSocket, no proxy manager, no AI center. These are to be built (Phase 1+).

## 2. Existing tests — baseline (run, not assumed)

Command: `bridge\.venv\Scripts\python.exe -m pytest tests/` (Python 3.14.0, pytest installed into the venv for this run)

Result: **19 passed, 0 failed** in 0.85 s.

- `tests/test_signal_bridge.py`: 10 tests (BUY/SELL market, limit entry range, sell stop, GOLD alias → XAUUSD, mixed direction rejected, missing SL/TP rejected, norm_num, BE/edit/close/cancel updates).
- `tests/test_control_protocol.py`: 6 tests (default disarmed, missing control fail-closed, armed requires fresh demo status, real account blocked, malformed control fail-closed, atomic write roundtrip).

Bridge self-test: `bridge/signal_bridge.py --self-test` → **PASS**.

## 3. Real roulette rules documented from the EA (not invented)

All from `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5` (the v5.04 EA is the primary signal-copy EA; the v5.03 runner uses the same primitives with different defaults).

**Signal-copy models** (`ENUM_SIGNAL_MODEL`, `InpSignalLiveModel` default `SIGNAL_MODEL_D_COMBINED`):
- `0 A_BASE`: neither roulette.
- `1 B_ORDER`: Order Roulette only (order count varies).
- `2 C_VOLUME`: Volume Roulette only (volume step varies).
- `3 D_COMBINED`: both.

**Volume Roulette** (models 2, 3) — per `sourceHash`, persisted in MT5 GlobalVariables under `P{model}V` / `L{model}V`:
- Initial step 1, cap `InpSignalMaxVolumeStep` (= 5).
- Win (batch net > 0): `step = min(maxStep, step + 1)`.
- Loss (batch net < 0): `step = max(1, step - 1)`.
- Flat (|profit| < 0.15 × riskMoney, else < 0.01): no change.
- Volume multiplier `= 1 + max(0, factor) × max(0, step - 1)` where factor = `InpSignalVolumeStepFactor` (= 1.0).
- Total lots `= baseLot × multiplier`; if `!InpSignalSplitRiskAcrossOrders` (default false) then `×= orderCount`.
- Base lot: risk percent of equity (`equity × baseRiskPct / 100`) or fixed cash risk, divided by `lossPerLot` from `OrderCalcProfit(1.0 lot, entry→sl)` + commission per lot; normalized down, clamped to `[minLot, maxLot]`; below min → rejected, no minimum-lot override.

**Order Roulette** (models 1, 3) — per `sourceHash`, keys `P{model}O` / `L{model}O`:
- Initial `InpSignalInitialOrderCount` (= 1), cap `InpSignalMaxOrderCount` (= 8).
- Win: `step > maxOrderCount/2 ? maxOrderCount : step × 2`.
- Loss: `max(1, step - 1)`.

**Risk ladder (account-level risk roulette)** — separate from signal-copy roulette:
- `InpBaseRisk` = 0.25, `InpMaxStep` = 50, `InpMaxRiskPct` = 0.50, `InpRouletteTrigger` = 4.00.
- Activation: `(equity - startEquity) / startEquity × 100 >= trigger` (or trigger <= 0 → always on). Then `ROULETTE ON`, step = 1.
- Current risk `= baseRisk × step`, capped at `InpMaxRiskPct`.
- Win → `min(maxStep, step + 1)`; loss → `max(1, step - 1)`.
- `InpHardStopPct` = 5.0: stop all trading at −5% from start.

**Dedupe (EA side):**
- `SEEN` key `= SignalGlobalKey(signalHash, "SEEN")`; existence check only, value set to `TimeCurrent()`. Persisted in MT5 GlobalVariables (in-terminal, not disk).
- `NEW` key dedupe for NEW actions.
- Stale: `TimeGMT() - signalUnix > InpBridgeMaxAgeSeconds` (default 120 s).

**Dedupe (bridge side):**
- `processed[source_id]` = list of message ids, capped `MAX_PROCESSED_PER_SOURCE = 500`.
- Startup boundary: last 50 messages per channel marked seen at startup (no backfill).
- Stale: `age > SIGNAL_MAX_AGE_SECONDS` (180 s).

**Control gate (`shared/control_protocol.allow_new_intake`):**
- Fail-closed: missing/malformed `control.json` → no intake.
- Requires `master_armed == true`, fresh `ea_status.json` heartbeat (≤ 15 s), `trade_mode == DEMO`.

**Inbox format (`NIXO_SIG_V1`):** pipe-delimited `.sig` files:
`NIXO_SIG_V1|event_uid|signal_id|source_id|action|symbol|side|order_kind|entry|sl|tp1|tp2|tp3|unix_time`, atomic write (`.tmp` + `os.replace`).

## 4. Defects verified in this snapshot (to fix, not to preserve blindly)

| # | Defect | Evidence | Phase |
| --- | --- | --- | --- |
| D1 | Secrets in plaintext `bridge/.env.local` (live Telegram API id + hash present in the working tree) | Read during audit; gitignored but present | P0/P1 (move to Credential Manager) |
| D2 | RSS dedupe `list(seen)[-500:]` loses insertion order / nondeterministic | `signal_bridge.py:554` `seen_map[sid] = list(seen)[-500:]` | P1 |
| D3 | Bridge state kept in one JSON file (`bridge_state.json`) | `signal_bridge.py:32` `STATE_FILE` | P1 (SQLite migration) |
| D4 | EA SEEN/NEW dedupe lives in MT5 GlobalVariables only — not persisted to disk, lost on terminal restart | `mt5/*.mq5:2985-2988` | P4 (reconciliation) |
| D5 | Telegram client has no reconnect/backoff/watchdog; `run_until_disconnected` exits on disconnect | `signal_bridge.py:638` | P3 |
| D6 | `handle_message` mutates `self.state` and saves on every message; no lock around state | `signal_bridge.py:450-448` | P1/P3 |
| D7 | `norm_num` collapses mixed separators (`"4.040,50" → 4.0405`) — lossy for European formats | `signal_bridge.py:84-90`, test asserts this behavior | P1 (parser port must decide) |
| D8 | RSS/Atom first-start baseline marks everything seen but a failed baseline "retries" — partially addressed; no per-item age validation against 180s for feed entries | `signal_bridge.py:513-561` | P1 |
| D9 | No proxy support (MTProto/SOCKS5/HTTP), no system-proxy guard needed | Not present | P3 |
| D10 | No API, no WebSocket, no auth, no SQLite, no supervisor | Not present | P1/P2 |
| D11 | `NixoBridge/control.json` (old schema, `system_enabled`/`demo_only`) coexists with `shared/control_protocol.py` schema (`master_armed`) — two control formats | Both files present | P1 (unify or keep both readable) |

**Not present in this snapshot (per brief they are dead/deferred):** `notifier.py`, `x_bridge/`, TradingView webhook, `panel.html`/stdlib panel, `ai_bridge/` exists as advisory-only (`nixo_ai_bridge.py`). These are out of scope for v1 per Addendum A (Telegram signals only; RSS/X/TV deferred).

## 5. What must be preserved (migration rule, section 2)

Do not move or rename until a migration is approved:
- `Common\Files\NixoBridge` paths (inbox/review, `control.json`, `ea_status.json`, `bridge_events.csv`)
- `NIXO_SIG_V1` pipe-delimited inbox format
- `config/sources.json`
- Deal export CSV format (reporter output)

The new engine imports `config/sources.json` and `bridge_state.json` on first run and keeps exporting `sources.json` while the legacy bridge exists.

## 6. Security observations

- `bridge/.env.local` contains **real Telegram API credentials** (API id and hash). Must never be committed or printed. Already covered by `.gitignore` but present in the working tree; Phase 1 moves secrets to Windows Credential Manager via `keyring`.
- `bridge/nixo_telegram.session` is a Telethon session file — secret, gitignored.
- Local bind only in the new design; API tokens in headers, never URLs.
- EA enforces Demo-only before external live orders; new engine adds its own DRY-RUN → DEMO → REAL unlock.

## 7. Phase 0 baseline summary

- Existing tests: **19 passed**.
- Bridge self-test: **PASS**.
- No code changes made.
- Docs to create: `docs/AUDIT.md` (this file), `docs/MIGRATION_PLAN.md`.

**Gate: approval required before Phase 1 (engine core).**
