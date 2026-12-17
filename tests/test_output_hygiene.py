"""Kebersihan output: yang dibaca pemilik tidak boleh memuat nama tool,
parameter, atau jejak pemanggilan tool.

Temuan 16 Des 2026: chat menerima "Masih dikerjakan. Langkah terakhir:
github_api /repos/pmuhammadagus-byte/car-racer/page" empat kali. Uji di sini
mengunci sifat itu di tiga lapis: kalimat langkah (humanize.step), aturan
verifikasi (verify._tool_leaks), dan jaring pengaman di jalur kirim.
"""

import re

from pydantic_ai.messages import ModelResponse, TextPart

from tgagent import agent, bot, humanize, runtime, verify
from tgagent.verify import Call

LEAK = "github_api /repos/pmuhammadagus-byte/car-racer/page"
SAMPLE_ARGS = {
    "path": "shop/app.js",
    "file": "body.md",
    "pattern": "showOrder",
    "command": "git log",
    "url": "https://api.github.com/repos/a/b/pages",
    "name": "github",
    "source": "owner/repo",
    "key": "tugas",
    "task": "cek repo",
    "when": "07:00",
    "title": "Laporan",
}


def _has_tool_name(text: str) -> list[str]:
    return sorted(
        n for n in humanize.tool_names() if re.search(rf"(?<![\w.]){re.escape(n)}(?![\w])", text)
    )


# ---- lapis 1: kalimat langkah -------------------------------------------------


def test_every_tool_has_a_human_sentence():
    """Tidak ada satu pun tool yang langkahnya memuat nama tool atau argumen."""
    for name in sorted(humanize.tool_names()):
        text = humanize.step(name, SAMPLE_ARGS)
        assert text and text[0].islower(), name
        assert not _has_tool_name(text), (name, text)
        assert not re.search(r"[{}=]|\w\(", text), (name, text)


def test_github_endpoint_becomes_a_readable_phrase():
    text = humanize.step("github_api", {"path": "/repos/pmuhammadagus-byte/car-racer/pages"})
    assert text == "mengakses GitHub repo pmuhammadagus-byte/car-racer"
    assert "/repos/" not in text


def test_step_detail_is_sanitized_and_short():
    text = humanize.step("read_file", {"path": "a" * 200 + "/rahasia\n\n</script>"})
    assert len(text) < 70 and "\n" not in text and "<" not in text


def test_steps_text_notes_skipped_older_steps():
    steps = ["membaca file a.py", "mengubah file a.py", "menjalankan test"]
    out = humanize.steps_text(steps, limit=2)
    assert out == "(1 langkah sebelumnya), mengubah file a.py, menjalankan test"


# ---- lapis 2: aturan verifikasi ----------------------------------------------


def _kinds(reply, calls=(), **kw):
    return [p.kind for p in verify.check(reply, list(calls), **kw)]


def test_tool_names_in_a_reply_are_flagged():
    problems = verify.check("Masih dikerjakan. Langkah terakhir: " + LEAK, [])
    assert [p.kind for p in problems] == ["tool_leak"]
    assert "github_api" in problems[0].retry  # model diberi tahu apa yang bocor
    assert _kinds("Saya jalankan read_file lalu edit_file.") == ["tool_leak"]


def test_one_word_tool_names_only_count_as_arguments():
    assert _kinds("Saya pakai grep(x) untuk mencari.") == ["tool_leak"]
    # kata sehari-hari yang kebetulan nama tool tetap boleh dipakai
    assert _kinds("Saya grep dulu kata showOrder di kode itu.") == []


def test_tool_call_traces_are_flagged():
    assert _kinds('ToolCallPart(name="read_file")') == ["tool_leak"]


def test_owner_may_ask_about_tool_names():
    """Pemilik sendiri yang menyebut nama tool: itu pertanyaan sah soal
    kapabilitas bot, jadi tidak dituduh bocor."""
    assert _kinds("Tool read_file ada di daftar tool-nya.", prompt="read_file bisa apa?") == []
    # nama itu juga sah bila muncul dari keluaran tool yang dibacanya
    calls = [Call("pytest", {}, True, "tests/test_output_hygiene.py::read_file ok")]
    assert _kinds("Di keluaran test ada read_file.", calls) == []


