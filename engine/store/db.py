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

SCHEMA_VERSION = 1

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
"""

MIGRATIONS: list[tuple[int, str]] = [
    (1, INITIAL_SCHEMA),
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

    def list_signals(self, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if status:
            rows = self.db.execute(
                "SELECT * FROM signals WHERE status = ? ORDER BY received_at DESC LIMIT ?",
                (status, limit),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM signals ORDER BY received_at DESC LIMIT ?", (limit,)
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

    def list_orders(self, signal_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if signal_id:
            rows = self.db.execute(
                "SELECT * FROM orders WHERE signal_id = ? ORDER BY created_at DESC LIMIT ?",
                (signal_id, limit),
            ).fetchall()
        else:
            rows = self.db.execute(
                "SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (limit,)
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


from typing import Optional
