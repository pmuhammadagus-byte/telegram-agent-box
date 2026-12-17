"""R-1: satu helper koneksi (store._db) untuk seluruh paket.

`with sqlite3.connect(...) as c` hanya menutup transaksi, bukan koneksinya, jadi
tiap panggilan menyisakan file handle sampai GC. store.py, memory.py,
routines.py dan self_review.py dulu masing-masing punya `_conn()` sendiri
dengan pola itu. Tes ini mengunci bahwa mereka memakai store._db() sehingga
setiap koneksi benar-benar ditutup, dan tidak ada helper duplikat yang kembali.
"""
import sqlite3
from zoneinfo import ZoneInfo

import pytest

from tgagent import memory, routines, self_review, store

UTC = ZoneInfo("UTC")


@pytest.fixture
def tracked(monkeypatch):
    """Catat setiap koneksi yang dibuat lewat store._conn()."""
    made: list[sqlite3.Connection] = []
    real = store._conn

    def spy():
        c = real()
        made.append(c)
        return c

    monkeypatch.setattr(store, "_conn", spy)
    return made


def _used(c: sqlite3.Connection) -> bool:
    """True bila koneksi benar-benar sudah ditutup (dipakai lagi = error)."""
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")
    return True


def _all_closed(tracked) -> None:
    assert tracked, "tidak ada koneksi yang tercatat: helper bersama tidak dipakai?"
    assert all(_used(c) for c in tracked)


def test_inflight_connections_are_closed(tracked):
    store.inflight_begin(7, "halo")
    assert store.inflight_all() == [(7, "halo")]
    store.inflight_end(7)
    assert len(tracked) == 3
    _all_closed(tracked)
    assert store.inflight_all() == []


def test_memory_connections_are_closed(tracked):
    mem_id, created = memory.add(1, "suka kopi tubruk")
    assert created is True
    assert memory.items(1) == [(mem_id, "suka kopi tubruk")]
    assert memory.render(1) == f"[{mem_id}] suka kopi tubruk"
    assert memory.delete(1, mem_id) is True
    assert len(tracked) == 4          # add, items, items (lewat render), delete
    _all_closed(tracked)
    assert memory.items(1) == []


def test_routines_connections_are_closed(tracked):
    r = routines.add(9, 3, "cek email", "every 2h", UTC, now=1_000.0)
    assert [x.id for x in routines.active(9)] == [r.id]
    assert [x.id for x in routines.due(10_000.0)] == [r.id]
    routines.advance(r, 10_000.0, UTC)
    assert routines.delete(9, r.id) is True
    _all_closed(tracked)
    assert routines.active(9) == []


def test_self_review_memory_dupes_closes_connection(tracked):
    memory.add(1, "kopi tubruk")
    memory.add(1, "Kopi, tubruk!")    # beda tanda baca -> lolos dedupe add
    dupes = self_review._memory_dupes()
    _all_closed(tracked)
    assert dupes == [(1, 2)]          # yang lama dipertahankan


@pytest.mark.parametrize("mod", [memory, routines])
def test_no_module_brings_back_its_own_conn(mod):
    """Satu helper koneksi saja; modul lain memakai store._db()."""
    assert not hasattr(mod, "_conn")


def test_one_sqlite_connect_per_state_module():
    """Hanya store yang boleh membuka koneksi; memory/routines lewat store._db().
    self_review punya helper sendiri yang sudah menutup koneksi (dites di bawah)."""
    import inspect
    import re

    counts = {
        mod.__name__: len(re.findall(r"sqlite3\.connect\((?!\.\.\.)", inspect.getsource(mod)))
        for mod in (store, memory, routines)
    }
    assert counts == {"tgagent.store": 1, "tgagent.memory": 0, "tgagent.routines": 0}


def test_self_review_own_helper_closes_its_connections(monkeypatch):
    made: list[sqlite3.Connection] = []
    real = self_review._conn

    def spy():
        c = real()
        made.append(c)
        return c

    monkeypatch.setattr(self_review, "_conn", spy)
    self_review._record("mcp", "warn", "contoh")
    self_review._last_env_hash()
    self_review._mcp_streak("notion")
    assert len(made) == 3
    _all_closed(made)
