# Phase 7 - DEMO Enablement Plan (PLANNING ONLY - no implementation yet)

Status: **PLAN - awaiting owner sign-off on the decisions in section 6**
Checkpoint base: `b91700b` (working tree also contains uncommitted Phase 5/6 work)
Scope gate: no real MT5 account is connected, no real Telethon login, no order is
sent, no commit/push is performed until the owner approves this plan.

## 1. Owner directive being planned against

- Personal testing runs in **DEMO**.
- MT5 connection **ENABLED**.
- Telethon (Telegram reader) **ENABLED**.
- `order_send` **ENABLED for DEMO** only.
- Signal processing **ENABLED when configured** (sources configured + credentials present).
- Engine ready to start after **one explicit user confirmation** that shows mode and
  enabled components.
- No per-order confirmation for normal DEMO actions.
- REAL remains disabled by default and requires a deliberate, separate action plus an
  explicit confirmation; DEMO must never silently become REAL.
- Risk limits, SL/TP rules and roulette behaviour stay intact; no risk check is bypassed.

## 2. Safety invariants (must hold after implementation)

1. Code-level defaults remain fail-safe (`engine.mode = dry_run`, MT5/Telegram/
   order_send off). DEMO is opt-in through an explicit local profile, and the conflict
   is resolved in decision **D1**.
2. `MT5Adapter.order_send` is only callable when the adapter was constructed with an
   explicit `allow_order_send=True`, and only while the connected account reports
   `trade_mode == "demo"`. A REAL account in DEMO mode is refused before send.
3. REAL requires `engine.mode = real` **and** `engine.allow_real_orders = true`
   **and** `real_confirmed=True` passed at startup; any missing piece keeps execution
   in check-only mode with a recorded reason.
4. Every execution path still calls `order_check` first and the risk limits gate
   (`LimitManager`) before `order_send`.
5. Secrets (MT5 password, Telegram api_hash) only through `SecretStore`/keyring; never
   in `data/engine.local.json`, logs, diagnostics, or tests.
6. No network is touched by tests: MT5 and Telethon are faked at module level.
7. `data/` and the five owner-modified files stay untouched; no commit, no push.

## 3. Target startup sequence

```
Control Center START
  -> read data/engine.local.json profile (mode=demo, components)
  -> single confirmation dialog: mode + MT5 + Telegram + DEMO orders + REAL off
  -> launch: python -m engine.main --serve --profile demo --confirm-start
  -> engine validates profile + confirmation, else stays in safe dry-run
  -> start MT5Adapter (initialize, verify account trade_mode == demo)
  -> start SourceManager/Telegram provider if enabled and credentials present
  -> enable signal processing + DEMO execution pipeline
  -> expose startup summary through /api/v1/status and the Control Center panel
```

Any failing step degrades that component to `error`/`offline` and reports it; the
engine does not crash and does not fall back to REAL.

## 4. Exact implementation changes

### 4.1 `engine/core/config.py`

- Add `JsonFileConfigLayer(ConfigLayer)` reading a JSON file once at startup
  (`get/all` from an in-memory dict, atomic rewrite on `set`).
- Reuse existing `load_json_file` / `save_json_file`.

### 4.2 `engine/main.py`

- New settings in `_register_default_settings()` (all fail-safe defaults):
  - `engine.allow_demo_orders` (bool, `false`)
  - `engine.allow_real_orders` (bool, `false`, `requires_restart=True`)
  - `engine.signal_processing_enabled` (bool, `false`)
  - `mt5.enabled` (bool, `true` in profile, code default `false`)
  - `mt5.terminal_path`, `mt5.login`, `mt5.server` (non-sensitive)
  - `mt5.password` (sensitive, `""`, never written to the profile file)
  - `mt5.symbol_whitelist` (array of strings, default `[]` = deny all in DEMO/REAL)
  - `telegram.enabled` (bool, default `false`)
  - `telegram.session_path` (default `data/telegram/nixo.session`)
  - `telegram.chat_allowlist` (array of ints, default `[]` = deny all)
