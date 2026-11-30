"""Per-chat conversation history in SQLite."""

import sqlite3

from tgagent import paths

DB = paths.DB

MAX_MSGS = 30
MAX_CHARS = 24000


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB)
    c.execute(
        "CREATE TABLE IF NOT EXISTS messages("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " chat_id INTEGER NOT NULL, role TEXT NOT NULL,"
        " content TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    return c


def add(chat_id: int, role: str, content: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO messages(chat_id, role, content) VALUES(?,?,?)",
            (chat_id, role, content[:20000]),
        )


def history(chat_id: int) -> list[tuple[str, str]]:
    """Newest-first trimmed to budget, returned oldest-first as (role, content)."""
    with _conn() as c:
        rows = c.execute(
            "SELECT role, content FROM messages WHERE chat_id=? "
            "ORDER BY id DESC LIMIT ?",
            (chat_id, MAX_MSGS),
        ).fetchall()
    out, used = [], 0
    for role, content in rows:
        used += len(content)
        if used > MAX_CHARS and out:
            break
        out.append((role, content))
    return list(reversed(out))


def clear(chat_id: int) -> None:
    with _conn() as c:
        c.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))


def get_owner() -> int | None:
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY, username TEXT)")
        row = c.execute("SELECT id FROM owner LIMIT 1").fetchone()
    return row[0] if row else None


def set_owner(uid: int, username: str) -> None:
    """First claim wins — later callers are ignored."""
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY, username TEXT)")
        c.execute("INSERT OR IGNORE INTO owner(id, username) VALUES(?,?)", (uid, username))


def is_authed(uid: int) -> bool:
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS authed(id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP)")
        row = c.execute("SELECT 1 FROM authed WHERE id=?", (uid,)).fetchone()
    return row is not None


def set_authed(uid: int) -> None:
    with _conn() as c:
        c.execute("CREATE TABLE IF NOT EXISTS authed(id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP)")
        c.execute("INSERT OR IGNORE INTO authed(id) VALUES(?)", (uid,))
