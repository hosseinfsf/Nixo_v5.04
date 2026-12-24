"""Roulette: Volume + Order roulette per Telegram source with account-wide trigger.

B2: The +3% trigger is measured on total account profit at signal-receipt time.
gain = (current_equity - baseline_equity) / baseline_equity.
Baseline = equity at engine start ("epoch"). Owner can reset epoch from dashboard.

Roulette steps are independent per source (source_id) and stored per source.

Mirrors EA semantics (from mt5/Nixo_v5.04):
- Volume Roulette: win → step = min(max_step, step + 1); loss → step = max(1, step - 1)
  Multiplier = 1 + factor * (step - 1)
- Order Roulette: win → step = step > max/2 ? max : step * 2; loss → max(1, step - 1)
- Flat (|profit| < 0.15 * riskMoney) → no change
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
    max_step: int = 3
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
    model: str = "off"  # "volume", "order", "combined", "off"
    base_risk_pct: float = 0.5  # step size = base risk
    step_size_pct: float = 0.5  # user-chosen step size
    max_steps: int = 3
    max_risk_pct: float = 2.0  # safety cap, cannot exceed account limits
    volume_step_factor: float = 1.0  # multiplier per volume step
    split_risk_across_orders: bool = False  # EA: InpSignalSplitRiskAcrossOrders
    initial_order_count: int = 1
    max_order_count: int = 8


@dataclass
class AccountRouletteTrigger:
    """Account-wide roulette trigger state (B2)."""

    baseline_equity: float = 0.0
    epoch_set_at: int = 0
    trigger_pct: float = 3.0
    activated: bool = False
    activated_at: Optional[int] = None

    def gain_pct(self, current_equity: float) -> float:
        if self.baseline_equity <= 0:
            return 0.0
        return (current_equity - self.baseline_equity) / self.baseline_equity * 100.0

    def check_activate(self, current_equity: float) -> bool:
        if self.activated:
            return True
        if self.trigger_pct <= 0:
            self.activated = True
            self.activated_at = now_unix()
            return True
        if self.gain_pct(current_equity) >= self.trigger_pct:
            self.activated = True
            self.activated_at = now_unix()
            return True
        return False

    def reset_epoch(self, equity: float) -> None:
        self.baseline_equity = equity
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
                    step=row["step"],
                    max_step=row["max_step"],
                    activated=bool(row["activated"]),
                    last_updated=row["last_updated"],
                )
            else:
                self._states[source_id] = RouletteState(
                    source_id=source_id,
                    model=self.config.model,
                    step=1,
                    max_step=self.config.max_steps,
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
                step=row["step"],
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

    def _step_cap(self) -> int:
        """Highest reachable step for the configured model.

        Combined must be able to reach max_order_count even when that is
        above max_steps (the volume cap); the volume multiplier caps its
        own step at max_steps separately.
        """
        if self.config.model == "order":
            return max(1, self.config.max_order_count)
        if self.config.model == "combined":
            return max(1, self.config.max_steps, self.config.max_order_count)
        return max(1, self.config.max_steps)

    def set_config(self, config: RouletteConfig) -> None:
        self.config = config
        # Apply caps to existing states
        for state in self._states.values():
            state.max_step = config.max_steps
            state.step = min(state.step, self._step_cap())
            self._persist_state(state)

    def is_activated_for_account(self, current_equity: float) -> bool:
        return self.account_trigger.check_activate(current_equity)

    def get_account_gain_pct(self, current_equity: float) -> float:
        return self.account_trigger.gain_pct(current_equity)

    def reset_account_epoch(self, equity: float) -> None:
        self.account_trigger.reset_epoch(equity)

    def volume_multiplier(self, source_id: str) -> float:
        """Volume roulette multiplier = 1 + factor * (step - 1), step capped
        at max_steps even in combined mode (where step may go higher for
        the order count)."""
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated or self.config.model not in ("volume", "combined"):
            return 1.0
        volume_step = min(state.step, max(1, self.config.max_steps))
        return 1.0 + max(0.0, self.config.volume_step_factor) * max(0, volume_step - 1)

    def order_count(self, source_id: str) -> int:
        """Order roulette count, capped at max_order_count."""
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated or self.config.model not in ("order", "combined"):
            return 1
        return min(max(1, state.step), max(1, self.config.max_order_count))

    def current_risk_pct(self, source_id: str) -> float:
        """Current risk = base_risk_pct * step (capped at max_risk_pct)."""
        state = self.get_state(source_id)
        if not self._enabled() or not state.activated:
            return self.config.base_risk_pct
        risk = self.config.base_risk_pct * state.step
        return min(risk, self.config.max_risk_pct)

    def on_batch_result(self, source_id: str, net_profit: float, risk_money: float) -> dict:
        """Update roulette state after a batch closes.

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

        if not flat and net_profit > 0.0:
            # Win: compute volume and order candidates from the SAME step
            # and take the larger. (Previously they were applied in sequence
            # and then clamped to max_step, so combined mode could never
            # reach max_order_count and double-stepped on the way.)
            candidates = [state.step]
            if self.config.model in ("volume", "combined"):
                candidates.append(min(max(1, self.config.max_steps), state.step + 1))
            if self.config.model in ("order", "combined"):
                if state.step > self.config.max_order_count / 2:
                    candidates.append(self.config.max_order_count)
                else:
                    candidates.append(state.step * 2)
            state.step = min(max(candidates), self._step_cap())
            action = "win"
        elif not flat and net_profit < 0.0:
            # Loss
            state.step = max(1, state.step - 1)
            action = "loss"

        state.last_updated = now_unix()
        self._persist_state(state)
        return {
            "source_id": source_id,
            "activated": True,
            "step_before": step_before,
            "step_after": state.step,
            "action": action,
            "net_profit": net_profit,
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
