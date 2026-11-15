# Nixo Command Center — Phase 3 Design: Telegram Reader

**Status:** Design document only. **NO implementation started.**
**Checkpoint:** `d33f5e9` (Phase 1 + Phase 2 DRY-RUN milestone).
**Approval required:** Before any real Telegram connectivity or live execution.

## 1. Scope and constraints (owner-mandated)

| Constraint | Value |
| --- | --- |
| Mocked Telegram sessions ONLY | No real Telegram login, no live network polling |
| No real MT5 orders | DRY-RUN continues; MT5Adapter.order_send disabled |
| No changes to existing EA or legacy Bridge | `mt5/*.mq5`, `bridge/`, `NixoBridge/`, `config/sources.json` untouched |
| Preserve all safety gates | DRY-RUN default, no order_send, auth mandatory, secrets in keyring |
| Approval gate | Real Telegram connectivity and live execution require separate owner approval |

## 2. Telegram reader architecture

### 2.1 Component placement
`engine/sources/telegram/` — new package under `engine/adapters/sources/` implementing the `SourceProvider` interface (Addendum A2). The pipeline never imports Telethon directly.

### 2.2 Interface contract (SourceProvider)

```python
class SourceProvider(ABC):
    name: str
    state: ServiceState  # starting/online/degraded/reconnecting/offline/error/stopped

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def health(self) -> ServiceState: ...
    async def test_connection(self) -> dict: ...  # returns latency, last error
    async def stream_messages(self, handler: Callable[[RawMessage], Any]) -> None: ...
```

### 2.3 RawMessage model
```python
@dataclass
class RawMessage:
    source_id: str
    external_message_id: str  # Telegram message id
    text: str
    received_at: int  # unix UTC from message date
    edit_date: Optional[int]
    is_forward: bool
    is_reply: bool
    sender_id: Optional[int]
    chat_id: int
    has_media: bool
```

### 2.4 Per-source settings (stored in SQLite `sources` table)
- `id`, `name`, `identifier` (channel username or numeric id), `enabled`
- `allowed_symbols`, `default_symbol`, `default_sl_distance`
- `signal_validity_seconds` (default 180, per channel — B3)
- `parser` (standard)
- `priority`
- `ignore_forwarded` (bool)
- `default_sl_distance` (ATR-based: M5, period 14, multiplier 1.5 — applied only when signal has no SL)

### 2.5 Authentication / session
- Login flow: API id/hash, phone, code, optional 2FA (UI-driven, Phase 5+)
- Session file stored in app data folder, treated as a secret (OS ACL protected)
- **Phase 3 mock:** session file is a mock fixture; no real Telethon connection

### 2.6 Multiple sources
- One Telethon client instance, many channels (legacy pattern preserved)
- Each `source_id` tracked separately for dedupe, state, counters

## 3. Mock session design (Phase 3 initial)

### 3.1 MockTelegramSourceProvider
Implements `SourceProvider` using an in-memory queue of canned `RawMessage` objects. No network, no Telethon.

### 3.2 Mock fixtures (recorded signals)
JSON files under `tests/fixtures/telegram/` representing:
- Valid BUY signal with SL + 3 TP
- Valid SELL signal with SL + 1 TP
- Signal missing SL (should use default stop)
- Report/recap post ("TP1 hit", "+80 pips", Persian equivalents) → REPORT
- Reply → REPLY
- Forwarded message → FORWARD
- Repost within window → REPOST
- Stale message (> validity seconds) → STALE
- Edit with unchanged levels → EDIT (ignored)
- Edit of old untraded message → EDIT (ignored)
- Mixed direction (BUY+SELL) → rejected
- Invalid geometry (SL above entry for BUY) → rejected

### 3.3 Mock behavior
- `stream_messages()` emits each fixture once, then stops
- `test_connection()` returns deterministic latency + success
- No reconnect logic exercised in mock (tested separately via FakeAdapter-style failure injection in Phase 3+)

## 4. Message parsing and editing behavior

### 4.1 Classification (deterministic, unit-tested, ported from bridge)
Order of evaluation:
1. `is_forward` → FORWARD (never opens orders)
2. `is_reply` → REPLY (never opens orders; restating direction → ignored)
3. Age > `signal_validity_seconds` → STALE
4. Report/recap patterns (EN: "TP1 hit", "+80 pips", "running"; FA: equivalents) → REPORT
5. `is_edit` with unchanged levels → EDIT (ignored)
6. `is_edit` of old untraded message → EDIT (ignored)
7. Repost within dedupe window → REPOST (ignored)
8. Otherwise → SIGNAL candidate → parser

### 4.2 Parser (EN + FA)
- Side: BUY/LONG, SELL/SHORT; mixed direction → rejected
- Symbol: aliases (GOLD → XAUUSD), allowed_symbols whitelist
- Entry, SL, TP1-3, order kind (MARKET/LIMIT/STOP)
- Missing SL → default stop distance (ATR-based, per source); entry needed to compute price
- Missing TP → rejected (B1: no auto-invented TPs unless owner enables)
- `filled_fields` recorded: which fields were explicitly provided vs defaulted
- Geometry validation: SL/TP on correct side, TP order ascending/descending
- A message that looks like a signal but fails parsing → shown in UI with reason

