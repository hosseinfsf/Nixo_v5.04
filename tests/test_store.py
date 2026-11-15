"""Store/migrations unit tests."""

import sys
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.store.db import Database, MigrationRunner, Repositories  # noqa: E402


def _make_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    import os
    os.close(fd)
    return Path(path)


def _cleanup(path: Path):
    for suffix in ["", "-wal", "-shm"]:
        p = Path(str(path) + suffix)
        try:
            p.unlink(missing_ok=True)
        except PermissionError:
            pass


def test_migration_runs():
    path = _make_db()
    try:
        db = Database(path)
        runner = MigrationRunner(db)
        version = runner.migrate()
        assert version >= 1
        assert runner.current_version() >= 1
        db.close()
    finally:
        _cleanup(path)


def test_backup_before_migrate():
    path = _make_db()
    try:
        db = Database(path)
        runner = MigrationRunner(db)
        runner.migrate()
        backup = runner.backup_before_migrate()
        assert backup.exists()
        db.close()
    finally:
        _cleanup(path)
        backup_dir = path.parent / "backups"
        if backup_dir.exists():
            for b in backup_dir.iterdir():
                try:
                    b.unlink(missing_ok=True)
                except PermissionError:
                    pass
            try:
                backup_dir.rmdir()
            except PermissionError:
                pass


def test_source_upsert_and_list():
    path = _make_db()
    try:
        db = Database(path)
        MigrationRunner(db).migrate()
        repos = Repositories(db)
        repos.upsert_source({"id": "src1", "name": "Source 1", "source_type": "telegram", "enabled": True, "allowed_symbols": ["XAUUSD"]})
        sources = repos.list_sources()
        assert len(sources) == 1
        assert sources[0]["id"] == "src1"
        got = repos.get_source("src1")
        assert got is not None
        assert got["name"] == "Source 1"
        repos.delete_source("src1")
        assert repos.get_source("src1") is None
        db.close()
    finally:
        _cleanup(path)


def test_signal_upsert_and_list():
    path = _make_db()
    try:
        db = Database(path)
        MigrationRunner(db).migrate()
        repos = Repositories(db)
        repos.upsert_signal({
            "id": "sig:src1:1", "source_id": "src1", "external_message_id": "1",
            "symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET",
            "sl": 4040.0, "tp1": 4060.0, "status": "received",
            "filled_fields": ["sl", "tp"], "received_at": 1000000,
        })
        signals = repos.list_signals()
        assert len(signals) == 1
        assert signals[0]["symbol"] == "XAUUSD"
        repos.mark_signal_processed("sig:src1:1", "executed", "ok")
        sig = repos.get_signal("sig:src1:1")
        assert sig["status"] == "executed"
        db.close()
    finally:
        _cleanup(path)


def test_order_upsert():
    path = _make_db()
    try:
        db = Database(path)
        MigrationRunner(db).migrate()
        repos = Repositories(db)
        repos.upsert_order({
            "id": "ord:1", "signal_id": "sig:src1:1", "magic": 20260000,
            "symbol": "XAUUSD", "type": "BUY", "volume": 0.1,
            "sl": 4040.0, "tp": 4060.0, "status": "pending", "dry_run": True,
        })
        orders = repos.list_orders()
        assert len(orders) == 1
        assert orders[0]["ticket"] is None
        db.close()
    finally:
        _cleanup(path)
