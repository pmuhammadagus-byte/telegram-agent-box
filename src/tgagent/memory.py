"""Long-term memory: short facts and preferences per user, kept in SQLite.

Memories are only what the user said about themselves
(their name, projects, preferences, decisions) and are put in
front of the model on every turn for that user.
"""

from __future__ import annotations

import sqlite3

from tgagent import store

MAX_FACT = 500
RENDER_BUDGET = 3000


def _table(c: sqlite3.Connection) -> None:
    """Tabel memories; file-nya sama dengan store.db (lihat store._db)."""
    c.execute(
        "CREATE TABLE IF NOT EXISTS memories("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,"
        " text TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
    )


def add(uid: int, text: str) -> tuple[int, bool]:
    """Save a fact. Returns (id, created); an identical fact is not duplicated."""
    text = " ".join(text.split())[:MAX_FACT]
    if not text:
        raise ValueError("fakta kosong")
    with store._db() as c:
        _table(c)
        row = c.execute(
            "SELECT id FROM memories WHERE uid=? AND lower(text)=lower(?)", (uid, text)
        ).fetchone()
        if row:
            return row[0], False
        cur = c.execute("INSERT INTO memories(uid, text) VALUES(?,?)", (uid, text))
        return cur.lastrowid, True


def items(uid: int) -> list[tuple[int, str]]:
    with store._db() as c:
        _table(c)
        return c.execute(
            "SELECT id, text FROM memories WHERE uid=? ORDER BY id", (uid,)
        ).fetchall()


def delete(uid: int, mem_id: int) -> bool:
    """Only the owner of a memory can delete it."""
    with store._db() as c:
        _table(c)
        cur = c.execute("DELETE FROM memories WHERE uid=? AND id=?", (uid, mem_id))
        return cur.rowcount > 0


def render(uid: int, budget: int = RENDER_BUDGET) -> str:
    """Newest facts first until the budget is used, shown oldest-first."""
    out, used = [], 0
    for mem_id, text in reversed(items(uid)):
        line = f"[{mem_id}] {text}"
        if used + len(line) > budget and out:
            break
        out.append(line)
        used += len(line)
    return "\n".join(reversed(out))