### 4.3 Edit handling
- Edit with unchanged levels → ignored (no re-fire)
- Edit of old untraded message → ignored
- Edit with changed SL/TP → treated as UPDATE to existing signal; re-validated; re-sized

## 5. Signal expiration and deduplication rules

### 5.1 Expiration (B3: per-channel validity, default 180s)
- `received_at` from Telegram message date (UTC)
- Signal expired if `now - received_at > signal_validity_seconds`
- Expired signals never replayed (even after reconnect)

### 5.2 Deduplication (persisted, survives restarts)
- Key: `source_id + external_message_id` (Telegram message id)
- Stored in SQLite `signal_events` table
- Same signal delivered twice (reconnect/edit/repost) → second delivery ignored
- Same signal from two sources → each source tracked independently (per-source dedupe)
- Optional cross-source repost window (configurable)

## 6. Reconnect and session recovery behavior

### 6.1 Design (not implemented in Phase 3 mock; specified for Phase 3+ real implementation)
- Auto-reconnect with exponential backoff + jitter
- Watchdog: no updates + failed ping → reconnect
- Never an infinite hot loop
- Health states distinguish: network / connected / authenticated
- Session revoked or flood-wait → clear state, alert, no hot loop

### 6.2 Startup boundary
- On start, mark recent message history as seen (no backfill of old messages)
- Failed baseline remains pending; never turns into backfill on next retry

## 7. Channel-specific signal validity configuration

- `signal_validity_seconds` stored per source in `sources` table (default 180)
- Editable in dashboard (Risk & Money / Sources page)
- Validated: positive integer; min/max clamps
- Shown in UI Parse Tester and Signals feed

## 8. Audit logging and error recovery plan

### 8.1 Audit log (`engine/audit.py` + `audit_log` table)
Every sensitive action logged with actor, action, target, details:
- Source enabled/disabled
- Source added/removed
- Signal received / classified / rejected / executed
- Default stop applied (with distance used)
- Configuration change (validate → version → apply → acknowledge)
- Mock session start/stop

### 8.2 Error recovery
- Mock provider failure → error state, alert, no hot loop
- Parse failure → signal recorded with reason, shown in UI, no order
- Validation failure → rejected with reason
- Dedupe hit → recorded as duplicate, not re-fired
- All errors routed through `system_events` table + WebSocket stream

## 9. Files to create (Phase 3, when approved)

```
engine/adapters/sources/__init__.py
engine/adapters/sources/base.py          # SourceProvider interface
engine/adapters/sources/telegram/__init__.py
engine/adapters/sources/telegram/provider.py   # Telethon provider (real, gated behind flag)
engine/adapters/sources/mock.py          # MockTelegramSourceProvider (Phase 3)
engine/adapters/sources/manager.py       # Source manager (start/stop/health per source)
tests/fixtures/telegram/*.json           # Recorded signal fixtures
tests/test_telegram_mock.py              # Mock provider tests
tests/test_classify_extended.py          # Extended classifier cases (FA, repost, stale, edits)
tests/test_parse_extended.py             # Extended parser cases (default SL, filled_fields)
```

## 10. Tests to run (Phase 3, when approved)

| Test | Command | Expected |
| --- | --- | --- |
| Mock provider emits fixtures | `pytest tests/test_telegram_mock.py --asyncio-mode=auto` | All fixtures classified correctly |
| Classifier extended | `pytest tests/test_classify_extended.py` | Reports/replies/forwards/reposts/stale/edits/Persian |
| Parser extended | `pytest tests/test_parse_extended.py` | Default SL, filled_fields, geometry, EN/FA |
| Expiry + dedupe | `pytest tests/test_expiry_dedupe.py` | Expired not replayed; duplicates ignored across restart |
| Regression (Phase 1+2) | `pytest tests/ --asyncio-mode=auto` | 64+ tests still pass |
| Legacy bridge | `bridge\.venv\Scripts\python.exe -m pytest tests/test_signal_bridge.py tests/test_control_protocol.py` | 19 passed |

## 11. Unresolved approvals (must be answered before Phase 3 implementation)

| Item | Decision needed |
| --- | --- |
| Enable real Telethon provider flag | Owner must explicitly approve before `provider.py` is wired to network |
| Real Telegram login credentials | Stored in keyring only; never committed |
| Default SL ATR parameters (M5, 14, 1.5) | Proposed above; owner to confirm or adjust |
| Symbol whitelist (demo vs production) | Owner to provide explicit list before live execution |

## 12. Safety gates preserved (all from Batch 1)

- DRY-RUN default; `order_send` disabled in MT5Adapter
- No secrets in code, logs, or tests
- Legacy bridge and EA untouched
- Auth mandatory (header token, never in URL)
- Local bind only; no public exposure of FastAPI
- EA conflict guard reads `ea_status.json`

**Approval requested:** Approve this Phase 3 design and the B7 configuration decisions before implementation begins. Real Telegram connectivity requires a separate, explicit approval later.
