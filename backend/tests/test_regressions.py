"""Regression coverage for bounded calculations and database sync."""

import gzip
import json
import sqlite3

from backend import db
from backend.services import hf_sync
from backend.services.tools import calculator


def test_calculator_limits_large_results():
    assert json.loads(calculator("2 ** 8"))["result"] == 256
    assert "error" in json.loads(calculator("9 ** 999999"))
    assert "error" in json.loads(calculator("1e999"))
    assert "error" in json.loads(calculator("1" * 513))


def test_sync_detects_wal_writes(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    conn = sqlite3.connect(db.DB_PATH)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE example (value TEXT)")
        conn.commit()
        before = hf_sync._db_signature()
        conn.execute("INSERT INTO example VALUES ('new')")
        conn.commit()
        assert hf_sync._db_signature() != before
    finally:
        conn.close()


def test_invalid_restore_preserves_local_database(tmp_path, monkeypatch):
    import huggingface_hub

    local = tmp_path / "local.db"
    local.write_bytes(b"local data")
    snapshot = tmp_path / "bad.gz"
    with gzip.open(snapshot, "wb") as file:
        file.write(b"invalid database")
    monkeypatch.setattr(db, "DB_PATH", local)
    monkeypatch.setattr(hf_sync, "enabled", lambda: True)
    monkeypatch.setattr(hf_sync, "_local_users", lambda: 0)
    monkeypatch.setattr(huggingface_hub, "hf_hub_download", lambda **kwargs: str(snapshot))
    assert hf_sync.pull_db() is False
    assert local.read_bytes() == b"local data"
