# Nixo Engine — Roulette Spec (Phase 4.1)

Source of truth for roulette rules: `mt5/Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5` (EA inputs and logic).
Engine implementation: `engine/trading/roulette.py`, `engine/trading/position_manager.py`, `engine/trading/limits.py`, `engine/trading/reconciliation.py`.

---

## 1. EA Inputs (quoted from `Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5`)

### Multi-Order / Turbo
```
input bool   InpMultiOrderMode  = false;   // Default multi-order state (panel toggle)
input int    InpInitialOrders  = 1;        // Starting orders per signal
input int    InpMaxOrderCount  = 8;        // Max next-batch orders (8 default safety cap)
input bool   InpOrderRoulette  = false;    // Default OFF: each win adds one order; each loss subtracts one (floor 1)
input bool   InpSplitRiskAcrossOrders = true; // Keep total batch risk near one trade's risk
input bool   InpTurboMode      = false;    // Turbo execution mode (panel toggle; staged TP remains active)
```

### Risk Ladder (Roulette)
```
input double InpBaseRisk       = 0.50;     // Base Risk % (Step 1) of current BALANCE
input double InpRouletteStepPct= 0.50;     // Risk % added per step (step2=1.0%, step3=1.5%, ...)
input int    InpMaxStep        = 50;       // Reset step: win here resets ladder to step 1
input double InpMaxRiskPct     = 2.00;     // Configurable cap on roulette risk % (floor = base)
input double InpRouletteTrigger= 3.00;     // Activate after +3% BALANCE vs principal (0 = always on)
input double InpHardStopPct    = 5.0;      // Halt NEW trades at -5% vs principal (open positions keep SL/TP)
input bool   InpRiskRouletteEnabled = true; // Arm risk roulette by default; activates after the +3% trigger
input ENUM_NIXO_RISK_BASE InpRiskBaseMode = NIXO_BASE_BALANCE; // Balance (principal+profit) / Equity / Free Margin
```

### Position sizing
```
input ENUM_NIXO_SIZE_MODE InpPositionSizeMode = NIXO_SIZE_RISK_PERCENT; // Percent risk / fixed money / fixed lot
input double InpFixedRiskMoney = 25.0;     // Fixed loss budget at SL, in account currency
input double InpFixedLot       = 0.20;     // Optional fixed volume per entry/order; roulette requires % or cash risk
```

### Three-Stage R TP + Runner
```
input bool   InpUseMultiTP          = false;   // Manage TP1/TP2/TP3 partial exits and runner
input double InpTPAnchorR           = 3.00;    // TP3 distance in R; panel can adjust
input double InpTP1_R               = 1.00;    // TP1 trigger at 1R; close 50% of initial volume
input double InpTP2_R               = 2.00;    // TP2 trigger at 2R; close 50% of remaining volume
input double InpRunnerTrailATR      = 1.20;    // After TP3, trail the 12.5% runner by ATR; stop never loosens
```

### Stop Loss / Take Profit
```
input int    InpATR_Period     = 14;       // ATR Period
input double InpATR_Mult       = 2.5;      // SL = ATR × Mult
input int    InpMinSL_Points   = 300;      // Minimum SL distance (points)
input double InpTP_RR          = 2.0;      // Default Take Profit Risk:Reward (1:2)
input bool   InpUseBE          = false;    // Break-even enabled
input double InpBE_R           = 1.0;      // Break-even trigger (× risk)
```

---

## 2. Roulette Models

| Model | Value | Meaning |
|-------|-------|---------|
| A_BASE | 0 | No roulette; step = 1 always |
| B_ORDER | 1 | Order Roulette only (changes order count per signal) |
| C_VOLUME | 2 | Volume Roulette only (changes volume multiplier per step) |
| D_COMBINED | 3 | Combined Order + Volume Roulette |

Per-source state is keyed by `source_hash` (engine: `source_id`) + model suffix + live/paper flag.

---

## 3. Volume Roulette (Risk Ladder / Step)

**EA logic** (`ProcessRiskRoulette`, `GetCurrentRiskPct`):

