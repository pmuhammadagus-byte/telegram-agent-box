"""Pencarian web: hasil kosong bukan galat, ada percobaan ulang ke mesin lain,
dan pesan galatnya tidak lagi menyalahkan kredensial.

Laporan pemilik 17 Des 2026: bot membalas "Maaf, terjadi error dari luar:
DDGSException - No results found.. Kalau berulang, cek API key / MODEL / base URL
dengan: tgagent doctor" dan "Yang sudah dikerjakan sebelum gagal: mengerjakan
langkah internal (gagal)" - padahal kredensial, MODEL, dan base URL sehat: yang
kosong hanya hasil pencariannya. Tiga perilaku di berkas ini yang mengunci
perbaikannya.
"""

import re

import pytest
from ddgs.exceptions import DDGSException

from tgagent import search
from tgagent.verify import Call

NO_RESULTS_UPSTREAM = "No results found."


def _boom(query, kw):
    """Tiruan ddgs 9.16.1 untuk kueri tanpa hasil (ddgs/ddgs.py:224)."""
    raise DDGSException(NO_RESULTS_UPSTREAM)


def _results(*titles):
    return [
        {"title": t, "href": f"https://example.test/{i}", "body": f"ringkasan {t}"}
        for i, t in enumerate(titles)
    ]


@pytest.fixture
def fake_ddgs(monkeypatch):
    """Klien ddgs palsu; mengembalikan daftar panggilan (kueri + backend)."""
    calls: list[dict] = []

    def install(behaviour):
        class FakeDDGS:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def text(self, query, **kw):
                calls.append({"query": query, **kw})
                return behaviour(query, kw)

        import ddgs

        # `_attempt` mengimpor DDGS saat dipanggil, jadi menambal modulnya cukup.
        monkeypatch.setattr(ddgs, "DDGS", FakeDDGS)
        monkeypatch.setattr(search, "RETRY_DELAY_S", 0.0)
        return calls

    return install


# ---- 1. hasil kosong = jawaban biasa, bukan galat ------------------------------


async def test_empty_result_is_an_answer_not_an_exception(fake_ddgs):
    """`DDGSException("No results found.")` = tidak ada hasil, bukan galat."""
    fake_ddgs(_boom)
    assert await search.web_search("berita ai terbaru") == (
        "Tidak ada hasil ditemukan untuk: berita ai terbaru."
    )


async def test_empty_result_is_never_an_exception_for_any_ddgs_message(fake_ddgs):
    """ddgs memakai satu kelas pengecualian untuk kosong dan untuk gagal teknis."""
    for message in ("No results found.", "no results found", "NO RESULTS FOUND."):
        fake_ddgs(lambda query, kw, m=message: (_ for _ in ()).throw(DDGSException(m)))
        assert "tidak ada hasil ditemukan" in (await search.web_search("kueri")).lower()


async def test_an_empty_query_is_answered_without_calling_ddgs(fake_ddgs):
    calls = fake_ddgs(_boom)
    assert await search.web_search("   ") == "Pencarian tidak dijalankan: kueri kosong."
    assert calls == []


# ---- 2. percobaan ulang / fallback ke mesin pencari lain ----------------------


async def test_retry_uses_another_engine_before_giving_up(fake_ddgs):
    """Kosong di mesin pertama: dicoba lagi ke gugus mesin lain."""

    def behaviour(query, kw):
        if kw.get("backend") == search.BACKENDS[0]:
            raise DDGSException(NO_RESULTS_UPSTREAM)
        return _results("Hasil dari mesin lain")

    calls = fake_ddgs(behaviour)
    out = await search.web_search("berita ai")
    assert [c["backend"] for c in calls] == list(search.BACKENDS)
    assert "Hasil dari mesin lain" in out
    assert "https://example.test/0" in out


async def test_a_technical_failure_also_triggers_the_fallback(fake_ddgs):
    """Rate limit satu penyedia bukan alasan menyerah: coba mesin lain dulu."""

    def behaviour(query, kw):
        if kw.get("backend") == search.BACKENDS[0]:
            raise DDGSException("RatelimitException: too many requests")
        return _results("Hasil kedua")

    calls = fake_ddgs(behaviour)
    out = await search.web_search("berita ai")
    assert len(calls) == 2
    assert "Hasil kedua" in out


async def test_results_from_the_first_attempt_skip_the_retry(fake_ddgs):
    calls = fake_ddgs(lambda query, kw: _results("Pertama"))
    assert "Pertama" in await search.web_search("berita ai")
    assert len(calls) == 1


async def test_empty_on_the_last_attempt_stays_a_plain_no_results(fake_ddgs):
    """Percobaan pertama gagal teknis, percobaan terakhir kosong: itu bukan
    'alat rusak', melainkan 'tidak ada hasil' - jawaban yang wajar."""

    def behaviour(query, kw):
        if kw.get("backend") == search.BACKENDS[0]:
            raise OSError("connection reset")
        return []

    fake_ddgs(behaviour)
    assert await search.web_search("kueri sunyi") == (
        "Tidak ada hasil ditemukan untuk: kueri sunyi."
    )


