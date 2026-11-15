# Nixo Command Center — Phase 0 Migration Plan

**Repo:** `D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package`
**Status:** Draft for approval (Phase 0 gate).
**Rule:** Nothing here is implemented yet. No paths, formats, or secrets move until this plan and `docs/AUDIT.md` are approved.

## 1. Preservation rule (from the brief, section 2)

Until a migration is explicitly approved, do **not** move, rename, or change:
- `Common\Files\NixoBridge\` directory and its children (`inbox/`, `review/`, `bridge_events.csv`)
- `control.json` and `ea_status.json` (the fail-closed control protocol files)
- `config/sources.json`
- The deal export CSV format produced by `reporting/nixo_report.py`
- The `NIXO_SIG_V1` pipe-delimited inbox event format
- `mt5/*.mq5` EA files (untouched unless a change is approved)

The legacy bridge and EA keep working unchanged during Phase 1–4. The new engine runs in parallel in DRY-RUN.

## 2. Target state (end of migration)

| Area | From (legacy) | To (new engine) |
| --- | --- | --- |
| Config | `config/sources.json` (JSON) | Schema-driven settings in SQLite + `config/sources.json` re-exported while legacy bridge exists |
| Secrets | `bridge/.env.local` (plaintext) | Windows Credential Manager via Python `keyring` |
| State | `bridge_state.json` (one JSON file) | SQLite DB with migrations + backup-before-migrate |
| Signals | `.sig` files in `NixoBridge\inbox\` | Engine reads Telegram directly; legacy inbox format still readable for import/reconciliation |
| Control | `control.json` / `ea_status.json` gate | Engine-side DRY-RUN/DEMO/REAL mode + auth; EA conflict guard reads `ea_status.json` |
| Tests | `tests/test_*.py` (pytest) | Expanded pytest suite under `tests/` + `scripts/` CI commands |

## 3. First-run import (one-time, automatic)

On the engine's very first run:
1. Read `config/sources.json` → import each source into the `sources` table (id, name, channel, enabled, allowed_symbols, parser, default symbol, default SL distance, signal validity 180s, priority).
2. Read `bridge_state.json` if present → import processed message ids and last-signal pointers into the dedupe tables so already-seen Telegram message ids are not re-fired.
3. Re-export `config/sources.json` after import so the legacy bridge keeps working.
4. Record the import in `system_events` and `config_versions` tables.

## 4. SQLite schema and migrations

- DB location: app data folder (Windows `%APPDATA%\Nixo` or alongside the app); path configurable in settings.
- Migrations: numbered `.sql` files under `engine/store/migrations/`, applied in a transaction on startup; a `backup before migrate` step copies the existing DB to a timestamped `.bak` in a `backups/` folder.
- Tables (Phase 1): `sources, signals, signal_events, orders, positions_ref, proxies, notifications, ai_calls, system_events, service_status, config_versions, settings_schema, auth_users, auth_sessions, audit_log`.
- Secrets are never stored in SQLite (API keys, Telegram bot token, session file paths are references only; the session file itself is protected by the OS/app-data ACL).

## 5. Coexistence during Phases 1–4

- Legacy bridge (`bridge/signal_bridge.py`) continues to run from `control_center` exactly as today.
- New engine reads Telegram sources independently via its own Telethon session (separate session file, never touches `bridge/nixo_telegram.session`).
- New engine in DRY-RUN parses and validates but never calls `order_send`.
- EA conflict guard (section 5.9 of the brief): engine reads `ea_status.json` and `control.json`; blocks live mode if the EA is also doing signal intake.
- Both can write to the same `Common\Files\NixoBridge\inbox\` only if explicitly configured; v1 engine executes directly through MT5Adapter, bypassing the inbox for new signals. Legacy inbox files remain readable for diagnostics.

## 6. Decommission (post-approval, after Phase 7 soak)

Only after the new engine passes a 14-day demo soak and explicit owner approval:
- Disable legacy bridge signal intake (`control.json master_armed = false`).
- Remove the duplicated Telegram reader path.
- Archive `bridge_state.json` and `signal_bridge.log`.

## 7. Rollback

- Every migration step is preceded by a DB backup.
- Configuration changes are versioned in `config_versions` with validate → version → apply → acknowledge flow; each change can be reverted to the previous version from the dashboard.
- The legacy bridge remains fully functional until decommission is approved.

## 8. Open items requiring owner answers (B7 from Addendum B, asked before Phase 2)

**Status: ANSWERED by owner (2026-11-15). Awaiting explicit Phase 3 approval.**

1. **Default stop distance per symbol:** ATR-based SL, M5 timeframe, period 14, multiplier 1.5. Applied only when an incoming signal has no SL. A valid SL explicitly provided by the signal is always preserved. Position volume is recalculated using the actual SL distance and configured risk. Invalid SL values are rejected; broker stop-level restrictions are respected. Demo and production symbol whitelists are kept separate; no additional symbols enabled automatically; Bitcoin and XAUUSD are NOT treated as interchangeable. Explicit symbol approval required before live execution is ever enabled.
2. **Remote-access tunnel:** Tailscale proposed as the private remote-access option. FastAPI service must NOT be exposed publicly. Authentication mandatory.
3. **TP source policy (B1):** Signal values (entry, SL, TP1-TP3) are used as-is. Missing stop -> default stop (ATR-based above). No TP at all -> fixed reward-to-risk target (default 1:3, editable, ON). Partial TPs kept exactly as provided. filled_fields recorded per signal.
4. **Roulette trigger scope and baseline (B2):** +3% trigger measured on total account profit at signal-receipt time (current equity - baseline equity) / baseline equity. Baseline = equity when engine first started ("epoch"). Owner can reset epoch from dashboard. Roulette steps still independent per Telegram source. Step size, caps and loss behavior per A4 (max 3 steps, max 2.0% risk per order set).
5. **Loss-step behavior and caps:** Win -> +1 step (capped at max step 3); Loss -> -1 step (floored at 1). Max risk per order set 2.0%, cannot exceed account-level limits.
6. **Single owner or multiple users (B4):** Single owner only in v1. Role model kept in schema for future but no multi-user UI shown.
7. **AI keys and automation:** All API keys stored only through Windows Credential Manager / keyring. Never hardcoded or committed. AI features disabled until explicitly configured. Suggest-only by default. No autonomous code changes, trade decisions, or order execution. Explicit human approval required for consequential actions.

**Gate: approval required before Phase 3 (Telegram reader) implementation begins.**
