"""Pembatas anti-loop untuk pemanggilan tool.

Temuan 17 Des 2026: satu pertanyaan pemilik membuat bot memanggil konektor
GitHub sekitar dua belas kali dengan argumen yang sama. Setiap pengulangan itu
memakai satu permintaan ke model, dan batas bawaan pydantic-ai (request_limit
50) akhirnya habis sebelum ada jawaban: pemilik menerima pesan galat teknis.

Dua pagar, keduanya per giliran (satu pesan pemilik), bukan per percakapan:
pemilik selalu boleh meminta hal yang sama lagi di pesan berikutnya.

- Tool + argumen yang sama dipanggil lebih dari TOOL_REPEAT_LIMIT kali
  (default 3): panggilan berikutnya TIDAK dijalankan. Model menerima teks
  penolakan yang menyuruhnya memakai hasil yang sudah ada atau ganti
  pendekatan, bukan mengulang lagi.
- Total panggilan tool dalam satu giliran melewati TOOL_CALL_LIMIT (default
  60; 0 = tanpa batas): semua panggilan berikutnya ditolak dengan alasan yang
  sama supaya giliran berakhir dengan laporan, bukan dengan request_limit.

Pagar ini tidak melemahkan apa pun: yang ditolak adalah pengulangan, bukan
pemeriksaan keamanan. Panggilan yang ditolak juga tidak "diam-diam" hilang -
ia masuk audit log (outcome 'ditolak: ...') dan catatan progres pemilik.

Pemanggilan di luar giliran chat (CLI, cron, tes) tidak dibatasi; di sana tidak
ada model yang bisa terjebak mengulang.
"""

from __future__ import annotations

import json
from typing import Any

from tgagent import config, policy, runtime

# Dipakai kalau .env tidak menyebutnya (lihat README, tabel setting).
REPEAT_LIMIT = 3
TOTAL_LIMIT = 60

# Kalimat untuk pemilik: tanpa nama tool, tanpa parameter (lihat humanize).
OWNER_NOTE = "berhenti mengulang langkah yang sama"


def _fingerprint(name: str, args: Any) -> str:
    """Nama + argumen sebagai teks stabil, supaya dua panggilan yang benar-benar
    sama terhitung sama dan dua panggilan berbeda tidak."""
    try:
        blob = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    except Exception:  # noqa: BLE001 - argumen aneh tidak boleh mematikan tool
        blob = repr(args)
    return f"{name} {blob}"


def _limits() -> tuple[int, int]:
    repeat = config.int_setting("TOOL_REPEAT_LIMIT", REPEAT_LIMIT, minimum=2)
    total = config.int_setting("TOOL_CALL_LIMIT", TOTAL_LIMIT, minimum=0)
    return repeat, max(0, total)


def seen(turn) -> int:
    """Berapa panggilan tool sudah dijalankan di giliran ini (untuk laporan)."""
    return sum(turn.tool_calls.values())


def guard(name: str, args: Any = None) -> str:
    """'' berarti panggilan boleh dijalankan (dan langsung dihitung).

    Selain itu: teks penolakan untuk model, sekaligus alasan yang masuk audit
    log. Fungsi ini juga menambah catatan progres pemilik ketika menolak.
    """
    turn = runtime.current.get()
    if turn is None:
        return ""
    key = _fingerprint(name, args or {})
    used = turn.tool_calls.get(key, 0)
    repeat, total = _limits()
    stop = ""
    if used >= repeat:
        stop = (
            f"{name} dengan argumen yang sama sudah dijalankan {used} kali di giliran ini dan "
            f"hasilnya sudah ada di riwayat di atas. Jangan ulangi lagi: pakai hasil itu, ubah "
            f"argumennya, atau ganti pendekatan. Kalau ada yang menghalangi, sebutkan penghalangnya "
            f"kepada pemilik dan hentikan langkah ini."
        )
    elif total and seen(turn) >= total:
        stop = (
            f"Giliran ini sudah memakai {seen(turn)} panggilan tool, batasnya TOOL_CALL_LIMIT="
            f"{total}. Berhenti membuka langkah baru: rangkum apa yang sudah didapat, sebutkan "
            f"yang belum selesai, dan jawab pemilik sekarang."
        )
    if stop:
        _refuse(name, args, stop)
        return stop
    turn.tool_calls[key] = used + 1
    return ""


def _refuse(name: str, args: Any, why: str) -> None:
    """Satu baris audit + satu catatan progres, sekali per penolakan."""
    turn = runtime.current.get()
    if turn is not None and OWNER_NOTE not in turn.steps:
        turn.steps.append(OWNER_NOTE)
    policy.audit(name, args if isinstance(args, dict) else {}, f"ditolak: {why}", 0)


def guard_toolset(inner):
    """Bungkus toolset konektor (MCP) dengan pagar yang sama.

    Tool konektor tidak lewat decorator `toolcore._logged`, jadi tanpa pembungkus
    ini pagar di atas hanya berlaku untuk tool bawaan - persis kasus GitHub yang
    memicu temuan ini (tool-nya dari konektor MCP). `call_tool` adalah satu-satunya
    jalur eksekusi tool di pydantic-ai, jadi penolakan di situ pasti terpakai.
    """
    from pydantic_ai.toolsets import AbstractToolset

    class Guarded(AbstractToolset):
        @property
        def id(self) -> str | None:
            return getattr(inner, "id", None)

        def __getattr__(self, item: str):
            # Atribut lain (mis. `prefix`, `wrapped`, `_executes_tools` milik
            # toolset asli) diteruskan apa adanya: pembungkusan ini hanya
            # menyisipkan pagar di jalur pemanggilan tool, bukan mengubah
            # toolset-nya.
            return getattr(inner, item)

        async def get_tools(self, *args, **kwargs):
            return await inner.get_tools(*args, **kwargs)

        async def get_instructions(self, *args, **kwargs):
            return await inner.get_instructions(*args, **kwargs)

        async def call_tool(self, *args, **kwargs):
            name = args[0] if args else kwargs.get("name", "")
            tool_args = args[1] if len(args) > 1 else kwargs.get("tool_args") or {}
            stop = guard(str(name), tool_args)
            if stop:
                return f"ERROR: {stop}"
            return await inner.call_tool(*args, **kwargs)

        async def for_run(self, ctx):
            return guard_toolset(await inner.for_run(ctx))

        async def __aenter__(self):
            await inner.__aenter__()
            return self

        async def __aexit__(self, *args):
            return await inner.__aexit__(*args)

    return Guarded()
