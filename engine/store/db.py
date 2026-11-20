"""SQLite store with schema migrations and backup-before-migrate."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from engine.core.clock import now_unix
from engine.core.errors import StoreError

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

SCHEMA_VERSION = 2

# Full schema for version 1 (initial). All tables.
INITIAL_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'telegram',
    enabled INTEGER NOT NULL DEFAULT 1,
    allowed_symbols TEXT NOT NULL DEFAULT '[]',
    default_symbol TEXT,
    default_sl_distance REAL,
    signal_validity_seconds INTEGER NOT NULL DEFAULT 180,
    parser TEXT NOT NULL DEFAULT 'standard',
    priority INTEGER NOT NULL DEFAULT 0,
    ignore_forwarded INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    external_message_id TEXT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    order_kind TEXT NOT NULL DEFAULT 'MARKET',
    entry REAL,
    sl REAL,
    tp1 REAL,
    tp2 REAL,
    tp3 REAL,
    filled_fields TEXT NOT NULL DEFAULT '[]',
    is_update INTEGER NOT NULL DEFAULT 0,
    is_report INTEGER NOT NULL DEFAULT 0,
    ai_completed INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'received',
    decision_reason TEXT,
    raw_text TEXT,
    received_at INTEGER NOT NULL,
    expires_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS signal_events (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    action TEXT NOT NULL,
    unix_time INTEGER NOT NULL,
    entry REAL,
    sl REAL,
    tp1 REAL,
    tp2 REAL,
    tp3 REAL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id TEXT PRIMARY KEY,
    signal_id TEXT,
    magic INTEGER NOT NULL,
    source_alias TEXT,
    ticket INTEGER,
    symbol TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL,
    sl REAL,
    tp REAL,
    comment TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    dry_run INTEGER NOT NULL DEFAULT 1,
    order_check_retcode INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS positions_ref (
    id TEXT PRIMARY KEY,
    ticket INTEGER UNIQUE NOT NULL,
    symbol TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price_open REAL,
    sl REAL,
    tp REAL,
    comment TEXT,
    magic INTEGER,
    source_id TEXT,
    signal_id TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS proxies (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    host TEXT NOT NULL,
    port INTEGER NOT NULL,
    username TEXT,
    password_credential_key TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER,
    last_test INTEGER,
    last_error TEXT,
    approved INTEGER NOT NULL DEFAULT 0,
    mode TEXT NOT NULL DEFAULT 'direct',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS notifications (
    id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    topic TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    sent_at INTEGER,
    error TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_calls (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_hash TEXT,
    input_hash TEXT,
    output_json TEXT,
    latency_ms INTEGER,
    success INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    budget_cost REAL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS system_events (
    id TEXT PRIMARY KEY,
    level TEXT NOT NULL DEFAULT 'info',
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS service_status (
    name TEXT PRIMARY KEY,
    state TEXT NOT NULL DEFAULT 'stopped',
    last_heartbeat INTEGER,
    last_error TEXT,
    restart_count INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS config_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL,
    version INTEGER NOT NULL,
    value_json TEXT NOT NULL,
    applied_at INTEGER NOT NULL,
    acknowledged INTEGER NOT NULL DEFAULT 0,
    acknowledged_at INTEGER
);

CREATE TABLE IF NOT EXISTS settings_schema (
    key TEXT PRIMARY KEY,
    schema_json TEXT NOT NULL,
    default_json TEXT NOT NULL,
    description TEXT,
    requires_restart INTEGER NOT NULL DEFAULT 0,
    category TEXT NOT NULL DEFAULT 'general',
    sensitive INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS auth_users (
    id TEXT PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'owner',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    access_token_hash TEXT NOT NULL,
    refresh_token_hash TEXT NOT NULL,
    access_expires_at INTEGER NOT NULL,
    refresh_expires_at INTEGER NOT NULL,
    device_id TEXT,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id TEXT,
    action TEXT NOT NULL,
    target TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signals_source ON signals(source_id);
CREATE INDEX IF NOT EXISTS idx_signals_status ON signals(status);
CREATE INDEX IF NOT EXISTS idx_signal_events_signal ON signal_events(signal_id);
CREATE INDEX IF NOT EXISTS idx_orders_signal ON orders(signal_id);
CREATE INDEX IF NOT EXISTS idx_orders_ticket ON orders(ticket);
CREATE INDEX IF NOT EXISTS idx_positions_symbol ON positions_ref(symbol);
CREATE INDEX IF NOT EXISTS idx_ai_calls_task ON ai_calls(task);
CREATE INDEX IF NOT EXISTS idx_system_events_created ON system_events(created_at);

CREATE TABLE IF NOT EXISTS signal_decisions (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT,
    default_stop_applied INTEGER NOT NULL DEFAULT 0,
    tp_filled INTEGER NOT NULL DEFAULT 0,
    filled_fields TEXT NOT NULL DEFAULT '[]',
    signal_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signal_decisions_signal ON signal_decisions(signal_id);
CREATE INDEX IF NOT EXISTS idx_signal_decisions_decision ON signal_decisions(decision);

CREATE TABLE IF NOT EXISTS order_sets (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_alias TEXT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    total_volume REAL NOT NULL,
    magic INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_sets_signal ON order_sets(signal_id);
CREATE INDEX IF NOT EXISTS idx_order_sets_status ON order_sets(status);

CREATE TABLE IF NOT EXISTS sub_orders (
    id TEXT PRIMARY KEY,
    order_set_id TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    sub_index INTEGER NOT NULL,
    side TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL,
    sl REAL,
    tp REAL,
    comment TEXT,
    magic INTEGER NOT NULL,
    signal_ref_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    ticket INTEGER,
    filled_volume REAL NOT NULL DEFAULT 0.0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sub_orders_set ON sub_orders(order_set_id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_signal ON sub_orders(signal_id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_ticket ON sub_orders(ticket);

CREATE TABLE IF NOT EXISTS roulette_states (
    source_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 1,
    max_step INTEGER NOT NULL DEFAULT 3,
    activated INTEGER NOT NULL DEFAULT 0,
    last_updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trade_history (
    id TEXT PRIMARY KEY,
    login INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL NOT NULL,
    profit REAL NOT NULL,
    time INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trade_history_login_time ON trade_history(login, time);
"""