- Load `data/engine.local.json` as a `JsonFileConfigLayer` before layers are resolved.
- Add `startup_summary() -> dict` with `mode`, `mt5_enabled`, `telegram_enabled`,
  `signal_processing`, `demo_orders`, `real_orders`, `credentials_available`
  (booleans only, no secret values).
- Add `async def start(self, confirmed: bool = False)`:
  - `dry_run` -> current behaviour (FakeAdapter).
  - `demo`/`real` without `confirmed` -> do not start execution; record
    `startup['blocked'] = 'confirmation required'`, keep engine safe.
  - `demo` -> `MT5Adapter(allow_order_send=config['engine.allow_demo_orders'])`.
  - `real` -> require `allow_real_orders` and an explicit `real_confirmed=True`
    argument (separate CLI flag `--confirm-real`), otherwise check-only.
- Wire `SourceManager` with a pipeline handler that honours
  `engine.signal_processing_enabled`; register the Telegram provider only when
  `telegram.enabled` and credentials exist.
- Call `self.limit_manager.check(...)` (or the new guard in 4.5) before execution in
  DEMO/REAL.
- Stop order: sources -> adapter -> supervisor -> bus -> DB (Telegram disconnect first).
- CLI: `--mode dry_run|demo|real`, `--confirm-start`, `--confirm-real`,
  `--profile <path>`. Without `--confirm-start`, demo/real start is refused with a
  printed summary and exit code 0 in safe dry-run.

### 4.3 `engine/adapters/execution/mt5.py`

- Constructor: `MT5Adapter(allow_order_send: bool = False, allowed_symbols: set[str] | None = None)`.
- `order_check`: reject symbols outside `allowed_symbols` in DEMO/REAL when the set is
  non-empty (empty set = refuse execution paths, keep DRY-RUN unchanged).
- Implement `order_send` for DEMO:
  - refuse unless `_allow_order_send` and initialized;
  - `account_info().trade_mode == "demo"` check, else raise `AdapterError("refusing
    order_send: account is not DEMO")`;
  - build `TRADE_ACTION_DEAL` (market) / `TRADE_ACTION_PENDING` (limit/stop) request
    with sl/tp/magic/comment/deviation/filling, call `mt5.order_send`;
  - map `retcode`/`retcode_external`/ticket/price into `OrderResult`; never raise on a
    broker rejection, return `success=False` with the retcode.
- Add `async def reconnect(self) -> bool` (bounded retries, backoff) and make
  `health()` report `RECONNECTING`/`OFFLINE` when `terminal_info()`/`account_info()`
  is unavailable.
- `order_modify` / `order_close` stay disabled in Phase 7 (out of scope, unchanged).

### 4.4 `engine/adapters/sources/telegram/provider.py` (new)

- `TelethonSourceProvider(SourceProvider)`: lazy `import telethon` inside methods only,
  so the module imports without Telethon installed.
- Session file under `data/telegram/`, `api_id`/`api_hash` from `SecretStore`.
- `start()`: connect, verify authorized, subscribe to allowlisted chats; on failure set
  `OFFLINE`, never crash the engine.
- `stream_messages(handler)`: emit `RawMessage` with real message id/date/edit flag;
  filter to `chat_allowlist`.
- Reconnect loop with capped exponential backoff; update `SourceHealth` counters
  (`messages_received/accepted/rejected/expired/duplicate`).
- `test_connection()` returns `{ok, latency_ms, last_error}` with no secrets.

### 4.5 `engine/trading/guard.py` (new, small)

- `ExecutionGuard.evaluate(mode, account, limits, order_set) -> GuardResult`
  centralising: DEMO account check, symbol whitelist, limit checks, REAL confirmation.
- Used by `process_signal` and by tests; keeps `Executor` focused on order mechanics.

### 4.6 `engine/pipeline/execute.py`