```
if (!g_RiskRouletteEnabled) return;
// Flat zone: |profit| < 0.15 * riskMoney → no step change
bool flat = (riskMoney > 0.0) ? (MathAbs(profit) < 0.15 * riskMoney)
                              : (MathAbs(profit) < 0.01);

if (!flat && profit > 0.0)   // WIN (+1; win at reset step 50 -> step 1)
    g_Step = (g_Step >= g_MaxStep) ? 1 : g_Step + 1;
else if (!flat && profit < 0.0)  // LOSS
    g_Step = MathMax(1, g_Step - 1);

double risk = g_BaseRisk + (g_Step - 1) * InpRouletteStepPct;
double cap = MathMax(InpMaxRiskPct, g_BaseRisk);  // cap, floor = base
return MathMax(g_BaseRisk, MathMin(risk, cap));
```

**Volume multiplier** (applied to base lot):
```
volumeMultiplier = 1.0 + InpSignalVolumeStepFactor * MathMax(0, volumeStep - 1)
```
where `volumeStep` is the current step for the source/model. Default `InpSignalVolumeStepFactor = 1.0`.

**Engine implementation** (`engine/trading/roulette.py`):
- `RouletteManager.volume_multiplier(source_id)` → `1.0 + factor * (step - 1)`
- `RouletteManager.current_risk_pct(source_id)` → `max(base, min(base + (step-1)*step_size, max_risk_pct))`; sizing in `engine/main.py` uses this % of current **balance**, costs inside the cap
- `RouletteManager.on_batch_result(source_id, net_profit, risk_money)` → updates step per win/loss/flat

---

## 4. Order Roulette

**EA logic** (`ProcessOrderRoulette`):

```
if (!g_OrderRouletteEnabled) return;
// Fixed Lot sizing is not allowed with order roulette
if (InpPositionSizeMode == NIXO_SIZE_FIXED_LOT) { disable; return; }

int cap = OrderCountCap();  // InpMaxOrderCount > 0 ? InpMaxOrderCount : INT_MAX
int before = g_OrderCount;
if (profit > 0.0)   // WIN
    g_OrderCount = MathMin(cap, g_OrderCount + 1);
else if (profit < 0.0)  // LOSS
    g_OrderCount = MathMax(1, g_OrderCount - 1);
```

**Per-source model** (`SignalModelOrderStep`):
- model 1 (B_ORDER) or 3 (D_COMBINED): step persists per source, clamped to `[InpSignalInitialOrderCount, InpSignalMaxOrderCount]`
- model 0 or 2: returns 1

**Engine implementation** (`engine/trading/roulette.py`):
- `RouletteManager.order_count(source_id)` → current step for order model

Order roulette increments by 1 on a win and decrements by 1 on a loss (floor 1) in the EA, the signal lab/live paths, and the Python engine. No doubling anywhere.

---

## 5. B2 Roulette Trigger (Account-Wide Activation)

**EA logic** (`UpdateRouletteState`):

```
if (!g_RiskRouletteEnabled || g_Stopped || g_StartEquity <= 0) return;
if (g_Roulette != ROULETTE_OFF) return;

double equity = AccountInfoDouble(ACCOUNT_EQUITY);
double profitPct = (equity - g_StartEquity) / g_StartEquity * 100.0;

if (InpRouletteTrigger <= 0.0 || profitPct >= InpRouletteTrigger)
{
    g_Roulette = ROULETTE_ON;
    g_CycleStartEq = equity;
    g_Step = 1;
}
```

- `g_StartEquity` = equity at engine/EA start ("epoch"/baseline).
- Trigger default: `+3.00%` balance vs principal in both EA (`InpRouletteTrigger`) and engine (`roulette.trigger_pct`). Halt: `-5%` vs principal blocks new trades (`InpHardStopPct` / `roulette.halt_pct`); floating equity counts toward the halt, open positions are not force-closed.
- Owner can reset epoch (baseline) from dashboard → `AccountRouletteTrigger.reset_epoch(equity)`.
- Once activated, stays activated until epoch reset.

**Engine implementation** (`engine/trading/roulette.py`):
- `AccountRouletteTrigger.check_activate(current_equity)` → activates when `gain_pct >= trigger_pct`
- `AccountRouletteTrigger.reset_epoch(equity)` → resets baseline + deactivates

---

## 6. Per-Source State Persistence

EA stores roulette state in MT5 Global Variables keyed by `GVKey("STEP")`, `GVKey("RL")`, etc., plus per-source via `SignalStateStep(sourceHash, suffix, value, cap)`.

