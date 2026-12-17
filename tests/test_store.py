import sqlite3
import threading

import pytest

from tgagent import store


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    """Point DB at a temp file; use the real _conn so all tables work."""
    monkeypatch.setattr(store, "DB", str(tmp_path / "s.db"))


def test_roundtrip():
    store.add(1, "user", "hi")
    store.add(1, "assistant", "hello")
    store.add(2, "user", "other chat")
    assert store.history(1) == [("user", "hi"), ("assistant", "hello")]


def test_clear():
    store.add(1, "user", "x")
    store.clear(1)
    assert store.history(1) == []


def test_trim_budget(monkeypatch):
    monkeypatch.setattr(store, "MAX_MSGS", 3)
    for i in range(5):
        store.add(1, "user", f"m{i}")
    assert [c for _, c in store.history(1)] == ["m2", "m3", "m4"]


def test_owner_first_claim_wins():
    store.set_owner(1, "alice")
    store.set_owner(2, "bob")  # must be ignored
    assert store.get_owner() == 1
    assert store._conn().execute("SELECT uid FROM owner2").fetchall() == [(1,)]


def test_every_connection_is_closed(monkeypatch):
    """`with sqlite3.connect(...)` hanya transaksi: koneksinya dulu tidak
    pernah ditutup, jadi tiap panggilan meninggalkan file handle terbuka."""
    made = []
    real = store._conn

    def tracked():
        c = real()
        made.append(c)
        return c

    monkeypatch.setattr(store, "_conn", tracked)
    store.add(1, "user", "x")
    store.history(1)
    store.set_owner(1, "alice")
    store.get_owner()
    assert len(made) >= 4
    for c in made:
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")


async def test_call_runs_the_blocking_query_in_a_thread():
    """sqlite3 itu blocking: dari coroutine ia menahan event loop."""
    main = threading.get_ident()
    seen = {}

    def work():
        seen["thread"] = threading.get_ident()
        return store.history(1)

    assert await store.call(work) == []
    assert seen["thread"] != main


def test_store_uses_wal_and_a_longer_timeout(tmp_path, monkeypatch):
    """Audit 2026-12-18: koneksi tanpa timeout dan tanpa WAL. Di mode webhook
    beberapa update diproses bersamaan, jadi "database is locked" bisa muncul di
    tengah balasan."""
    import os
    import stat

    from tgagent import store

    db = tmp_path / "store.db"
    monkeypatch.setattr(store, "DB", str(db))

    c = store._conn()
    try:
        assert c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        c.execute("INSERT INTO messages(chat_id, role, content) VALUES(1,'user','halo')")
    finally:
        c.close()

    assert store.DB_TIMEOUT_S >= 10
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
    for sidecar in (f"{db}-wal", f"{db}-shm"):
        if os.path.exists(sidecar):
            assert stat.S_IMODE(os.stat(sidecar).st_mode) == 0o600, sidecar
