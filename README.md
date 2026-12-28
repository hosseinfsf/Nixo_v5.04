# Nixo Control Center â€” Telegram to MT5 Signal Bridge

Professional auto-trading signal pipeline: Telegram channels â†’ Python bridge â†’ MT5 Common Files inbox â†’ Nixo EA. **Demo account only. No real-money trading.**

---

## Table of Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Safety & Demo-Only Guarantees](#safety--demo-only-guarantees)
4. [Prerequisites](#prerequisites)
5. [Installation](#installation)
6. [Configuration](#configuration)
7. [Running the System](#running-the-system)
8. [Telegram Bridge](#telegram-bridge)
9. [Control Center UI](#control-center-ui)
10. [MT5 EA Integration](#mt5-ea-integration)
11. [Security & Secrets](#security--secrets)
12. [Troubleshooting](#troubleshooting)
13. [License / Disclaimer](#license--disclaimer)

---

## Overview

Nixo Control Center is a local, demo-only signal-intake system that reads Telegram channels (and optional RSS/Atom feeds), parses trading signals, and queues them as atomic event files into the MT5 Common Files folder for the Nixo EA to consume.

**Key design principles:**

* **Fail-closed.** New signal intake is disabled unless the master control is armed, the EA heartbeat is fresh, and the EA confirms a Demo account.
* **Demo-only.** The system refuses to arm on any non-Demo account. Existing positions, pending orders, SL/TP, and EA trade management are never touched by the bridge.
* **Parse-only bridge.** The bridge never places trades. It validates signal geometry (SL/TP directional consistency) and writes `.sig` event files. MT5/Nixo decides paper vs. live behavior.
* **Atomic writes.** All control state and signal events are written via temp-file + `os.replace` to avoid corruption.

---

## Architecture

```
â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚  Nixo Control Center (Tkinter)                              â”‚
â”‚  - Master ON/OFF toggle                                     â”‚
â”‚  - Telegram source manager (add/edit/enable/disable)        â”‚
â”‚  - Status cards: MT5, Telegram Bridge, Nixo EA              â”‚
â”‚  - Writes control.json (bridge/.venv python)                â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
               â”‚ writes control.json
               â–¼
â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚  MT5 Common\Files\NixoBridge\                               â”‚
â”‚  - control.json      (master_armed, sources, updated_unix) â”‚
â”‚  - ea_status.json    (EA heartbeat, trade_mode, demo flag)  â”‚
â”‚  - inbox/*.sig       (atomic signal events)                 â”‚
â”‚  - review/           (screenshot manual review)             â”‚
â”‚  - bridge_events.csv (append-only event log)                â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
               â”‚ reads
               â–¼
â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚  Nixo Signal Bridge (Telethon + RSS/Atom)                   â”‚
â”‚  - Reads enabled Telegram channels & RSS feeds              â”‚
â”‚  - Parses BUY/SELL signals with SL/TP/Entry                 â”‚
â”‚  - Validates directional geometry                           â”‚
â”‚  - Writes .sig events to inbox/                             â”‚
â”‚  - Never places trades                                      â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”¬â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
               â”‚ reads Telegram / RSS
               â–¼
â”Œâ”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”
â”‚  Telegram / RSS sources                                     â”‚
â””â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”˜
```

### Components

| Component | Path | Responsibility |
|-----------|------|----------------|
| Control Center | `control_center/nixo_control_center.py` | Tkinter UI, master toggle, source manager |
| Control Protocol (shared) | `shared/control_protocol.py` | Fail-closed gate: `allow_new_intake()`, `read_control()`, `write_control()` |
| Signal Bridge | `bridge/signal_bridge.py` | Telegram + RSS reader, signal parser, event writer |
| Bridge Protocol (legacy) | `bridge/control_protocol.py` | Older control.json schema (being unified) |
| Config | `config/sources.json` | Enabled Telegram/RSS sources |
| MT5 EA | `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5` | Consumes `.sig` inbox files, manages trades (Demo only) |

---

## Safety & Demo-Only Guarantees

The system enforces multiple hard gates before any new signal is accepted:

1. **Master armed.** `control.json` must have `master_armed = true` (set via Control Center "TURN SYSTEM ON").
2. **Fresh EA heartbeat.** `ea_status.json` must be newer than 15 seconds.
3. **Demo account.** `ea_status.json` `trade_mode` must be `DEMO`. Any non-Demo value blocks intake permanently.
4. **Signal Lab enabled.** The EA must have `signal_lab_enabled = true`.
5. **Parse-only.** The bridge validates geometry but never executes orders. MT5/Nixo decides paper vs. live.
6. **OFF stops intake.** Turning the system OFF stops new signal intake only; existing positions, pending orders, SL/TP, and EA trade management are left untouched.

---

## Prerequisites

* Windows 10/11
* Python 3.10+ (tested with Python 3.14.0)
* MetaTrader 5 with the Nixo EA attached to a **Demo** account
* Telegram API ID & Hash (for Telegram sources) â€” obtain from https://my.telegram.org
* Telethon (`bridge/requirements.txt`)

---

## Installation

### 1. Clone / open the project

```powershell
cd D:\Android\MT5\mana_ai_trader_stage2\Nixo_v5.04_TradingModes_AdvancedAnalytics\Nixo_v5.03_Telegram_DualRoulette_Package
```

### 2. Run setup (creates the bridge virtualenv)

```powershell
.\setup_bridge.bat
```

This:
* Creates `bridge\.venv` if missing
* Upgrades pip
* Installs `Telethon>=1.45,<2.0`
* Copies `bridge\.env.local.example` â†’ `bridge\.env.local` (if missing)

### 3. Configure Telegram credentials

Open `bridge\.env.local` and fill in:

```
TELEGRAM_API_ID=your_api_id
TELEGRAM_API_HASH=your_api_hash
MT5_COMMON_FILES=   # optional; auto-detected on Windows if left blank
```

> **Never commit `.env.local`, `nixo_telegram.session`, or `bridge_state.json` to version control.** See [Security & Secrets](#security--secrets).

### 4. Launch the Control Center

```powershell
.\run_control_center.bat
```

This verifies the venv exists (runs setup if missing), then starts `control_center/nixo_control_center.py`.

### 5. (Optional, Phase 5) Run Engine read-only API/UI (DRY-RUN)

```powershell
.\run_engine_api.bat
```

Starts the local engine API + read-only dashboard on `http://127.0.0.1:8765` (localhost only, `order_send` disabled, DRY-RUN). Authenticate in the UI with your API bearer token. Do not expose this server publicly.

**From Control Center (native Engine panel, no WebView):**
- **START ENGINE / STOP ENGINE / RESTART ENGINE** manage a local managed subprocess (`.venv\Scripts\python.exe -m engine.main --serve`, 127.0.0.1:8765).
- Shows **Engine** state (Running/Stopped/Error), **API Health**, **DRY-RUN** status, **API Port**, and **Last Error**.
- Prevents duplicate starts (health/port checks) and refuses to stop/restart an engine/API not started by this Control Center instance.
- **OPEN ENGINE DASHBOARD** opens `/ui` only when API is healthy; otherwise shows a clear error.
- **EXPORT DIAGNOSTICS** saves a redacted, read-only diagnostics JSON locally (no secrets, no `order_send`, no trading actions).
- **TOGGLE AUTOSTART** enables/disables user-level autostart (HKCU Run, reversible, no admin).
- **AI CENTER (Suggest-only)** panel (read-only, local): shows enabled/disabled + `suggest_only` status, safety notice (no real LLM/network calls, no MT5/Telethon, no trading/orders), and lets you enter an in-memory API token to **REFRESH AI STATUS/HISTORY** and **GENERATE LOCAL SUGGESTION** via existing local API endpoints only (`/api/v1/ai/status`, `/api/v1/ai/suggest`, `/api/v1/ai/calls`). AI remains disabled by default and executes no trading actions.
- Control Center does **not** stop the engine on close by default. Bridge/EA controls remain unchanged.

---

## Configuration

### `config/sources.json`

Defines enabled signal sources. Example:

```json
{
  "sources": [
    {
      "id": "prime_fx_accadmy97",
      "name": "prime_fx_accadmy97",
      "source_type": "telegram",
      "enabled": true,
      "parser": "standard",
      "allowed_symbols": ["XAUUSD"],
      "assume_single_symbol": false,
      "channel": "prime_fx_accadmy97"
    },
    {
      "id": "LFT_Journals",
      "name": "LFT_Journals",
      "source_type": "telegram",
      "enabled": true,
      "parser": "standard",
      "allowed_symbols": ["XAUUSD"],
      "assume_single_symbol": false,
      "channel": "LFT_Journals"
    }
  ]
}
```

| Field | Description |
|-------|-------------|
| `id` | Unique source identifier |
| `name` | Display name in the Control Center |
| `source_type` | `telegram` or `rss` |
| `enabled` | Whether the bridge polls this source |
| `parser` | Signal parser to use (`standard`) |
| `allowed_symbols` | Symbols this source may signal (empty = all parsed) |
| `assume_single_symbol` | If true and one allowed symbol, omit ticker from messages |
| `channel` | Telegram username (without `@`) or numeric channel ID |

Manage sources via the Control Center â†’ **MANAGE TELEGRAM SOURCES** (add, edit, enable/disable, remove).

---

## Running the System

1. Open MT5 and attach the Nixo EA to a **Demo** chart.
2. Ensure the EA sends a fresh heartbeat to `Common\Files\NixoBridge\ea_status.json`.
3. Run `.\run_control_center.bat`.
4. In the Control Center, verify:
   * **MT5 / ACCOUNT** shows DEMO and is fresh
   * **TELEGRAM BRIDGE** shows Running (started automatically when you turn the system on)
   * **NIXO EA** shows the EA version and mode
5. Click **TURN SYSTEM ON** to arm signal intake.
6. The bridge starts automatically and begins parsing new Telegram messages.

### Starting the bridge standalone

```powershell
cd bridge
.\start_bridge.bat
```

### Running the self-test

Validates signal parsing (BUY/SELL, MARKET/LIMIT/STOP, SL/TP, GOLD alias, BE/CLOSE/CANCEL follow-ups, RSS parsing):

```powershell
cd bridge
.\self_test.bat
```

Expected output: `PASS: signal templates, GOLD alias, BE/SL/TP/CLOSE/CANCEL, RSS parser and RSS-to-signal tests`

---

## Telegram Bridge

The bridge (`bridge/signal_bridge.py`) uses Telethon to listen to configured Telegram channels. It:

* Joins/listens only to channels the signed-in Telegram account can access
* Parses `NEW` signals and `EDIT`/`CLOSE`/`CANCEL`/`BE` follow-ups
* Rejects ambiguous messages (mixed BUY+SELL, missing SL/TP, impossible geometry)
* Writes atomic `.sig` event files to `Common\Files\NixoBridge\inbox\`
* Skips screenshots (saved to `review/` for manual review â€” no auto-trade from images)
* Baselines RSS feeds on first start (no backfill of old entries)

### Supported signal formats

```
BUY XAUUSD NOW
SL: 4040
TP1: 4060
TP2: 4070
TP3: 4080

SELL GOLD LIMIT
ENTRY: 4050-4052
SL: 4060
TP: 4040

BUY XAUUSD @ 4060
SL 4050
TP1 4070

SELL XAUUSD NOW
SL 4070
TP1 4050 TP2 4040
```

Follow-up commands (applied to the most recent active signal from the same source):
* `SL TO BE` / `SL TO BREAKEVEN` / `SL TO ENTRY`
* `SL: 4052 TP1: 4070 TP2: 4080`
* `CLOSE TRADE` / `CLOSE ALL` / `CLOSE NOW`
* `CANCEL SIGNAL` / `DELETE PENDING`

---

## Control Center UI

| Section | Purpose |
|---------|---------|
| **SYSTEM ON/OFF** | Master toggle (Demo-gated; requires fresh EA heartbeat) |
| **MT5 / ACCOUNT** | Demo/Real status, freshness |
| **TELEGRAM BRIDGE** | Running/Stopped status |
| **NIXO EA** | Version, trading mode, execution (LIVE/PAPER) |
| **MANAGE TELEGRAM SOURCES** | Add/edit/enable/disable/remove Telegram channels |
| **OPEN COMMON FILES** | Opens `Common\Files\NixoBridge\` in Explorer |

The UI refreshes every 2 seconds. Closing the window disarms the system and terminates the bridge process.

---

## MT5 EA Integration

The Nixo EA (`mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5`) consumes `.sig` event files from the inbox. Expected EA behavior:

* Writes `ea_status.json` heartbeat (unix timestamp, `trade_mode`, `demo_account`, `signal_lab_enabled`, `system_enabled`)
* Reads `.sig` files from `inbox/`
* Applies paper vs. live logic per its internal settings
* Never lets the bridge modify existing positions, pending orders, SL/TP

The EA file is large (~345 KB) and is not compiled in this repository. Compile it in MetaEditor before use.

---

## Security & Secrets

The following must **never** be committed, shared, or exposed:

| File | Why |
|------|-----|
| `bridge\.env.local` | Contains `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` |
| `bridge\nixo_telegram.session` | Telethon session (Telegram login state) |
| `bridge\bridge_state.json` | Signal state / history (do not delete or reset) |

`.env.local` is already gitignored. The `.env.local.example` file has empty credentials and is safe to share.

---

## Troubleshooting

| Problem | Likely cause | Fix |
|---------|--------------|-----|
| `py -3` not found / `pythoncore-3.14-64\python.exe` missing | Broken Python launcher (`py`) | Batch files now use `python` or `bridge\.venv\Scripts\python.exe` directly |
| Telegram connection timeout | No internet / Telegram blocked | Check network; bridge falls back to RSS-only if credentials missing |
| Bridge doesn't start | `.env.local` credentials empty | Fill `TELEGRAM_API_ID` / `TELEGRAM_API_HASH` in `bridge\.env.local` |
| SYSTEM BLOCKED | EA heartbeat stale / not Demo / Signal Lab disabled | Attach EA to Demo chart, enable Signal Lab, ensure fresh heartbeat |
| Control Center won't open | Tkinter missing / venv missing | Run `.\setup_bridge.bat` first, ensure Python includes Tkinter |
| Signals not queued | Master not armed / gate closed | Click TURN SYSTEM ON; verify EA heartbeat is fresh |

---

## License / Disclaimer

This software is for **educational and demo-account use only**. It does not place trades, does not guarantee profits, and is not financial advice. Trading financial instruments involves substantial risk of loss. The authors are not responsible for any losses incurred.

Use only on Demo accounts. Do not connect to real-money accounts.

---

*Built with Python 3.14, Telethon, Tkinter, and MetaTrader 5.*

---

## Support this project

This project is free. If it helped you, you can support it by donating USDT on TRON (TRC20):

- **USDT (TRC20):** `TUnJwizjDDfsFZcsjfHXedQDoVnhrJyHWU`

> ⚠️ Send only USDT-TRC20 on the TRON network to this address. Sending other tokens or using another network may result in permanent loss of funds.

- **USDT (BEP20):** `0xfaD4c5F7751e404B395C92221305Df1CF794D370` (BNB Smart Chain only)

Contact / more tools: https://t.me/Nixo_Autotrade

A commercial, supported edition (**TG Vision MT5 Pro**) is available via https://t.me/Nixo_Autotrade.

## حمایت از پروژه

این پروژه رایگان است. اگر برایتان مفید بوده، می‌توانید با اهدای USDT روی شبکه ترون (TRC20) از آن حمایت کنید:

- **USDT (TRC20):** `TUnJwizjDDfsFZcsjfHXedQDoVnhrJyHWU`

> ⚠️ به این آدرس فقط USDT روی شبکه TRON (TRC20) ارسال کنید؛ ارسال توکن یا شبکه دیگر ممکن است باعث از دست رفتن دارایی شود.

- **USDT (BEP20):** `0xfaD4c5F7751e404B395C92221305Df1CF794D370` (فقط روی شبکه BNB Smart Chain)

ارتباط و ابزارهای بیشتر: https://t.me/Nixo_Autotrade

نسخه تجاری با پشتیبانی (**TG Vision MT5 Pro**) از طریق https://t.me/Nixo_Autotrade در دسترس است.