def test_retry_text_tells_the_model_to_use_human_words():
    problems = verify.check("Langkah terakhir: " + LEAK, [], prompt="publish repo")
    msg = verify.retry_message(problems)
    assert "bahasa manusia" in msg and "langkah terakhir" in msg
    assert verify.patch("Langkah terakhir: " + LEAK, problems).endswith(
        "(Catatan: detail teknis langkah tadi tidak ditampilkan.)"
    )


# ---- lapis 3: jaring pengaman di jalur kirim ---------------------------------


async def test_progress_note_never_names_tools(monkeypatch):
    """Bahkan kalau data langkahnya mentah (bug 16 Des), yang terkirim ke chat
    tetap kalimat manusia."""
    sent = []

    async def send(text):
        sent.append(text)

    turn = runtime.Turn(chat_id=1, user_id=1, send=send)
    turn.steps.extend([LEAK, "read_file shop/app.js"])
    token = runtime.current.set(turn)
    try:
        await bot._progress_after(1, send, delay_s=0, every_s=0, max_notes=1)
    finally:
        runtime.current.reset(token)
    assert len(sent) == 1
    assert sent[0].startswith("Masih saya kerjakan, langkah terakhir: ")
    assert not _has_tool_name(sent[0]) and "/repos/" not in sent[0]


async def test_send_text_scrubs_before_telegram():
    seen = []

    async def send(chunk, **kw):
        seen.append(chunk)

    await bot._send_text(send, f"Langkah terakhir: {LEAK}\n`read_file` selesai.", prompt="halo")
    text = " ".join(seen)
    assert not _has_tool_name(text) and "/repos/" not in text


async def test_agent_reply_with_tool_call_junk_is_cleaned(scripted):
    """Model tetap bisa menulisnya (sudah 2 kali ditolak verifikasi): pemilik
    tidak boleh melihatnya sama sekali."""
    junk = (
        f"Masih dikerjakan. Langkah terakhir: {LEAK}, read_file shop/app.js.\n"
        'ToolCallPart(name="write_file")'
    )
    scripted(lambda m, i: ModelResponse(parts=[TextPart(junk)]))
    reply = await agent.run_agent("publish repo car-racer", history=[])
    assert not _has_tool_name(reply)
    assert "/repos/" not in reply and "ToolCallPart" not in reply
    assert "Masih dikerjakan" in reply  # isinya tetap sampai, cuma bersih


async def test_final_reply_keeps_asking_owner_about_tools(scripted):
    scripted(
        lambda m, i: ModelResponse(
            parts=[TextPart("Tool read_file ada, dan dipakai untuk membaca.")]
        )
    )
    reply = await agent.run_agent("tool read_file itu buat apa?", history=[])
    assert "read_file" in reply  # pemilik memang menanyakannya


async def test_timeout_reply_lists_human_steps():
    calls = [
        Call("list_dir", {"path": "shop"}, True, "app.js"),
        Call("bash", {"command": "git log"}, True, "exit=0\nabc"),
    ]
    out = agent._timeout_reply(calls)
    assert "melihat isi folder shop" in out and "menjalankan perintah di sandbox" in out
    assert not _has_tool_name(out)


def test_scrub_keeps_real_file_paths_as_evidence():
    """Audit 2026-12-18: begitu ada nama tool yang disensor, scrub ikut
    menghapus semua path mirip endpoint, termasuk path berkas absolut yang justru
    dipakai sebagai bukti."""
    from tgagent import humanize

    text = (
        "Sudah saya ubah read_file: /home/agus/proyek/app.py dan laporan di "
        "/home/agus/proyek/data.json"
    )
    out = humanize.scrub(text)
    assert "/home/agus/proyek/app.py" in out
    assert "/home/agus/proyek/data.json" in out


def test_scrub_still_drops_api_endpoints():
    from tgagent import humanize

    out = humanize.scrub("Saya panggil read_file lalu /repos/owner/repo/pages")
    assert "/repos/owner/repo/pages" not in out