- `Executor(..., order_send_enabled: bool = False)`; DEMO/REAL branch calls
  `order_check`, then `order_send` only when enabled, otherwise records a check-only
  result with reason `"order_send disabled by configuration"`.
- Keep DRY-RUN output identical (existing tests must pass unchanged).

### 4.7 `engine/api/status.py`

- Compute `order_send` from the live executor/adapter state instead of hardcoding
  `False`; add `components` (`mt5`, `telegram`, `signal_processing`, `execution`),
  `startup` summary, `real_enabled` (always `false` until separately approved), and
  clear `notes`. No secrets, no config values beyond booleans.

### 4.8 `control_center/nixo_control_center.py`

- Before START, one confirmation dialog: mode, MT5, Telegram, signal processing,
  DEMO orders, REAL off; Cancel aborts the start.
- Write/refresh `data/engine.local.json` from the selected profile (no secrets) before
  launching; pass `--confirm-start`.
- Status panel additions: Mode, MT5, Telegram, Signals, DEMO orders, REAL (always off).
- Keep existing ownership rules: never stop/reuse an external engine; no engine stop on
  window close.

### 4.9 Tests (new, all offline)

- `tests/test_phase7_config.py` - profile layer, fail-safe defaults, secret exclusion.
- `tests/test_startup_confirmation.py` - demo without `--confirm-start` stays safe;
  summary contents; REAL needs explicit confirmation.
- `tests/test_mt5_order_send.py` - fake `MetaTrader5` module: success, retcode mapping,
  REAL-account refusal, symbol whitelist, reconnect transitions, failure injection
  (requote/off-quotes/no-money/disconnect).
- `tests/test_telegram_provider.py` - fake Telethon client: auth failure, message
  mapping, chat filter, reconnect backoff, counters, no secrets in health.
- `tests/test_execution_guard.py` - limits/DEMO/whitelist gate ordering.
- Update `tests/test_api_status.py` for the new status fields (still no order_send in
  DRY-RUN).
- Full `.venv` pytest run must stay green (currently 179 passed). Legacy
  `bridge\.venv` tests and `bridge/signal_bridge.py --self-test` re-run unchanged.

## 5. Verification matrix (mock-based, Phase 7 acceptance)

| Area | Check |
| --- | --- |
| Startup | demo without confirmation refused safely; confirmed start reports mode/components |
| MT5 | fake init/trade_mode=demo connect; REAL account refused for DEMO send |
| Reconnection | adapter and source enter `reconnecting` then `online` on fake recovery |
| Signal ingestion | fixture message flows through SourceManager -> pipeline -> check-only/exec |
| Execution authorization | limit breach, whitelist miss, REAL flag missing => no send |
| Error handling | broker retcodes, Telethon disconnect, missing credentials => degraded, no crash |
| Shutdown | sources disconnect, adapter shutdown, DB closed, no leaked tasks |
| Safety | diagnostics/status redaction still passes; no real network calls in tests |

Not in Phase 7: real MT5 terminal/account connection, real Telethon login, real
order placement, 14-day demo soak. Those need the separate approvals listed in
`docs/PROGRESS_CHECKLIST.md`.

## 6. Decisions requiring owner sign-off before coding

- **D1 - default conflict:** shipped code default stays `dry_run` (safety), while the
  personal DEMO profile lives in `data/engine.local.json` (gitignored). Confirm this
  split instead of changing the shipped default to `demo`.
- **D2 - symbol whitelist:** provide the DEMO symbol list (and suffix handling, e.g.
  `XAUUSD.m`). Empty whitelist means DEMO execution refuses all symbols.
- **D3 - MT5 credentials:** store password only in Windows Credential Manager via
  `SecretStore`; confirm the login/server/terminal path values to use (non-secret).
- **D4 - Telethon:** confirm `api_id`/`api_hash` availability, session location, and
  the chat allowlist. Without them the provider stays disabled, not failing.
- **D5 - limits for soak:** confirm DEMO risk values (`base_risk_pct`, max positions,
  daily loss, drawdown) to use for the test profile.