# ---- 3. kategori galat: tanpa saran kredensial --------------------------------


async def test_search_failure_text_never_advises_credentials(fake_ddgs):
    def behaviour(query, kw):
        raise DDGSException("HTTP 503 - service unavailable")

    fake_ddgs(behaviour)
    out = await search.web_search("berita ai")
    assert "Pencarian web sedang tidak bisa dipakai" in out
    assert "HTTP 503" in out
    low = out.lower()
    assert "doctor" not in low and "api key" not in low and "base url" not in low


async def test_the_reason_masks_credentials_in_a_url(fake_ddgs):
    """Pesan galat penerusan bisa memuat URL proksi berisi sandi; jangan diteruskan."""

    def behaviour(query, kw):
        raise OSError("proxy http://user:rahasia@proxy.test:8080 refused")

    fake_ddgs(behaviour)
    out = await search.web_search("berita ai")
    assert "rahasia" not in out and "[RAHASIA]@" in out


def test_error_reply_for_a_tool_failure_does_not_advise_credentials():
    """Balasan giliran yang gagal karena tool: bukan soal kredensial."""
    from tgagent import agent

    reply = agent._error_reply(DDGSException(NO_RESULTS_UPSTREAM))
    assert "perkakas internal" in reply
    assert "tgagent doctor" not in reply
    assert "cek API key / MODEL / base URL" not in reply


def test_error_reply_for_a_model_failure_still_advises_credentials():
    """Saran kredensial tetap ada di tempatnya: galat model/konfigurasi."""
    from pydantic_ai.exceptions import ModelHTTPError

    from tgagent import agent

    reply = agent._error_reply(
        ModelHTTPError(status_code=401, model_name="openai:gpt-4o", body=None)
    )
    assert "API key" in reply and "tgagent doctor" in reply


def test_tool_failure_categories_do_not_swallow_model_or_limit_errors():
    from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded

    from tgagent import agent

    assert agent._tool_failure(DDGSException(NO_RESULTS_UPSTREAM)) is True
    assert agent._tool_failure(OSError("connection reset")) is True
    assert agent._tool_failure(ModelHTTPError(status_code=503, model_name="m", body=None)) is False
    assert agent._tool_failure(UsageLimitExceeded("batas giliran")) is False


# ---- 4. sampai ke pemilik ------------------------------------------------------


def test_failed_search_step_reads_as_a_human_sentence():
    """Dulu tercetak "mengerjakan langkah internal (gagal)"; sekarang jelas."""
    from tgagent import humanize, verify

    assert humanize.step("web_search", {"query": "berita ai"}) == 'mencari di web "berita ai"'
    summary = verify.human_summary([Call("web_search", {"query": "berita ai"}, False, "kosong")])
    assert summary == 'mencari di web "berita ai" (gagal)'


async def test_the_turn_answers_even_when_the_search_finds_nothing(scripted, fake_ddgs):
    """Bukti ujung-ke-ujung: giliran TIDAK mati dan tidak menuduh kredensial."""
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

    from tgagent import agent

    fake_ddgs(_boom)
    seen = []

    def model(messages, info):
        seen.append(messages[-1])
        if len(seen) == 1:
            return ModelResponse(parts=[ToolCallPart("web_search", {"query": "berita ai"})])
        tool_output = "".join(
            getattr(p, "content", "")
            for p in seen[-1].parts
            if type(p).__name__ == "ToolReturnPart"
        )
        return ModelResponse(parts=[TextPart(f"Untuk pemilik: {tool_output}")])

    scripted(model)
    reply = await agent.run_agent("cari berita ai terbaru", [])
    assert "Tidak ada hasil ditemukan untuk: berita ai" in reply
    assert not re.search(r"DDGSException|doctor|API key|error dari luar", reply)


async def test_the_search_tool_is_registered_under_its_own_name(monkeypatch):
    """Nama tool tetap `web_search` (sama dengan backend Exa) dan tidak melempar
    hanya karena ddgs tidak bisa diimpor."""
    import ddgs

    monkeypatch.setattr(ddgs, "DDGS", None)
    monkeypatch.setattr(search, "BACKENDS", ("auto",))  # satu percobaan saja
    out = await search.web_search("berita ai")
    assert "Pencarian web sedang tidak bisa dipakai" in out


def test_duckduckgo_backend_registers_our_tool_not_the_pydantic_one():
    from tgagent.agent import _search_tool
    from tgagent.config import Settings

    tool = _search_tool(Settings(validate=False))[0]
    assert tool.name == "web_search"
    assert tool.function is search.web_search