V2_SCHEMA = """
CREATE TABLE IF NOT EXISTS signal_decisions (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL UNIQUE,
    source_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT,
    default_stop_applied INTEGER NOT NULL DEFAULT 0,
    tp_filled INTEGER NOT NULL DEFAULT 0,
    filled_fields TEXT NOT NULL DEFAULT '[]',
    signal_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signal_decisions_signal ON signal_decisions(signal_id);
CREATE INDEX IF NOT EXISTS idx_signal_decisions_decision ON signal_decisions(decision);

CREATE TABLE IF NOT EXISTS order_sets (
    id TEXT PRIMARY KEY,
    signal_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_alias TEXT,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    total_volume REAL NOT NULL,
    magic INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_order_sets_signal ON order_sets(signal_id);
CREATE INDEX IF NOT EXISTS idx_order_sets_status ON order_sets(status);

CREATE TABLE IF NOT EXISTS sub_orders (
    id TEXT PRIMARY KEY,
    order_set_id TEXT NOT NULL,
    signal_id TEXT NOT NULL,
    sub_index INTEGER NOT NULL,
    side TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL,
    sl REAL,
    tp REAL,
    comment TEXT,
    magic INTEGER NOT NULL,
    signal_ref_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    ticket INTEGER,
    filled_volume REAL NOT NULL DEFAULT 0.0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sub_orders_set ON sub_orders(order_set_id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_signal ON sub_orders(signal_id);
CREATE INDEX IF NOT EXISTS idx_sub_orders_ticket ON sub_orders(ticket);

CREATE TABLE IF NOT EXISTS roulette_states (
    source_id TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    step INTEGER NOT NULL DEFAULT 1,
    max_step INTEGER NOT NULL DEFAULT 3,
    activated INTEGER NOT NULL DEFAULT 0,
    last_updated INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS trade_history (
    id TEXT PRIMARY KEY,
    login INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    type TEXT NOT NULL,
    volume REAL NOT NULL,
    price REAL NOT NULL,
    profit REAL NOT NULL,
    time INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_trade_history_login_time ON trade_history(login, time);
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, INITIAL_SCHEMA),
    (2, V2_SCHEMA),
]


class Database:
    """SQLite connection wrapper with WAL mode and thread safety."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        if not hasattr(self._local, "conn") or self._local.conn is None:
            self._local.conn = self._connect()
        return self._local.conn

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
            self._local.conn = None

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, params: list[tuple]) -> sqlite3.Cursor:
        return self.conn.executemany(sql, params)

    def commit(self) -> None:
        self.conn.commit()

    def backup(self, dest: Path) -> Path:
        """Create a backup copy of the database file."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.close()
        shutil.copy2(str(self.path), str(dest))
        # Reconnect after backup
        self._local.conn = None
        _ = self.conn
        return dest


class MigrationRunner:
    """Runs schema migrations with backup before migrate."""

    def __init__(self, db: Database, migrations_dir: Path = MIGRATIONS_DIR):
        self.db = db
        self.migrations_dir = migrations_dir

    def current_version(self) -> int:
        try:
            row = self.db.execute(
                "SELECT version FROM schema_version ORDER BY version DESC LIMIT 1"
            ).fetchone()
            return int(row["version"]) if row else 0
        except sqlite3.OperationalError:
            return 0

    def backup_before_migrate(self) -> Path:
        backup_dir = self.db.path.parent / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        dest = backup_dir / f"nixo_engine_v{self.current_version()}_{stamp}.db.bak"
        return self.db.backup(dest)

    def migrate(self) -> int:
        current = self.current_version()
        target = max(v for v, _ in MIGRATIONS)
        if current >= target:
            return current

        # Backup before any migration
        self.backup_before_migrate()

        applied = current
        for version, sql in MIGRATIONS:
            if version <= current:
                continue
            # Split and execute statements
            for statement in sql.split(";"):
                statement = statement.strip()
                if statement:
                    self.db.execute(statement)
            self.db.execute(
                "INSERT OR REPLACE INTO schema_version (version, applied_at) VALUES (?, ?)",
                (version, now_unix()),
            )
            self.db.commit()
            applied = version
        return applied


class Repositories:
    """Repository layer over the SQLite store."""

    def __init__(self, db: Database):
        self.db = db

    # -- sources --
    def upsert_source(self, source: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO sources (id, name, source_type, enabled, allowed_symbols, default_symbol,
                default_sl_distance, signal_validity_seconds, parser, priority, ignore_forwarded,
                config_json, created_at, updated_at)
            VALUES (:id, :name, :source_type, :enabled, :allowed_symbols, :default_symbol,
                :default_sl_distance, :signal_validity_seconds, :parser, :priority, :ignore_forwarded,
                :config_json, :created_at, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, source_type=excluded.source_type, enabled=excluded.enabled,
                allowed_symbols=excluded.allowed_symbols, default_symbol=excluded.default_symbol,
                default_sl_distance=excluded.default_sl_distance,
                signal_validity_seconds=excluded.signal_validity_seconds, parser=excluded.parser,
                priority=excluded.priority, ignore_forwarded=excluded.ignore_forwarded,
                config_json=excluded.config_json, updated_at=excluded.updated_at
            """,
            {
                "id": source["id"],
                "name": source.get("name", source["id"]),
                "source_type": source.get("source_type", "telegram"),
                "enabled": 1 if source.get("enabled", True) else 0,
                "allowed_symbols": json.dumps(source.get("allowed_symbols", [])),
                "default_symbol": source.get("default_symbol"),
                "default_sl_distance": source.get("default_sl_distance"),
                "signal_validity_seconds": source.get("signal_validity_seconds", 180),
                "parser": source.get("parser", "standard"),
                "priority": source.get("priority", 0),
                "ignore_forwarded": 1 if source.get("ignore_forwarded", False) else 0,
                "config_json": json.dumps(source.get("config_json", {})),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def list_sources(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM sources ORDER BY priority DESC, name").fetchall()
        return [dict(r) for r in rows]

    def get_source(self, source_id: str) -> Optional[dict[str, Any]]:
        from typing import Optional

        row = self.db.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        return dict(row) if row else None

    def delete_source(self, source_id: str) -> None:
        self.db.execute("DELETE FROM sources WHERE id = ?", (source_id,))
        self.db.commit()

    # -- signals --
    def upsert_signal(self, signal: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO signals (id, source_id, external_message_id, symbol, side, order_kind,
                entry, sl, tp1, tp2, tp3, filled_fields, is_update, is_report, ai_completed,
                status, decision_reason, raw_text, received_at, expires_at, created_at, updated_at)
            VALUES (:id, :source_id, :external_message_id, :symbol, :side, :order_kind,
                :entry, :sl, :tp1, :tp2, :tp3, :filled_fields, :is_update, :is_report, :ai_completed,
                :status, :decision_reason, :raw_text, :received_at, :expires_at, :created_at, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status, decision_reason=excluded.decision_reason,
                expires_at=excluded.expires_at, updated_at=excluded.updated_at
            """,
            {
                "id": signal["id"],
                "source_id": signal["source_id"],
                "external_message_id": signal.get("external_message_id"),
                "symbol": signal["symbol"],
                "side": signal["side"],
                "order_kind": signal.get("order_kind", "MARKET"),
                "entry": signal.get("entry"),
                "sl": signal.get("sl"),
                "tp1": signal.get("tp1"),
                "tp2": signal.get("tp2"),
                "tp3": signal.get("tp3"),
                "filled_fields": json.dumps(signal.get("filled_fields", [])),
                "is_update": 1 if signal.get("is_update") else 0,
                "is_report": 1 if signal.get("is_report") else 0,
                "ai_completed": 1 if signal.get("ai_completed") else 0,
                "status": signal.get("status", "received"),
                "decision_reason": signal.get("decision_reason"),
                "raw_text": signal.get("raw_text"),
                "received_at": signal.get("received_at", now),
                "expires_at": signal.get("expires_at"),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_signal(self, signal_id: str) -> Optional[dict[str, Any]]:
        from typing import Optional

        row = self.db.execute("SELECT * FROM signals WHERE id = ?", (signal_id,)).fetchone()
        return dict(row) if row else None

    def list_signals(self, status: Optional[str] = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if status:
            rows = self.db.execute(
                "SELECT * FROM signals WHERE status = ? ORDER BY received_at DESC LIMIT ? OFFSET ?",
                (status, limit, offset),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM signals ORDER BY received_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_signal_processed(self, signal_id: str, status: str, reason: str) -> None:
        self.db.execute(
            "UPDATE signals SET status = ?, decision_reason = ?, updated_at = ? WHERE id = ?",
            (status, reason, now_unix(), signal_id),
        )
        self.db.commit()

    # -- signal events --
    def insert_signal_event(self, event: dict[str, Any]) -> None:
        self.db.execute(
            """
            INSERT INTO signal_events (id, signal_id, source_id, action, unix_time,
                entry, sl, tp1, tp2, tp3, payload_json, created_at)
            VALUES (:id, :signal_id, :source_id, :action, :unix_time,
                :entry, :sl, :tp1, :tp2, :tp3, :payload_json, :created_at)
            """,
            {
                "id": event["id"],
                "signal_id": event["signal_id"],
                "source_id": event["source_id"],
                "action": event["action"],
                "unix_time": event["unix_time"],
                "entry": event.get("entry"),
                "sl": event.get("sl"),
                "tp1": event.get("tp1"),
                "tp2": event.get("tp2"),
                "tp3": event.get("tp3"),
                "payload_json": json.dumps(event.get("payload_json", {})),
                "created_at": now_unix(),
            },
        )
        self.db.commit()

    # -- orders --
    def upsert_order(self, order: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO orders (id, signal_id, magic, source_alias, ticket, symbol, type, volume,
                price, sl, tp, comment, status, dry_run, order_check_retcode, created_at, updated_at)
            VALUES (:id, :signal_id, :magic, :source_alias, :ticket, :symbol, :type, :volume,
                :price, :sl, :tp, :comment, :status, :dry_run, :order_check_retcode,
                :created_at, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                ticket=excluded.ticket, status=excluded.status,
                order_check_retcode=excluded.order_check_retcode, updated_at=excluded.updated_at
            """,
            {
                "id": order["id"],
                "signal_id": order.get("signal_id"),
                "magic": order.get("magic", 0),
                "source_alias": order.get("source_alias"),
                "ticket": order.get("ticket"),
                "symbol": order["symbol"],
                "type": order["type"],
                "volume": order["volume"],
                "price": order.get("price"),
                "sl": order.get("sl"),
                "tp": order.get("tp"),
                "comment": order.get("comment"),
                "status": order.get("status", "pending"),
                "dry_run": 1 if order.get("dry_run", True) else 0,
                "order_check_retcode": order.get("order_check_retcode"),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_order(self, order_id: str) -> Optional[dict[str, Any]]:
        from typing import Optional

        row = self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return dict(row) if row else None

    def list_orders(self, signal_id: Optional[str] = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if signal_id:
            rows = self.db.execute(
                "SELECT * FROM orders WHERE signal_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (signal_id, limit, offset),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM orders ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- positions_ref --
    def upsert_position(self, position: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO positions_ref (id, ticket, symbol, type, volume, price_open, sl, tp,
                comment, magic, source_id, signal_id, status, updated_at)
            VALUES (:id, :ticket, :symbol, :type, :volume, :price_open, :sl, :tp,
                :comment, :magic, :source_id, :signal_id, :status, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                sl=excluded.sl, tp=excluded.tp, status=excluded.status, updated_at=excluded.updated_at
            """,
            {
                "id": position["id"],
                "ticket": position["ticket"],
                "symbol": position["symbol"],
                "type": position["type"],
                "volume": position["volume"],
                "price_open": position.get("price_open"),
                "sl": position.get("sl"),
                "tp": position.get("tp"),
                "comment": position.get("comment"),
                "magic": position.get("magic"),
                "source_id": position.get("source_id"),
                "signal_id": position.get("signal_id"),
                "status": position.get("status", "open"),
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_position_by_ticket(self, ticket: int) -> Optional[dict[str, Any]]:
        from typing import Optional

        row = self.db.execute(
            "SELECT * FROM positions_ref WHERE ticket = ?", (ticket,)
        ).fetchone()
        return dict(row) if row else None

    def list_positions_ref(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        rows = self.db.execute(
            "SELECT * FROM positions_ref ORDER BY updated_at DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]

    # -- system_events --
    def insert_system_event(
        self, level: str, category: str, message: str, details: Optional[dict[str, Any]] = None
    ) -> None:
        self.db.execute(
            """
            INSERT INTO system_events (id, level, category, message, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                f"sys:{__import__('secrets').token_hex(12)}",
                level,
                category,
                message,
                json.dumps(details or {}),
                now_unix(),
            ),
        )
        self.db.commit()

    # -- service_status --
    def upsert_service_status(
        self, name: str, state: str, last_error: Optional[str] = None
    ) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO service_status (name, state, last_heartbeat, last_error, restart_count, updated_at)
            VALUES (?, ?, ?, ?, 0, ?)
            ON CONFLICT(name) DO UPDATE SET
                state=excluded.state, last_heartbeat=excluded.last_heartbeat,
                last_error=excluded.last_error, updated_at=excluded.updated_at
            """,
            (name, state, now, last_error, now),
        )
        self.db.commit()

    def increment_restart_count(self, name: str) -> None:
        self.db.execute(
            "UPDATE service_status SET restart_count = restart_count + 1 WHERE name = ?", (name,)
        )
        self.db.commit()

    # -- config_versions --
    def record_config_version(
        self, key: str, version: int, value: Any, acknowledged: bool = False
    ) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO config_versions (key, version, value_json, applied_at, acknowledged, acknowledged_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (key, version, json.dumps(value), now, 1 if acknowledged else 0, now if acknowledged else None),
        )
        self.db.commit()

    # -- audit_log --
    def insert_audit_log(
        self, actor_id: Optional[str], action: str, target: Optional[str],
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO audit_log (actor_id, action, target, details_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (actor_id, action, target, json.dumps(details or {}), now_unix()),
        )
        self.db.commit()

    def list_audit_log(
        self, limit: int = 100, offset: int = 0, action: Optional[str] = None, actor_id: Optional[str] = None
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        clauses = []
        params: list[Any] = []
        if action:
            clauses.append("action = ?")
            params.append(action)
        if actor_id:
            clauses.append("actor_id = ?")
            params.append(actor_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.extend([limit, offset])
        rows = self.db.execute(
            f"SELECT * FROM audit_log{where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            tuple(params),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.db.close()

    # -- auth users --
    def upsert_user(
        self, id: str, username: str, password_hash: str, role: str = "owner"
    ) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO auth_users (id, username, password_hash, role, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                username=excluded.username, password_hash=excluded.password_hash,
                role=excluded.role, updated_at=excluded.updated_at
            """,
            (id, username, password_hash, role, now, now),
        )
        self.db.commit()

    def get_user_by_username(self, username: str) -> Optional[dict]:
        row = self.db.execute(
            "SELECT * FROM auth_users WHERE username = ?", (username,)
        ).fetchone()
        return dict(row) if row else None

    # -- signal_decisions --
    def upsert_signal_decision(self, decision: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO signal_decisions (id, signal_id, source_id, decision, reason,
                default_stop_applied, tp_filled, filled_fields, signal_json, created_at, updated_at)
            VALUES (:id, :signal_id, :source_id, :decision, :reason,
                :default_stop_applied, :tp_filled, :filled_fields, :signal_json, :created_at, :updated_at)
            ON CONFLICT(signal_id) DO UPDATE SET
                decision=excluded.decision, reason=excluded.reason,
                default_stop_applied=excluded.default_stop_applied, tp_filled=excluded.tp_filled,
                filled_fields=excluded.filled_fields, signal_json=excluded.signal_json,
                updated_at=excluded.updated_at
            """,
            {
                "id": decision.get("id") or f"dec:{decision['signal_id']}",
                "signal_id": decision["signal_id"],
                "source_id": decision["source_id"],
                "decision": decision["decision"],
                "reason": decision.get("reason"),
                "default_stop_applied": 1 if decision.get("default_stop_applied") else 0,
                "tp_filled": 1 if decision.get("tp_filled") else 0,
                "filled_fields": json.dumps(decision.get("filled_fields", [])),
                "signal_json": json.dumps(decision.get("signal_json", {})),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_signal_decision(self, signal_id: str) -> Optional[dict[str, Any]]:
        row = self.db.execute(
            "SELECT * FROM signal_decisions WHERE signal_id = ?", (signal_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_signal_decisions(self, decision: Optional[str] = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if decision:
            rows = self.db.execute(
                "SELECT * FROM signal_decisions WHERE decision = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (decision, limit, offset),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM signal_decisions ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- order_sets --
    def upsert_order_set(self, order_set: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO order_sets (id, signal_id, source_id, source_alias, symbol, side,
                total_volume, magic, status, created_at, updated_at)
            VALUES (:id, :signal_id, :source_id, :source_alias, :symbol, :side,
                :total_volume, :magic, :status, :created_at, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status, total_volume=excluded.total_volume,
                updated_at=excluded.updated_at
            """,
            {
                "id": order_set["id"],
                "signal_id": order_set["signal_id"],
                "source_id": order_set["source_id"],
                "source_alias": order_set.get("source_alias"),
                "symbol": order_set["symbol"],
                "side": order_set["side"],
                "total_volume": order_set["total_volume"],
                "magic": order_set["magic"],
                "status": order_set.get("status", "pending"),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_order_set(self, order_set_id: str) -> Optional[dict[str, Any]]:
        row = self.db.execute(
            "SELECT * FROM order_sets WHERE id = ?", (order_set_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_order_sets(self, status: Optional[str] = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        if status:
            rows = self.db.execute(
                "SELECT * FROM order_sets WHERE status = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (status, limit, offset),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM order_sets ORDER BY created_at DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        return [dict(r) for r in rows]

    def update_order_set_status(self, order_set_id: str, status: str) -> None:
        now = now_unix()
        self.db.execute(
            "UPDATE order_sets SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, order_set_id),
        )
        self.db.commit()

    # -- sub_orders --
    def upsert_sub_order(self, sub_order: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO sub_orders (id, order_set_id, signal_id, sub_index, side, type, volume,
                price, sl, tp, comment, magic, signal_ref_id, status, ticket, filled_volume,
                created_at, updated_at)
            VALUES (:id, :order_set_id, :signal_id, :sub_index, :side, :type, :volume,
                :price, :sl, :tp, :comment, :magic, :signal_ref_id, :status, :ticket, :filled_volume,
                :created_at, :updated_at)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status, ticket=excluded.ticket,
                filled_volume=excluded.filled_volume, sl=excluded.sl, tp=excluded.tp,
                updated_at=excluded.updated_at
            """,
            {
                "id": sub_order["id"],
                "order_set_id": sub_order["order_set_id"],
                "signal_id": sub_order["signal_id"],
                "sub_index": sub_order["sub_index"],
                "side": sub_order["side"],
                "type": sub_order["type"],
                "volume": sub_order["volume"],
                "price": sub_order.get("price"),
                "sl": sub_order.get("sl"),
                "tp": sub_order.get("tp"),
                "comment": sub_order.get("comment"),
                "magic": sub_order["magic"],
                "signal_ref_id": sub_order.get("signal_ref_id"),
                "status": sub_order.get("status", "pending"),
                "ticket": sub_order.get("ticket"),
                "filled_volume": sub_order.get("filled_volume", 0.0),
                "created_at": now,
                "updated_at": now,
            },
        )
        self.db.commit()

    def get_sub_order(self, sub_order_id: str) -> Optional[dict[str, Any]]:
        row = self.db.execute(
            "SELECT * FROM sub_orders WHERE id = ?", (sub_order_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_sub_orders_by_set(self, order_set_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM sub_orders WHERE order_set_id = ? ORDER BY sub_index",
            (order_set_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def update_sub_order_status(self, sub_order_id: str, status: str, ticket: Optional[int] = None) -> None:
        now = now_unix()
        if ticket is not None:
            self.db.execute(
                "UPDATE sub_orders SET status = ?, ticket = ?, updated_at = ? WHERE id = ?",
                (status, ticket, now, sub_order_id),
            )
        else:
            self.db.execute(
                "UPDATE sub_orders SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, sub_order_id),
            )
        self.db.commit()

    # -- roulette_states --
    def upsert_roulette_state(self, state: dict[str, Any]) -> None:
        now = now_unix()
        self.db.execute(
            """
            INSERT INTO roulette_states (source_id, model, step, max_step, activated, last_updated)
            VALUES (:source_id, :model, :step, :max_step, :activated, :last_updated)
            ON CONFLICT(source_id) DO UPDATE SET
                model=excluded.model, step=excluded.step, max_step=excluded.max_step,
                activated=excluded.activated, last_updated=excluded.last_updated
            """,
            {
                "source_id": state["source_id"],
                "model": state["model"],
                "step": state["step"],
                "max_step": state["max_step"],
                "activated": 1 if state.get("activated") else 0,
                "last_updated": now,
            },
        )
        self.db.commit()

    def get_roulette_state(self, source_id: str) -> Optional[dict[str, Any]]:
        row = self.db.execute(
            "SELECT * FROM roulette_states WHERE source_id = ?", (source_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_roulette_states(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM roulette_states ORDER BY source_id").fetchall()
        return [dict(r) for r in rows]

    def delete_roulette_state(self, source_id: str) -> None:
        self.db.execute("DELETE FROM roulette_states WHERE source_id = ?", (source_id,))
        self.db.commit()

    # -- ai_calls (Phase 6 suggest-only logging; no secrets, no trading) --
    def insert_ai_call(
        self,
        task: str,
        provider: str,
        model: str,
        prompt_hash: Optional[str] = None,
        input_hash: Optional[str] = None,
        output_json: Optional[str] = None,
        latency_ms: Optional[int] = None,
        success: bool = True,
        error: Optional[str] = None,
        budget_cost: Optional[float] = None,
    ) -> str:
        import secrets as _secrets
        cid = f"ai:{_secrets.token_hex(12)}"
        self.db.execute(
            """
            INSERT INTO ai_calls (id, task, provider, model, prompt_hash, input_hash,
                output_json, latency_ms, success, error, budget_cost, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid, task, provider, model, prompt_hash, input_hash,
                output_json, latency_ms, 1 if success else 0, error, budget_cost, now_unix(),
            ),
        )
        self.db.commit()
        return cid

    def list_ai_calls(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        rows = self.db.execute(
            "SELECT * FROM ai_calls ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]

    # -- system_events / service_status (read-only helpers for diagnostics) --    def list_system_events(self, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))
        rows = self.db.execute(
            "SELECT * FROM system_events ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_service_status(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM service_status ORDER BY name"
        ).fetchall()
        return [dict(r) for r in rows]


from typing import Optional
