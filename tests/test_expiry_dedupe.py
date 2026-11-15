"""Phase 3: Expiry + dedupe tests (persisted, survives restarts)."""

import sys
from pathlib import Path
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.expiry import is_expired  # noqa: E402
from engine.store.db import Database, MigrationRunner, Repositories  # noqa: E402
from engine.pipeline.dedupe import DedupeStore  # noqa: E402


def _make_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    import os
    os.close(fd)
    return Path(path)


def _cleanup(path):
    import os
    for suffix in ["", "-wal", "-shm"]:
        p = Path(str(path) + suffix)
        try:
            p.unlink(missing_ok=True)
        except PermissionError:
            pass


def test_expiry_past_validity():
    now = 1000000
    assert is_expired(900000, 180, now) is True  # age 100000 > 180


def test_expiry_within_validity():
    now = 1000000
    assert is_expired(999900, 180, now) is False  # age 100 < 180


def test_dedupe_persists_across_restart_simulation():
    path = _make_db()
    try:
        db = Database(path)
        MigrationRunner(db).migrate()
        repos = Repositories(db)
        dedupe = DedupeStore(db)

        # First run: mark processed
        dedupe.mark_processed("src1", "msg1", "evt:aaa")
        assert dedupe.is_processed("src1", "msg1") is True
        db.close()

        # Simulate restart: new DB connection
        db2 = Database(path)
        dedupe2 = DedupeStore(db2)
        assert dedupe2.is_processed("src1", "msg1") is True
        assert dedupe2.is_processed("src1", "msg2") is False
        db2.close()
    finally:
        _cleanup(path)


def test_dedupe_per_source_independent():
    path = _make_db()
    try:
        db = Database(path)
        MigrationRunner(db).migrate()
        dedupe = DedupeStore(db)
        dedupe.mark_processed("src1", "msg1", "evt:aaa")
        assert dedupe.is_processed("src1", "msg1") is True
        assert dedupe.is_processed("src2", "msg1") is False  # different source
        db.close()
    finally:
        _cleanup(path)
