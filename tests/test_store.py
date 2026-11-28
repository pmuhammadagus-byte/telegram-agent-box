import pytest

from tgagent import store


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    import sqlite3

    monkeypatch.setattr(store, "DB", tmp_path / "s.db")
    import types

    real = store._conn

    def conn():
        c = sqlite3.connect(store.DB)
        c.execute(
            "CREATE TABLE IF NOT EXISTS messages("
            " id INTEGER PRIMARY KEY AUTOINCREMENT,"
            " chat_id INTEGER NOT NULL, role TEXT NOT NULL,"
            " content TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        return c

    monkeypatch.setattr(store, "_conn", conn)
    yield real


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