Engine stores per-source roulette state in SQLite table `roulette_states` (migration v2), restored via `RouletteManager.restore_from_db()` on restart. In-memory dict acts as cache.

---

## 7. Worked Examples

### Example 1: Volume Roulette, win → step up
Config: `base_risk_pct=0.25`, `max_steps=50`, `volume_step_factor=1.0`, trigger=4.0%, baseline=10000.

| Event | Equity | Gain % | Activated? | Step | Risk % | Volume Multiplier |
|-------|--------|--------|------------|------|--------|-------------------|
| Start | 10000 | 0.0% | No | 1 | 0.25% | 1.0x |
| +4% reached | 10400 | 4.0% | Yes | 1 | 0.25% | 1.0x |
| Batch win | 10500 | 5.0% | Yes | 2 | 0.50% | 2.0x |
| Batch win | 10700 | 7.0% | Yes | 3 | 0.75% | 3.0x |
| Batch loss | 10400 | 4.0% | Yes | 2 | 0.50% | 2.0x |
| Flat (|pnl| < 0.15×risk) | 10450 | 4.5% | Yes | 2 (unchanged) | 0.50% | 2.0x |

### Example 2: Order Roulette, win/loss
Config: `initial_order_count=1`, `max_order_count=8`, model=B_ORDER.

| Event | Step Before | Profit | Step After | Next Batch Orders |
|-------|-------------|--------|------------|-------------------|
| Start | 1 | — | 1 | 1 |
| Win | 1 | +50 | 2 | 2 |
| Win | 2 | +30 | 3 | 3 |
| Loss | 3 | -20 | 2 | 2 |
| Loss | 2 | -10 | 1 | 1 |

### Example 3: TP 1:3 default (no TP in signal)
Signal: `BUY XAUUSD @ 4050`, no SL, no TP.
Config: `default_sl_distance=20`, `tp_ratio=3.0`.

1. SL default: `sl = 4050 - 20 = 4030` (filled_fields: `["sl_default"]`)
2. TP 1:3: `tp = 4050 + 20*3 = 4110` (filled_fields: `["tp_default_1:3"]`)
3. Resulting sub-order: `SL=4030`, `TP=4110`, broker-side protection on every sub-order.

### Example 4: count > TP levels reuses last TP
Signal: `BUY XAUUSD @ 4050 SL:4040 TP1:4060` (only 1 TP). `count=5`, `reuse_last_tp=true`.

| Sub-order | TP | Comment |
|-----------|----|---------|
| 1 | 4060 | `NX|<alias>|<sig8>|1` |
| 2 | 4060 | `NX|<alias>|<sig8>|2` |
| 3 | 4060 | `NX|<alias>|<sig8>|3` |
| 4 | 4060 | `NX|<alias>|<sig8>|4` |
| 5 | 4060 | `NX|<alias>|<sig8>|5` |

No TP levels are invented; the last TP is reused for all extra sub-orders.

---

## 8. Break-Even (BE)

**EA input**: `InpUseBE = false`, `InpBE_R = 1.0` (trigger at 1× risk).

**Engine implementation** (`engine/trading/position_manager.py::apply_break_even`):
- Moves SL to entry once price has moved favorably by `be_trigger_pips`.
- Only tightens (never loosens).
- Respects broker `stops_level`: new SL must be at least `stops_level * point` away from current market price.
  - BUY: `SL <= current_price - stops_level * point`
  - SELL: `SL >= current_price + stops_level * point`
- If the target SL would violate stops_level, the modification is skipped (no tightening yet).

---

## 9. ATR Trailing

**EA input**: `InpRunnerTrailATR = 1.20`, `InpATR_Period = 14`, `InpATR_Mult = 2.5`.

**Engine implementation** (`engine/trading/position_manager.py::apply_atr_trailing`):
- Trails at `current_price - atr * trail_multiplier` (BUY) or `current_price + atr * trail_multiplier` (SELL).
- Stop never loosens (only tightens).
- Respects broker `stops_level`: candidate SL clamped to minimum distance from current price.
- `lock_in_pips`: only trails once price has moved favorably by this many pips.

---

## 10. Limits (daily boundary + drawdown baseline)

