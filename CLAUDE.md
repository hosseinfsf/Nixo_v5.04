# Nixo — Agent notes

## Product
Demo-first Telegram → MT5 signal copy. Control Center owns master ON/OFF.
Bridge parses Telegram and writes `NIXO_SIG_V1` files. EA places Demo orders
and manages open trades. OFF stops NEW intake only.

## Layout
- `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5` — primary EA
- `bridge/signal_bridge.py` — Telegram/RSS → inbox
- `control_center/` — Tkinter setup + ON/OFF + source manager
- `shared/control_protocol.py` — control.json / ea_status helpers
- `config/sources.json` — Telegram channels
- `memory-bank/` — active context and progress
- `docs/DEMO_SAFE_CHECKLIST.md` — soak-test checklist

## Safety
- EA enforces `ACCOUNT_TRADE_MODE_DEMO` before any external live order.
- Fail closed: missing/malformed control.json or stale ea_status → no NEW.
- Never commit `.env.local`, `*.session`, API hash/tokens.
- Do not hand-edit `.ex5`; compile from `.mq5` only.

## Defaults
- Startup trading mode: EXTERNAL
- Master armed: OFF until Control Center ON
- Per-source enable in sources.json; roulette state keyed by source_id

## Verify
- `pytest` for parsers/protocol
- `py -3 bridge/signal_bridge.py --self-test`
- MQL5 compile only inside MetaEditor (F7)
<!-- cloude-code-toolbox:token-optimization-begin -->

### Token Optimization (Claude Code ToolBox)

_Active level: concise_

- Respond concisely: 1-3 sentences max unless the user asks for detail.
- Never restate the user's question or echo file contents back verbatim.
- When showing code changes, show only modified lines with 2 lines of context.
- Skip meta-commentary ("I'll now...", "Let me...", "Here's what I did...").
- Before reading a file, check `.claude/project-map.md` for structural context.
- If you already read a file this session and it hasn't changed, reference your memory instead of re-reading.
- Do not read files matching `.claudeignore` patterns unless explicitly asked.

<!-- cloude-code-toolbox:token-optimization-end -->
<!-- cloude-code-toolbox:mcp-skills-awareness-begin -->

### MCP & Skills awareness (Claude Code ToolBox)

_Last synced: 2026-11-19T16:50:42.737Z._

- **Full report:** `.claude/cloude-code-toolbox-mcp-skills-awareness.md` in this workspace (auto-overwritten on each scan). Use it as ground truth for configured servers and skill folders.
- **MCP:** For **live tools** in Claude Code, enable the matching server via `/mcp`. Servers are configured in `~/.claude.json` (user) and `.mcp.json` (project).
- **When the user’s task matches a server** (e.g. Confluence work and a **Confluence** / **Atlassian** MCP is listed), **prefer that server id** and plan on tool use—not only file search.
- **Skills:** Folders below contain `SKILL.md`; attach or cite paths in chat when relevant.

#### Workspace MCP

- `d:\AutoTrades\nixo-autoTrades\.mcp.json` _(workspace: nixo-autoTrades)_ — _file missing_

_No active workspace servers in mcp.json._

#### User MCP

- `C:\Users\Behnam\.claude.json` — _servers defined_

| Server id | Kind | Detail |
|-----------|------|--------|
| dart | stdio | dart mcp-server --experimental-mcp-server --force-roots-fallback |

#### Project skills

_None found (or no workspace open)._

#### User skills

- **skill-creator** — `C:\Users\Behnam\.claude\skills\skill-creator` — Create new skills, modify and improve existing skills. Use when users want to create a skill from scratch, edit, or optimize an existing skill.

<!-- cloude-code-toolbox:mcp-skills-awareness-end -->
