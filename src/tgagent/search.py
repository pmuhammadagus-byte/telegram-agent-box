"""Pencarian web yang tidak menumbangkan satu giliran hanya karena hasilnya kosong.

`ddgs` (mesin di balik pencarian DuckDuckGo) melempar
`DDGSException("No results found.")` ketika sebuah kueri tidak menemukan apa pun
(ddgs 9.16.1, `ddgs/ddgs.py:224`). Tool pencarian bawaan pydantic-ai
(`pydantic_ai.common_tools.duckduckgo`) tidak menangkapnya, sehingga dulu:

* seluruh giliran mati dengan "Maaf, terjadi error dari luar: DDGSException -
  No results found..", padahal kredensial, MODEL, dan base URL sehat; dan
* pesan yang tampil menyuruh pemilik memeriksa API key lewat `tgagent doctor`,
  saran yang menyesatkan karena yang gagal hanya pencariannya.

Modul ini menggantinya dengan tiga perilaku yang benar:
1. hasil kosong = jawaban biasa ("tidak ada hasil ditemukan untuk: ..."), bukan
   galat yang menggagalkan giliran;
2. sebelum menyerah, pencarian dicoba sekali lagi ke gugus mesin lain, supaya
   rate limit satu penyedia tidak langsung menjadi "tidak ada hasil";
3. galat teknis dilaporkan sebagai galat pencarian, tanpa saran kredensial.

Tidak ada batas keamanan yang dilonggarkan di sini: modul ini hanya mengubah
cara hasil pencarian disampaikan ke model, bukan izin atau sandbox.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# Jumlah hasil per pencarian: sama dengan tool pydantic-ai yang digantikan.
MAX_RESULTS = 5

# Percobaan pertama memakai bawaan `ddgs` ("auto" = semua mesinnya). Percobaan
# kedua menyasar mesin lain: nama mesin yang tidak ada atau dinonaktifkan di
# versi `ddgs` yang terpasang hanya memunculkan peringatan di sana (lalu jatuh
# kembali ke "auto"), bukan galat, jadi daftar ini aman menua.
BACKENDS: tuple[str, ...] = ("auto", "brave,mojeek,startpage")

# Jeda sebelum percobaan kedua: rate limit penyedia biasanya sembuh dalam
# hitungan detik. Tes menyetel ini ke 0 supaya suite tidak menunggu.
RETRY_DELAY_S = 2.0

NO_RESULTS = "Tidak ada hasil ditemukan untuk: {query}."
UNAVAILABLE = (
    "Pencarian web sedang tidak bisa dipakai ({reason}). Ini gangguan pada layanan "
    "pencarian, bukan pada kredensial atau model: jawab dari pengetahuanmu sendiri dan "
    "sebutkan bahwa pencarian web gagal."
)


def is_no_results(exc: BaseException) -> bool:
    """`DDGSException("No results found.")`: pencarian jalan, hasilnya memang kosong.

    Ini bukan galat. ddgs memakai satu kelas pengecualian untuk dua hal berbeda:
    "tidak ada hasil" dan kegagalan teknis, jadi pesannya yang membedakan.
    """
    return "no results" in str(exc).lower()


# Kredensial yang ikut tercetak di URL di dalam pesan galat (mis. proksi
# `http://user:sandi@host`): jangan pernah diteruskan ke chat atau log.
_CREDENTIAL_IN_URL = re.compile(r"://[^\s/@:]+:[^\s/@]+@")


def _reason(exc: BaseException) -> str:
    """Sebab singkat untuk dibaca: kelas galat + pesan satu baris, dipotong."""
    text = _CREDENTIAL_IN_URL.sub("://[RAHASIA]@", " ".join(str(exc).split()))
    if len(text) > 120:
        text = text[:119] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _attempt(query: str, backend: str) -> tuple[list[dict[str, Any]], BaseException | None]:
    """Satu percobaan pencarian -> (hasil, galat). Tidak pernah melempar."""
    try:
        from ddgs import DDGS

        with DDGS() as client:
            found = client.text(query, max_results=MAX_RESULTS, backend=backend)
        return list(found or []), None
    except Exception as exc:  # noqa: BLE001 - galat pencarian jadi catatan, bukan giliran mati
        return [], exc


def _format(query: str, results: list[dict[str, Any]]) -> str:
    """Hasil pencarian -> teks ringkas untuk model (judul, alamat, ringkasan)."""
    lines = [f"Hasil pencarian untuk: {query}"]
    for i, item in enumerate(results[:MAX_RESULTS], 1):
        title = " ".join(str(item.get("title", "")).split())
        url = " ".join(str(item.get("href") or item.get("url") or "").split())
        body = " ".join(str(item.get("body", "")).split())[:300]
        lines.append(f"{i}. {title}\n   {url}\n   {body}".rstrip())
    return "\n".join(lines)


async def web_search(query: str) -> str:
    """Cari di web dan kembalikan hasil teratas (judul, alamat, ringkasan).

    Hasil kosong bukan galat: balasannya berbunyi "tidak ada hasil ditemukan".
    Sebelum menyerah, pencarian diulang sekali dengan mesin pencari lain.
    """
    query = " ".join(str(query or "").split())
    if not query:
        return "Pencarian tidak dijalankan: kueri kosong."
    last_error: BaseException | None = None
    for i, backend in enumerate(BACKENDS):
        if i and RETRY_DELAY_S:
            await asyncio.sleep(RETRY_DELAY_S)
        found, err = await asyncio.to_thread(_attempt, query, backend)
        if found:
            return _format(query, found)
        if err is None or is_no_results(err):
            # Pencariannya jalan, hasilnya memang kosong. Percobaan terakhir
            # yang menentukan: kosong di percobaan terakhir = "tidak ada hasil".
            last_error = None
            continue
        last_error = err
        logger.warning(
            "pencarian web gagal di percobaan %d/%d (%s)", i + 1, len(BACKENDS), _reason(err)
        )
    if last_error is not None:
        return UNAVAILABLE.format(reason=_reason(last_error))
    return NO_RESULTS.format(query=query)