### Daily boundary
- Limits use broker-time day boundary (UTC midnight in engine; broker time in EA).
- Daily loss: `max_daily_loss_pct` = today's realized loss as % of equity.
- Daily trades: `max_trades_per_day` counts trades from trade_history since day start.
- Engine computes `_today_start_unix()` as UTC midnight (approximates broker time; configure `broker_time_offset` if needed).

### Drawdown baseline
- `max_drawdown_pct`: peak-to-trough equity drawdown %.
- Baseline = `equity_peak` tracked in memory (updated when equity exceeds previous peak).
- Drawdown = `(peak - current_equity) / peak * 100.0`.
- Not persisted across restart (recomputed from equity history; conservative default).

### Other limits
| Limit | EA equivalent | Engine default |
|-------|--------------|----------------|
| max_positions | `MaxOpenAllowed()` | 50 |
| max_open_risk_pct | `InpMaxRiskPct` (0.50%) | 5.0% |
| max_daily_loss_pct | `InpDailyMaxLossPct` (1.00%) | 3.0% |
| max_trades_per_day | `InpScalpMaxTradesDay` | 100 |
| max_exposure_per_symbol_pct | — | 20.0% |
| max_total_exposure_pct | — | 100.0% |

---

## 11. Deviations from EA

| # | EA behavior | Engine behavior | Reason |
|---|-------------|-----------------|--------|
| 1 | Order roulette win: `step = min(cap, step + 1)` | Same (+1/-1, floor 1) | Aligned |
| 2 | `InpRouletteTrigger` default = 3.00% | Engine default = 3.0% | Aligned |
| 3 | `InpMaxStep` default = 50 (reset step) | Engine default = 50 | Aligned |
| 4 | `InpBaseRisk` default = 0.50%, step +0.50%, cap 2.00% | Same defaults | Aligned |
| 5 | `InpMaxOrderCount` default = 8 | Engine default = 8 | Same |
| 6 | Roulette state in MT5 Global Variables | Roulette state in SQLite `roulette_states` | Engine persistence |
| 7 | Flat zone: `\|profit\| < 0.15 * riskMoney` | Same flat zone | Matches EA |
| 8 | `count > TP levels` → not explicitly specified in EA | Reuses last TP (`reuse_last_tp=true`) | Safest default; no invented TPs |
| 9 | `InpSplitRiskAcrossOrders = true` keeps batch risk near one trade | Engine applies full risk per sub-order (volume split) | Configurable via `split_risk_across_orders` |

---

## 12. Configuration Reference (`engine/trading/roulette.py`)

```python
RouletteConfig(
    enabled=False,           # Master switch
    model="volume",          # "volume" (risk ladder), "order", "combined", "off"
    base_risk_pct=0.5,       # % risk at step 1, of current balance
    step_size_pct=0.5,       # added risk % per step
    max_steps=50,            # reset step (win here -> step 1)
    reset_after_steps=50,
    max_risk_pct=2.0,        # configurable cap on risk % (floor = base)
    volume_step_factor=1.0,  # scales volume_multiplier only
    split_risk_across_orders=True,
    initial_order_count=1,   # Starting order count
    max_order_count=8,       # Cap on order count
)

AccountRouletteTrigger(
    baseline_equity=0.0,     # PRINCIPAL balance (config roulette.principal_balance or first balance)
    trigger_pct=3.0,         # Activation threshold (+3% balance vs principal)
    halt_pct=5.0,            # Halt new trades at -5% vs principal
    activated=False,         # Whether roulette is active
)
```

---

## 13. Safety Rules

- **No order_send**: All roulette/limit/position logic runs in DRY-RUN. `order_send` is disabled until demo-acceptance gate approval.
- **No real Telegram**: No live network polling.
- **EA conflict guard**: Blocked if `ea_status.json` shows `signal_intake=true`, `trade_mode=EXTERNAL`, `mode=external`, `system_enabled=true`, or same magic + active state.
- **Magic number**: Every sub-order tagged with `base_magic + source_index` (source_index derived from `source_id` hash).
- **Comment format**: `NX|<alias_trunc8>|<sig8>|<n>` (max 31 chars).
- **Broker-side SL/TP**: Every sub-order carries its own SL and TP so broker-side protection survives engine crash.
