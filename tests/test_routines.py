from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tgagent import routines

TZ = ZoneInfo("Asia/Jakarta")
# Mon 2026-12-07 10:00 WIB
NOW = datetime(2026, 12, 7, 10, 0, tzinfo=TZ).timestamp()


@pytest.mark.parametrize(
    "when,kind,offset",
    [
        ("in 30m", "once", 1800),
        ("dalam 2h", "once", 7200),
        ("every 15m", "every", 900),
        ("setiap 1d", "every", 86400),
        ("daily 11:30", "daily", 5400),
        ("harian 09:00", "daily", 23 * 3600),  # already passed today -> tomorrow
        ("at 2026-12-07 12:00", "once", 7200),
        ("pada 2026-12-08 10:00", "once", 86400),
    ],
)
def test_parse_when(when, kind, offset):
    k, _, first = routines.parse_when(when, NOW, TZ)
    assert k == kind
    assert first - NOW == offset


@pytest.mark.parametrize(
    "bad", ["every 1m", "daily 25:00", "at 2026-12-01 10:00", "besok", "in 0m"]
)
def test_parse_when_rejects(bad):
    with pytest.raises(ValueError):
        routines.parse_when(bad, NOW, TZ)


async def test_tick_runs_due_once_and_retires():
    r = routines.add(99, 1, "ringkas berita", "in 30m", TZ, now=NOW)
    ran = []

    async def run(x):
        ran.append(x.id)

    assert await routines.tick(run, TZ, now=NOW + 60) == 0
    assert await routines.tick(run, TZ, now=NOW + 1800) == 1
    assert await routines.tick(run, TZ, now=NOW + 3600) == 0
    assert ran == [r.id]
    assert routines.active(99) == []


async def test_repeating_skips_missed_runs_and_survives_errors():
    r = routines.add(99, 1, "laporan", "every 1h", TZ, now=NOW)

    async def boom(x):
        raise RuntimeError("llm down")

    # Bot was off for 5 hours: runs once, next run is an hour from now.
    assert await routines.tick(boom, TZ, now=NOW + 5 * 3600 + 10) == 1
    (left,) = routines.active(99)
    assert left.id == r.id
    assert left.next_run == NOW + 6 * 3600 + 10


async def test_daily_advances_to_next_day():
    routines.add(99, 1, "pagi", "daily 07:00", TZ, now=NOW)
    first = routines.active(99)[0].next_run
    await routines.tick(lambda x: _noop(), TZ, now=first + 5)
    assert routines.active(99)[0].next_run == first + 86400


async def _noop():
    return None


def test_delete_is_per_chat_and_limit():
    r = routines.add(99, 1, "a", "every 1h", TZ, now=NOW)
    assert not routines.delete(100, r.id)
    assert routines.delete(99, r.id)
    for _ in range(routines.MAX_PER_CHAT):
        routines.add(5, 1, "x", "every 1h", TZ, now=NOW)
    with pytest.raises(ValueError):
        routines.add(5, 1, "x", "every 1h", TZ, now=NOW)


def test_describe():
    r = routines.add(99, 1, "cek harga", "daily 07:00", TZ, now=NOW)
    assert (
        routines.describe(r, TZ)
        == "#%d [tiap hari 07:00] berikutnya 2026-12-08 07:00: cek harga" % r.id
    )
