"""Per-chat conversation history in SQLite."""

import asyncio
import contextlib
import sqlite3

from tgagent import paths

DB = paths.DB

MAX_MSGS = 30
MAX_CHARS = 24000
# Satu koneksi yang sedang menulis bisa membuat yang lain menunggu. Bawaan
# sqlite 5 detik terlalu pendek di mode webhook, yang memproses beberapa update
# sekaligus: hasilnya "database is locked" di tengah balasan.
DB_TIMEOUT_S = 10.0


def _conn() -> sqlite3.Connection:
    # store.db memuat seluruh transkrip chat: buat 0600 dan rapikan file lama
    # yang masih 0644 sebelum sqlite membukanya.
    paths.private_file(DB)
    c = sqlite3.connect(DB, timeout=DB_TIMEOUT_S)
    try:
        # WAL: pembaca tidak memblokir penulis (mode webhook memproses update
        # bersamaan). Berkas -wal/-shm ikut memuat transkrip, jadi izinnya
        # dirapikan seperti store.db sendiri.
        c.execute("PRAGMA journal_mode=WAL")
        paths.restrict(f"{DB}-wal")
        paths.restrict(f"{DB}-shm")
    except sqlite3.DatabaseError:
        pass  # filesystem yang tidak mendukung WAL: tetap jalan seperti dulu
    c.execute(
        "CREATE TABLE IF NOT EXISTS messages("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " chat_id INTEGER NOT NULL, role TEXT NOT NULL,"
        " content TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    return c


@contextlib.contextmanager
def _db():
    """Connection for one unit of work, always closed afterwards.

    `with sqlite3.connect(...) as c` only wraps a transaction; it does not close
    the connection, so every call used to leave a file handle open until GC.

    Satu-satunya helper koneksi untuk seluruh paket (dipakai memory.py dan
    routines.py juga): jangan menambah `with _conn() as c` baru di modul lain.
    """
    c = _conn()
    try:
        with c:
            yield c
    finally:
        c.close()


async def call(fn, *args, **kwargs):
    """Run a blocking SQLite call in a worker thread.

    sqlite3 is synchronous: called straight from a coroutine it holds the event
    loop (no polling, no other chat) for the whole read/write, and in webhook
    mode several updates at once can collide into "database is locked".
    """
    return await asyncio.to_thread(fn, *args, **kwargs)


def add(chat_id: int, role: str, content: str) -> None:
    with _db() as c:
        c.execute(
            "INSERT INTO messages(chat_id, role, content) VALUES(?,?,?)",
            (chat_id, role, content[:20000]),
        )


def history(chat_id: int) -> list[tuple[str, str]]:
    """Newest-first trimmed to budget, returned oldest-first as (role, content)."""
    with _db() as c:
        rows = c.execute(
            "SELECT role, content FROM messages WHERE chat_id=? ORDER BY id DESC LIMIT ?",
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
    with _db() as c:
        c.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        _turns_table(c)
        c.execute("DELETE FROM turns WHERE chat_id=?", (chat_id,))


# Full agent turns (messages incl. tool calls/results, JSON) per chat; see
# transcript.py. Additive table: databases from older versions just gain it.
TURNS_KEPT = 60


def _turns_table(c: sqlite3.Connection) -> None:
    c.execute(
        "CREATE TABLE IF NOT EXISTS turns("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,"
        " messages TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    c.execute("CREATE INDEX IF NOT EXISTS turns_chat ON turns(chat_id, id)")


def add_turn(chat_id: int, messages_json: str) -> None:
    with _db() as c:
        _turns_table(c)
        c.execute("INSERT INTO turns(chat_id, messages) VALUES(?,?)", (chat_id, messages_json))
        c.execute(
            "DELETE FROM turns WHERE chat_id=? AND id NOT IN ("
            " SELECT id FROM turns WHERE chat_id=? ORDER BY id DESC LIMIT ?)",
            (chat_id, chat_id, TURNS_KEPT),
        )


def turns(chat_id: int, limit: int) -> list[str]:
    """Stored turns, newest first."""
    with _db() as c:
        _turns_table(c)
        rows = c.execute(
            "SELECT messages FROM turns WHERE chat_id=? ORDER BY id DESC LIMIT ?", (chat_id, limit)
        ).fetchall()
    return [r[0] for r in rows]


def _owner_table(c: sqlite3.Connection) -> None:
    # owner2 holds exactly one row (slot=1). The old `owner` table used uid as
    # PRIMARY KEY, so a second caller could insert a second "owner" silently.
    c.execute(
        "CREATE TABLE IF NOT EXISTS owner2("
        " slot INTEGER PRIMARY KEY CHECK(slot=1), uid INTEGER NOT NULL,"
        " username TEXT)"
    )
    # One-time migration from the old multi-row table.
    if not c.execute("SELECT 1 FROM owner2 LIMIT 1").fetchone():
        try:
            row = c.execute("SELECT id, username FROM owner ORDER BY id LIMIT 1").fetchone()
            if row:
                c.execute("INSERT OR IGNORE INTO owner2(slot,uid,username) VALUES(1,?,?)", row)
        except sqlite3.OperationalError:
            pass


def get_owner() -> int | None:
    with _db() as c:
        _owner_table(c)
        row = c.execute("SELECT uid FROM owner2 WHERE slot=1").fetchone()
    return row[0] if row else None


def set_owner(uid: int, username: str) -> None:
    """First claim wins — later callers are ignored."""
    with _db() as c:
        _owner_table(c)
        c.execute(
            "INSERT OR IGNORE INTO owner2(slot,uid,username) VALUES(1,?,?)",
            (uid, username),
        )


def _auth_fails_table(c: sqlite3.Connection) -> None:
    c.execute("CREATE TABLE IF NOT EXISTS auth_fails( uid INTEGER NOT NULL, ts REAL NOT NULL)")


def record_auth_fail(uid: int, now: float, window_s: float) -> None:
    """One failed /auth attempt; rows outside the rate-limit window are pruned."""
    with _db() as c:
        _auth_fails_table(c)
        c.execute("DELETE FROM auth_fails WHERE ts < ?", (now - window_s,))
        c.execute("INSERT INTO auth_fails(uid, ts) VALUES(?,?)", (uid, now))


def count_auth_fails(uid: int, window_s: float, now: float) -> int:
    with _db() as c:
        _auth_fails_table(c)
        c.execute("DELETE FROM auth_fails WHERE ts < ?", (now - window_s,))
        row = c.execute("SELECT COUNT(*) FROM auth_fails WHERE uid=?", (uid,)).fetchone()
    return row[0] if row else 0


def clear_auth_fails(uid: int) -> None:
    with _db() as c:
        _auth_fails_table(c)
        c.execute("DELETE FROM auth_fails WHERE uid=?", (uid,))


def is_authed(uid: int) -> bool:
    with _db() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS authed(id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        row = c.execute("SELECT 1 FROM authed WHERE id=?", (uid,)).fetchone()
    return row is not None


def set_authed(uid: int) -> None:
    with _db() as c:
        c.execute(
            "CREATE TABLE IF NOT EXISTS authed(id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP)"
        )
        c.execute("INSERT OR IGNORE INTO authed(id) VALUES(?)", (uid,))


# Turns being worked on (chat -> user text). Set when a message arrives,
# cleared once its reply is out; what remains at startup was cut off by a
# crash or restart and is reported to the chat (bot.notify_interrupted).
def _inflight_table(c: sqlite3.Connection) -> None:
    c.execute(
        "CREATE TABLE IF NOT EXISTS inflight("
        " chat_id INTEGER PRIMARY KEY, text TEXT NOT NULL,"
        " ts TEXT DEFAULT CURRENT_TIMESTAMP)"
    )


def inflight_begin(chat_id: int, text: str) -> None:
    with _db() as c:
        _inflight_table(c)
        c.execute(
            "INSERT OR REPLACE INTO inflight(chat_id, text) VALUES(?,?)", (chat_id, text[:2000])
        )


def inflight_end(chat_id: int) -> None:
    with _db() as c:
        _inflight_table(c)
        c.execute("DELETE FROM inflight WHERE chat_id=?", (chat_id,))


def inflight_all() -> list[tuple[int, str]]:
    with _db() as c:
        _inflight_table(c)
        return c.execute("SELECT chat_id, text FROM inflight ORDER BY ts").fetchall()
