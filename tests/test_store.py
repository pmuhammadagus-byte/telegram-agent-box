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
