"""Roulette (risk ladder) per Telegram source with account-wide trigger.

Clarified rules (aligned with the EA, mt5/Nixo_v5.04 / Nixo_v7.1):
- Base risk 0.5% of the CURRENT BALANCE (principal + accumulated realized
  profit), step size 0.5%: step 1 = 0.5%, step 2 = 1.0%, step 3 = 1.5%, ...
  i.e. risk_pct(step) = base_risk_pct + (step - 1) * step_size_pct,
  floored at the base and capped at max_risk_pct (configurable cap).
  Each stop therefore risks exactly the current step amount (costs
  included; see engine/pipeline/risk.py).
- The ladder only activates after the balance is +3% vs principal
  (trigger_pct, configurable; 0 = active immediately). Before that,
  every trade risks the base percent.
- Win (net profit beyond the flat zone) -> +1 step. Loss -> -1 step,
  floor step 1 (= base risk). No doubling.
- Reset: a win at step == reset_after_steps (default 50) resets the
  ladder to step 1 instead of climbing further.
- Halt: no NEW trades while min(balance, equity) is -5% vs principal
  (halt_pct, configurable; 0 = off). Existing positions keep their
  broker-side SL/TP; the halt only blocks new entries.
- Flat zone: |net profit| < 0.15 * risk_money -> no step change
  (matches the EA).

Principal is the balance captured at epoch start (engine start, owner
reset, or roulette.principal_balance in config). Steps are independent
per source (source_id) and persisted per source; the account trigger
(+3% / -5%) is account-wide.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from engine.core.clock import now_unix
from engine.core.errors import ValidationError
from engine.store.db import Database, Repositories

log = logging.getLogger("nixo.engine.trading.roulette")


@dataclass
class RouletteState:
    source_id: str
    model: str  # "volume", "order", "combined", "off"
    step: int = 1
    max_step: int = 50
    activated: bool = False
    last_updated: int = field(default_factory=lambda: __import__('time').time_ns() // 1_000_000_000)

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "model": self.model,
            "step": self.step,
            "max_step": self.max_step,
            "activated": self.activated,
            "last_updated": self.last_updated,
        }


@dataclass
class RouletteConfig:
    enabled: bool = False
    model: str = "volume"  # "volume" (risk ladder), "order", "combined", "off"
    base_risk_pct: float = 0.5  # step 1 risk, % of current balance
    step_size_pct: float = 0.5  # added risk % per step above step 1
    max_steps: int = 50  # legacy alias of reset_after_steps when smaller
    reset_after_steps: int = 50  # win at this step resets to step 1
    max_risk_pct: float = 2.0  # configurable cap on ladder risk % (floor = base)
    volume_step_factor: float = 1.0  # scales volume_multiplier only, not risk %
    split_risk_across_orders: bool = True  # total batch risk = step amount
    initial_order_count: int = 1
    max_order_count: int = 8

    def reset_step(self) -> int:
        """Step at which a win resets the ladder to 1 (>= 1)."""
        steps = [s for s in (self.reset_after_steps, self.max_steps) if s and s > 0]
        return max(1, min(steps)) if steps else 50


@dataclass
class AccountRouletteTrigger:
    """Account-wide principal / trigger / halt state.

    ``baseline_equity`` is kept as the field name for compatibility; it
    holds the PRINCIPAL BALANCE (balance at epoch start), not equity.
    """

    baseline_equity: float = 0.0
    epoch_set_at: int = 0
    trigger_pct: float = 3.0  # activate ladder at +3% balance vs principal
    halt_pct: float = 5.0  # block new trades at -5% vs principal (0 = off)
    activated: bool = False
    activated_at: Optional[int] = None

    @property
    def principal(self) -> float:
        return self.baseline_equity

    def gain_pct(self, current_balance: float) -> float:
        if self.baseline_equity <= 0:
            return 0.0
        return (current_balance - self.baseline_equity) / self.baseline_equity * 100.0

    def ensure_principal(self, current_balance: float) -> bool:
        """Capture principal from the first observed balance. True if set now."""
        if self.baseline_equity <= 0 and current_balance > 0:
            self.baseline_equity = float(current_balance)
            self.epoch_set_at = now_unix()
            log.info(
                "Roulette principal captured from balance: %.2f "
                "(set roulette.principal_balance to persist it across restarts)",
                self.baseline_equity,
            )
            return True
        return False

    def check_activate(self, current_balance: float) -> bool:
        if self.activated:
            return True
        if self.trigger_pct <= 0:
            self.activated = True
            self.activated_at = now_unix()
            return True
        if self.baseline_equity > 0 and self.gain_pct(current_balance) >= self.trigger_pct:
            self.activated = True
            self.activated_at = now_unix()
            log.info(
                "Roulette activated: balance %.2f is %+.2f%% vs principal %.2f (trigger +%.2f%%)",
                current_balance, self.gain_pct(current_balance),
                self.baseline_equity, self.trigger_pct,
            )
            return True
        return False

    def is_halted(self, current_balance: float, current_equity: Optional[float] = None) -> bool:
        """True when new trades must halt: -halt_pct vs principal.

        Floating losses count: the worse of balance and equity is used,
        so an open drawdown through -5% blocks new entries even before
        it is realized. Existing positions are not force-closed.
        """
        if self.halt_pct <= 0 or self.baseline_equity <= 0:
            return False
        worst = current_balance
        if current_equity is not None and current_equity > 0:
            worst = min(worst, current_equity)
        return self.gain_pct(worst) <= -self.halt_pct

    def reset_epoch(self, balance: float) -> None:
        self.baseline_equity = balance
        self.epoch_set_at = now_unix()
        self.activated = False
        self.activated_at = None


class RouletteManager:
    """Manages per-source roulette state with account-wide activation trigger."""

    def __init__(self, db: Database, config: RouletteConfig, account_trigger: AccountRouletteTrigger):
        self.db = db
        self.repos = Repositories(db)
        self.config = config
        self.account_trigger = account_trigger
        self._states: dict[str, RouletteState] = {}

    def get_state(self, source_id: str) -> RouletteState:
        if source_id not in self._states:
            # Try to restore from DB first
            row = self.repos.get_roulette_state(source_id)
            if row is not None:
                self._states[source_id] = RouletteState(
                    source_id=row["source_id"],
                    model=row["model"],
                    step=max(1, int(row["step"])),
                    max_step=row["max_step"],
                    activated=bool(row["activated"]),
                    last_updated=row["last_updated"],
                )
            else:
                self._states[source_id] = RouletteState(
                    source_id=source_id,
                    model=self.config.model,
                    step=1,
                    max_step=self.config.reset_step(),
                    activated=False,
                )
        return self._states[source_id]

    def restore_from_db(self) -> int:
        """Load all persisted roulette states from SQLite into memory cache.

        Returns the number of states restored.
        """
        count = 0
        for row in self.repos.list_roulette_states():
            self._states[row["source_id"]] = RouletteState(
                source_id=row["source_id"],
                model=row["model"],
                step=max(1, int(row["step"])),
                max_step=row["max_step"],
                activated=bool(row["activated"]),
                last_updated=row["last_updated"],
            )
            count += 1
        log.info("Restored %d roulette states from DB", count)
        return count

    def _persist_state(self, state: RouletteState) -> None:
        if self.repos is None:
            return
        self.repos.upsert_roulette_state({
            "source_id": state.source_id,
            "model": state.model,
            "step": state.step,
            "max_step": state.max_step,
            "activated": state.activated,
            "last_updated": state.last_updated,
        })

    def _enabled(self) -> bool:
        return bool(self.config.enabled) and self.config.model != "off"

    def set_config(self, config: RouletteConfig) -> None:
        self.config = config
        # Apply caps to existing states
        for state in self._states.values():
            state.max_step = config.reset_step()
            state.step = min(max(1, state.step), config.reset_step())
            self._persist_state(state)

    def is_activated_for_account(self, current_balance: float) -> bool:
        return self.account_trigger.check_activate(current_balance)

    def get_account_gain_pct(self, current_balance: float) -> float:
        return self.account_trigger.gain_pct(current_balance)

    def reset_account_epoch(self, balance: float) -> None:
        self.account_trigger.reset_epoch(balance)
        for state in self._states.values():
            state.activated = False
            state.step = 1
            state.last_updated = now_unix()
            self._persist_state(state)

    def sync_account(
        self,
        source_id: str,
        current_balance: float,
        current_equity: Optional[float] = None,
    ) -> dict:
        """Principal capture + halt check + activation for one new signal.

        Returns {principal, gain_pct, activated, halted}. When the
        account trigger fires, this source's ladder is activated too.
        """
        self.account_trigger.ensure_principal(current_balance)
        halted = self.account_trigger.is_halted(current_balance, current_equity)
        activated = False
        if self._enabled() and not halted:
            activated = self.account_trigger.check_activate(current_balance)
            if activated:
                state = self.get_state(source_id)
                if not state.activated:
                    state.activated = True
                    state.last_updated = now_unix()
                    self._persist_state(state)
        worst = current_balance
        if current_equity is not None and current_equity > 0:
            worst = min(worst, current_equity)
        return {
            "principal": self.account_trigger.principal,
            "gain_pct": self.account_trigger.gain_pct(current_balance),
            "worst_gain_pct": self.account_trigger.gain_pct(worst),
            "activated": activated,
            "halted": halted,
        }

    def risk_pct_for_step(self, step: int) -> float:
        """Ladder risk % at a step: base + (step-1)*step_size, floor base,
        capped at max_risk_pct (a cap below base never goes under base)."""
        base = max(0.0, self.config.base_risk_pct)
        step = max(1, int(step))
        risk = base + (step - 1) * max(0.0, self.config.step_size_pct)
        cap = self.config.max_risk_pct
        if cap and cap > 0:
            risk = min(risk, max(cap, base))
        return max(base, risk)

    def current_risk_pct(self, source_id: str) -> float:
        """Current risk % of balance for the next trade from this source.

        Base percent until the ladder is activated for the source, then
        the ladder percent for its current step.
        """
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated:
            return max(0.0, self.config.base_risk_pct)
        return self.risk_pct_for_step(state.step)

    def current_risk_money(self, source_id: str, current_balance: float) -> float:
        """Step amount in account currency: balance x current risk %."""
        return max(0.0, current_balance) * self.current_risk_pct(source_id) / 100.0

    def volume_multiplier(self, source_id: str) -> float:
        """Volume relative to a base-risk trade (= risk ratio at factor 1).

        Informational only: sizing must use current_risk_pct directly,
        never base lots x this multiplier on top of the ladder percent
        (that would double-count the step).
        """
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated or self.config.model not in ("volume", "combined"):
            return 1.0
        base = self.config.base_risk_pct
        if base <= 0:
            return 1.0
        ratio = self.risk_pct_for_step(state.step) / base
        return 1.0 + max(0.0, self.config.volume_step_factor) * (ratio - 1.0)

    def order_count(self, source_id: str) -> int:
        """Order-roulette count (+1/-1 ladder, capped at max_order_count)."""
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated or self.config.model not in ("order", "combined"):
            return 1
        return min(max(1, state.step), max(1, self.config.max_order_count))

    def on_batch_result(self, source_id: str, net_profit: float, risk_money: float) -> dict:
        """Update roulette state after a batch closes (net of all costs).

        Win -> +1 step (win at the reset step -> back to step 1),
        loss -> -1 step (floor 1), flat -> unchanged.
        Returns dict with before/after step and action taken.
        """
        state = self.get_state(source_id)
        if not self._enabled():
            return {
                "source_id": source_id,
                "activated": False,
                "step_before": state.step,
                "step_after": state.step,
                "action": "disabled",
            }
        if not state.activated:
            return {
                "source_id": source_id,
                "activated": False,
                "step_before": state.step,
                "step_after": state.step,
                "action": "not_activated",
            }

        # Flat check: |profit| < 0.15 * riskMoney
        flat = (risk_money > 0.0) and (abs(net_profit) < 0.15 * risk_money)

        step_before = state.step
        action = "flat"
        reset_step = self.config.reset_step()

        if not flat and net_profit > 0.0:
            if state.step >= reset_step:
                state.step = 1
                action = "win_reset"
            else:
                state.step = state.step + 1
                action = "win"
        elif not flat and net_profit < 0.0:
            state.step = max(1, state.step - 1)
            action = "loss"

        state.last_updated = now_unix()
        self._persist_state(state)
        log.info(
            "Roulette %s | source=%s net=%.2f risk=%.2f step %d->%d risk_pct=%.3f%%",
            action, source_id, net_profit, risk_money,
            step_before, state.step, self.current_risk_pct(source_id),
        )
        return {
            "source_id": source_id,
            "activated": True,
            "step_before": step_before,
            "step_after": state.step,
            "action": action,
            "net_profit": net_profit,
            "risk_pct_after": self.current_risk_pct(source_id),
        }

    def activate_source(self, source_id: str) -> None:
        state = self.get_state(source_id)
        state.activated = True
        state.last_updated = now_unix()
        self._persist_state(state)

    def deactivate_source(self, source_id: str) -> None:
        state = self.get_state(source_id)
        state.activated = False
        state.step = 1
        state.last_updated = now_unix()
        self._persist_state(state)

    def all_states(self) -> dict[str, RouletteState]:
        return dict(self._states)
