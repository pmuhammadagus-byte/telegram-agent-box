"""Routines: prompts the agent runs on its own at a set time, then reports.

Supported `when` formats (case-insensitive, Indonesian aliases in brackets):

    in 30m | in 2h | in 1d          once, after a delay       (dalam 30m)
    at 2026-12-24 07:00             once, at a local time     (pada ...)
    every 15m | every 2h | every 1d repeating interval        (tiap / setiap)
    daily 07:00                     every day at a local time (harian)

Times are local to settings.TIMEZONE; stored as UTC epoch seconds.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from tgagent import store

logger = logging.getLogger(__name__)

MIN_INTERVAL_S = 5 * 60
MAX_PER_CHAT = 20
_UNITS = {"m": 60, "h": 3600, "d": 86400}
_DUR = r"(\d+)\s*([mhd])"


@dataclass
class Routine:
    id: int
    chat_id: int
    uid: int
    prompt: str
    kind: str  # once | every | daily
    spec: str  # seconds for every, "HH:MM" for daily, "" for once
    next_run: float


def _table(c: sqlite3.Connection) -> None:
    """Tabel routines; file-nya sama dengan store.db (lihat store._db)."""
    c.execute(
        "CREATE TABLE IF NOT EXISTS routines("
        " id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,"
        " uid INTEGER NOT NULL, prompt TEXT NOT NULL, kind TEXT NOT NULL,"
        " spec TEXT NOT NULL, next_run REAL NOT NULL, active INTEGER DEFAULT 1)"
    )


def _next_daily(hhmm: str, now: float, tz: ZoneInfo) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    local = datetime.fromtimestamp(now, tz)
    target = local.replace(hour=h, minute=m, second=0, microsecond=0)
    if target.timestamp() <= now:
        target = (local + timedelta(days=1)).replace(hour=h, minute=m, second=0, microsecond=0)
    return target.timestamp()


def parse_when(when: str, now: float, tz: ZoneInfo) -> tuple[str, str, float]:
    """Return (kind, spec, first_run_epoch) or raise ValueError with a hint."""
    w = " ".join(when.lower().split())
    w = re.sub(r"^(dalam)\b", "in", w)
    w = re.sub(r"^(pada)\b", "at", w)
    w = re.sub(r"^(tiap|setiap)\b", "every", w)
    w = re.sub(r"^(harian)\b", "daily", w)

    if m := re.fullmatch(rf"in {_DUR}", w):
        secs = int(m.group(1)) * _UNITS[m.group(2)]
        if secs <= 0:
            raise ValueError("durasi harus > 0")
        return "once", "", now + secs
    if m := re.fullmatch(r"at (\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})", w):
        dt = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
        if dt.timestamp() <= now:
            raise ValueError("waktu itu sudah lewat")
        return "once", "", dt.timestamp()
    if m := re.fullmatch(rf"every {_DUR}", w):
        secs = int(m.group(1)) * _UNITS[m.group(2)]
        if secs < MIN_INTERVAL_S:
            raise ValueError("interval minimal 5 menit")
        return "every", str(secs), now + secs
    if m := re.fullmatch(r"daily (\d{1,2}):(\d{2})", w):
        h, mi = int(m.group(1)), int(m.group(2))
        if h > 23 or mi > 59:
            raise ValueError("jam tidak valid")
        spec = f"{h:02d}:{mi:02d}"
        return "daily", spec, _next_daily(spec, now, tz)
    raise ValueError(
        "format waktu tidak dikenal. Pakai: 'in 30m', 'at 2026-12-24 07:00', "
        "'every 2h', atau 'daily 07:00'"
    )


def add(chat_id: int, uid: int, prompt: str, when: str, tz: ZoneInfo,
        now: float | None = None) -> Routine:
    prompt = prompt.strip()
    if not prompt:
        raise ValueError("isi tugas routine kosong")
    now = time.time() if now is None else now
    kind, spec, first = parse_when(when, now, tz)
    with store._db() as c:
        _table(c)
        n = c.execute(
            "SELECT COUNT(*) FROM routines WHERE chat_id=? AND active=1", (chat_id,)
        ).fetchone()[0]
        if n >= MAX_PER_CHAT:
            raise ValueError(f"maksimal {MAX_PER_CHAT} routine aktif per chat")
        cur = c.execute(
            "INSERT INTO routines(chat_id, uid, prompt, kind, spec, next_run) VALUES(?,?,?,?,?,?)",
            (chat_id, uid, prompt[:2000], kind, spec, first),
        )
        return Routine(cur.lastrowid, chat_id, uid, prompt, kind, spec, first)


def _row(r) -> Routine:
    return Routine(*r)


def active(chat_id: int) -> list[Routine]:
    with store._db() as c:
        _table(c)
        rows = c.execute(
            "SELECT id, chat_id, uid, prompt, kind, spec, next_run FROM routines"
            " WHERE chat_id=? AND active=1 ORDER BY next_run",
            (chat_id,),
        ).fetchall()
    return [_row(r) for r in rows]


def delete(chat_id: int, routine_id: int) -> bool:
    with store._db() as c:
        _table(c)
        cur = c.execute(
            "UPDATE routines SET active=0 WHERE chat_id=? AND id=? AND active=1",
            (chat_id, routine_id),
        )
        return cur.rowcount > 0


def due(now: float) -> list[Routine]:
    with store._db() as c:
        _table(c)
        rows = c.execute(
            "SELECT id, chat_id, uid, prompt, kind, spec, next_run FROM routines"
            " WHERE active=1 AND next_run<=? ORDER BY next_run",
            (now,),
        ).fetchall()
    return [_row(r) for r in rows]


def advance(r: Routine, now: float, tz: ZoneInfo) -> None:
    """Schedule the next run (missed runs are skipped, not replayed) or retire it."""
    with store._db() as c:
        _table(c)
        if r.kind == "once":
            c.execute("UPDATE routines SET active=0 WHERE id=?", (r.id,))
            return
        if r.kind == "every":
            step = int(r.spec)
            nxt = r.next_run + step
            if nxt <= now:
                nxt = now + step
        else:
            nxt = _next_daily(r.spec, now, tz)
        c.execute("UPDATE routines SET next_run=? WHERE id=?", (nxt, r.id))


def describe(r: Routine, tz: ZoneInfo) -> str:
    when = datetime.fromtimestamp(r.next_run, tz).strftime("%Y-%m-%d %H:%M")
    rule = {"once": "sekali", "daily": f"tiap hari {r.spec}"}.get(r.kind)
    if rule is None:
        secs = int(r.spec)
        rule = f"tiap {secs // 3600}j" if secs % 3600 == 0 else f"tiap {secs // 60}m"
    return f"#{r.id} [{rule}] berikutnya {when}: {r.prompt[:80]}"


RunFn = Callable[[Routine], Awaitable[None]]


async def tick(run: RunFn, tz: ZoneInfo, now: float | None = None) -> int:
    """Run every due routine once. Advances first, so a crash never loops."""
    now = time.time() if now is None else now
    ran = 0
    for r in due(now):
        advance(r, now, tz)
        try:
            await run(r)
        except Exception:
            logger.exception("routine #%s failed", r.id)
        ran += 1
    return ran


async def scheduler(run: RunFn, tz: ZoneInfo, stop: asyncio.Event, every_s: float = 30) -> None:
    while not stop.is_set():
        try:
            await tick(run, tz)
        except Exception:
            logger.exception("scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=every_s)
        except asyncio.TimeoutError:
            pass
