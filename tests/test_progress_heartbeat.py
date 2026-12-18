"""Regression 17 Des: kabar progres harus cepat dan menutupi seluruh turn.

Keluhan pemilik: bot terasa menggantung. Penyebab yang bisa diperbaiki dari
kode: catatan progres pertama baru 60 detik (padahal dari log 17 Des satu
panggilan model saja 49 detik) dan berhenti setelah 3 catatan, jadi sisa turn
senyap sampai 15 menit.
"""

import inspect

import tgagent.agent as agent_mod
import tgagent.bot as bot_mod


def _defaults() -> dict:
    sig = inspect.signature(bot_mod._progress_after)
    return {
        name: p.default
        for name, p in sig.parameters.items()
        if p.default is not inspect.Parameter.empty
    }


def test_first_note_comes_early_and_carries_elapsed_time():
    """Catatan pertama tidak menunggu satu menit, dan menyebut durasi berjalan."""
    assert _defaults()["delay_s"] <= 25
    src = inspect.getsource(bot_mod._progress_after)
    assert "_elapsed_text" in src
    assert "sudah " in src  # pemilik bisa bedakan "model lambat" vs "bot nyangkut"


def test_cadence_covers_the_whole_worst_case():
    """Jumlah catatan cukup sampai WORST_CASE_S; bukan berhenti di 3 seperti dulu."""
    p = _defaults()
    covered = (
        p["delay_s"]
        + p["every_s"] * (p["slow_after"] - 1)
        + p["slow_every_s"] * (p["max_notes"] - p["slow_after"])
    )
    assert covered >= agent_mod.WORST_CASE_S, covered
    assert p["max_notes"] > 3
    assert p["slow_every_s"] >= p["every_s"]  # makin lama makin jarang, bukan spam


def test_worst_case_covers_every_attempt_within_fifteen_minutes():
    """Anggaran terburuk = turn penuh + percobaan ulang karena menggantung +
    percobaan ketiga untuk jawaban kosong/terpotong. Angka inilah yang dijanjikan
    kabar progres ke pemilik, jadi harus mencakup ketiganya (dulu cuma dua)."""
    assert agent_mod.WORST_CASE_S == agent_mod.AGENT_TIMEOUT_S + 2 * agent_mod.RETRY_TIMEOUT_S
    assert agent_mod.WORST_CASE_S <= 15 * 60
