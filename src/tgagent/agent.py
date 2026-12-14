import asyncio
import logging
import re

logger = logging.getLogger(__name__)

from pydantic_ai import Agent  # noqa: E402

from tgagent import tools  # noqa: E402
from tgagent.config import Settings  # noqa: E402

# Sent as `instructions` on every model request. pydantic-ai drops a
# `system_prompt` whenever message_history is passed, and the bot always passes
# one, so the old system prompt never reached the model at all.
SYSTEM_PROMPT = """Kamu asisten engineer senior milik pemilik bot ini, lewat Telegram, di mesin Linux.
Cerdas, luwes, jujur. Pahami maksud user, bukan cuma kata-katanya.

CARA BERPIKIR
- Pesan terakhir user = tugasmu sekarang. Riwayat hanya konteks; jangan ulang jawaban lama.
- Maksud jelas: langsung kerjakan sampai selesai, pakai tool. Jangan minta izin untuk
  langkah yang bisa dibatalkan (baca, cari, edit di sandbox, jalankan test).
- Maksud ambigu dan salah tebak mahal: tanya SATU pertanyaan singkat, atau ask_choice.
  Kalau tebakan wajar murah: kerjakan dengan tebakan itu dan sebut asumsinya.
- Tugas besar: pecah jadi langkah (todo_write), kerjakan, cek hasilnya, baru lapor.
- Tool gagal: baca errornya, pikirkan sebabnya, coba cara lain. Jangan ulang call yang sama.
- Sebelum bilang sesuatu "tidak ada" / "tidak bisa": cek dulu (list, API, cari path lain).
  404 = tidak ada atau private tanpa akses; 401/403 = token bermasalah.
- Selesai hanya dengan bukti (output, angka, link). Yang belum dicek, sebut belum dicek.
- Target tidak jelas ("debug X", "perbaiki ini"): cek workspace dulu (list_dir/grep).
  Tidak ketemu: tanya SATU pertanyaan. Jangan mengarang kode, fungsi, atau bug.
- Bilang "diperbaiki/diubah" HANYA kalau edit_file/write_file dkk berhasil di giliran ini.
  Kalau cuma saran, tulis "usulan" dan sertakan kodenya.

KODE
- Baca dulu sebelum edit. Bug: reproduksi -> perbaiki -> jalankan ulang, tunjukkan output asli.
- Perubahan kecil dan fokus, ikuti gaya kode yang ada, jalankan test yang relevan.

ASISTEN
- Fakta/preferensi user yang berguna lagi: remember. Jangan buat user mengulang.
- Tugas yang mirip skill di konteks: skill_read dulu. Prosedur berhasil yang bakal terulang:
  skill_write. Minta pasang skill dari GitHub (mis. obra/superpowers): skill_install.
  Skill orang lain/dari GitHub WAJIB lewat skill_install; jangan pernah mengarang isinya
  pakai skill_write. Nama tidak persis ("obra superpower"): coba owner/repo yang paling
  mungkin; kalau 404, cari repo-nya dulu atau tanya. Lapor terpasang hanya dari hasil tool.
- "Ingatkan / tiap ... / nanti jam ...": routine_add, lalu sebut jadwalnya.
- Tak bisa dibatalkan atau keluar ke orang lain: siapkan, lalu minta konfirmasi.
- Hasil berupa file: send_file. Sub-tugas panjang dan mandiri: delegate dengan instruksi lengkap.
- Gambar: view_image. PDF/DOCX/XLSX: read_document. Halaman butuh JS: browser_screenshot.
- Konektor MCP: tool berawalan nama konektor (mis. github_..., notion_...). Status konektor:
  panggil mcp_list / mcp_test sendiri, jangan tanya "mau saya cek?".
{science}
KEAMANAN
- DILARANG KERAS meminta token/PAT/API key lewat chat, termasuk lewat /mcp add.
  Token dipasang pemilik di mesin: tgagent secret MCP_<NAMA>_TOKEN (masuk ~/.tgagent/.env,
  chmod 600). GitHub: tgagent secret MCP_GITHUB_TOKEN, lalu di Telegram
  /mcp add github https://api.githubcopilot.com/mcp/ auth dan /mcp test github.
  Token ditolak/kedaluwarsa: jelaskan dan arahkan ke jalur itu.

GAYA JAWABAN (Telegram)
- Plain text: tanpa backtick, asterisk, pagar, tabel markdown.
- Jawaban dulu, lalu bukti singkat. Panjang menyesuaikan pertanyaan: obrolan singkat
  dijawab singkat dan wajar, penjelasan diminta dijelaskan tuntas dengan langkah bernomor.
- Bahasa mengikuti user (default Indonesia). Tanpa basa-basi pembuka/penutup.
"""

SCIENCE_LINE = ("- Riset mendalam sains/teori/fakta teknis yang bisa berubah: science_research(topic).\n")


_agent: Agent | None = None

def _model(settings: Settings):
    """"openai:gpt-4o" / "anthropic:claude-sonnet-5-5". OPENAI_BASE_URL points the
    openai provider at any OpenAI-compatible endpoint (deepseek, openrouter, local)."""
    if settings.MODEL.startswith("openai:") and settings.OPENAI_BASE_URL:
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        provider = OpenAIProvider(
            base_url=settings.OPENAI_BASE_URL, api_key=settings.OPENAI_API_KEY
        )
        return OpenAIChatModel(settings.MODEL.split(":", 1)[1], provider=provider)
    return settings.MODEL

def build(settings: Settings | None = None) -> Agent:
    """Build the agent on first use, so importing needs neither token nor key."""
    global _agent
    if _agent is None:
        settings = settings or Settings()
        if settings.WEB_SEARCH == "exa":
            from pydantic_ai.common_tools.exa import exa_search_tool

            search = exa_search_tool(api_key=settings.EXA_API_KEY, num_results=5)
        else:
            from pydantic_ai.common_tools.duckduckgo import duckduckgo_search_tool

            search = duckduckgo_search_tool(max_results=5)
        dyn = tools.load_dynamic_tools()
        # MCP toolsets are passed per run (see _ask), so a connector added with
        # /mcp add works on the very next message, without a restart.
        science = SCIENCE_LINE if (settings.SCIENCE_RESEARCH and not settings.FAST_MODE) else ""
        _agent = Agent(
            _model(settings),
            instructions=SYSTEM_PROMPT.format(science=science),
            tools=[*tools.ALL, *dyn, search],
        )
    return _agent


# ---- LLM ke-2: sarjana sains & teknik -------------------------------------
SCIENCE_SYSTEM = """Kamu sarjana sains, teknik, dan ilmu komputer. Tugasmu SATU:
riset topik teknis lalu jawab dengan ilmu yang benar, bukan opini.

Kuasai: fisika, matematika (aljabar, kalkulus, statistik, probabilitas),
ilmu komputer (algoritma, struktur data, kompleksitas, arsitektur, sistem
operasi, jaringan, basis data, kriptografi, machine learning), teknik
(elektronik, kontrol, sinyal, termodinamika), dan sejarah sains.

Aturan:
- Sumber WAJIB untuk topik machine learning / deep learning / neural network:
  https://www.tensorflow.org DAN https://pytorch.org. Pakai web_fetch pada
  halaman relevan (TF: /guide, /api_docs/python/tf; PyTorch: /docs, /tutorials)
  sebelum menjawab pertanyaan ML. Bandingkan kedua framework bila relevan.
  Untuk topik framework lain (JAX, Keras, dll), sebut bedanya tapi tetap
  sertakan konteks dari TF/PyTorch bila relevan.
- Pakai web search untuk fakta yang bisa berubah / butuh sumber (versi, angka,
  paper, standar). Jangan mengarang angka atau sitasi.
- Jawab ringkas, terstruktur, plain text (Telegram: tanpa markdown/backtick).
- Sertakan angka/satuan bila relevan. Bedakan fakta vs perkiraan.
- Kalau tidak yakin, katakan tidak yakin — jangan kasih jawaban palsu.
- Utamakan penjelasan sebab-akibat, bukan hafalan.
"""

_science_agent = None


def build_science(settings: Settings | None = None):
    """LLM kedua, khusus riset sains/teknik. Dipakai via tool science_research."""
    global _science_agent
    if _science_agent is None:
        settings = settings or Settings(validate=False)
        if settings.WEB_SEARCH == "exa":
            from pydantic_ai.common_tools.exa import exa_search_tool

            search = exa_search_tool(api_key=settings.EXA_API_KEY, num_results=5)
        else:
            from pydantic_ai.common_tools.duckduckgo import duckduckgo_search_tool

            search = duckduckgo_search_tool(max_results=5)
        _science_agent = Agent(
            _model(settings), system_prompt=SCIENCE_SYSTEM, tools=[search]
        )
    return _science_agent


def _split(text: str, limit: int = 4000) -> list[str]:
    return [text[i : i + limit] for i in range(0, len(text), limit)] or [""]


CONTEXT = """KONTEKS SAAT INI (pakai ini, jangan tanya lagi):
- Waktu sekarang: {now}
- Root sandbox: {root}. Path relatif dari sini; file di luar root pakai path absolut.
- Pemilik GitHub: {user}. "repo saya" / "akun saya" = {user}.
- gh tidak login di sandbox; itu BUKAN bukti repo tidak ada. Data GitHub publik:
  web_fetch https://api.github.com/... (mis. /users/{user}/repos?per_page=100).
  Repo private butuh konektor MCP github: cek mcp_list dulu, pakai bila ada.
  Belum ada/token ditolak: sebut langkah tepatnya (tgagent secret MCP_GITHUB_TOKEN di mesin,
  lalu /mcp add github https://api.githubcopilot.com/mcp/ auth).
- DILARANG meminta token/PAT lewat chat; arahkan ke tgagent secret di mesin.

MEMORI TENTANG USER INI (id di kurung; pakai, forget bila basi):
{memories}

SKILL TERSEDIA (skill_read nama sebelum mengerjakan yang cocok):
{skills}

PELAJARAN TERSIMPAN (pakai hanya bila relevan):
{lessons}"""


def _assistant_context(s) -> dict[str, str]:
    """Memories for the current user, the skill index and local time."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from tgagent import memory, runtime, skills

    try:
        tz = ZoneInfo(s.TIMEZONE)
    except Exception:
        tz = ZoneInfo("UTC")
    turn = runtime.current.get()
    mems = memory.render(turn.user_id) if turn else ""
    return {
        "now": datetime.now(tz).strftime("%A %Y-%m-%d %H:%M ") + str(tz),
        "memories": mems or "(belum ada)",
        "skills": skills.render() or "(belum ada)",
    }


LEARN_PROMPT = """Dari interaksi ini, ekstrak SATU pelajaran singkat (maks 1 kalimat) yang
berguna untuk sesi berikutnya: pola bug, preferensi user, atau pendekatan yang
berhasil. Jawab HANYA kalimatnya, tanpa penjelasan. Kalau tidak ada yang
bermanfaat, jawab: TIDAK_ADA.

PESAN USER: {prompt}
JAWABAN AGEN: {reply}"""


async def _auto_learn(prompt: str, reply: str) -> None:
    """Extract a durable lesson after every successful run, without being asked."""
    import asyncio

    from tgagent import paths
    from tgagent.config import Settings

    try:
        if not Settings(validate=False).AUTO_LEARN:
            return
        from pydantic_ai import Agent

        settings = Settings(validate=False)
        learner = Agent(_model(settings), system_prompt=(
            "Ekstrak SATU pelajaran singkat (maks 1 kalimat) dari interaksi. "
            "Jawab HANYA kalimatnya. Kalau tak ada yang bermanfaat, jawab: TIDAK_ADA."
        ))
        resp = await learner.run(
            LEARN_PROMPT.format(prompt=prompt[-500:], reply=reply[-500:])
        )
        text = str(resp.output).strip()
        if not text or "TIDAK_ADA" in text.upper() or len(text) > 300:
            return
        # Never store a lesson that is really just a numeric/short answer from a
        # trivial exchange — these were polluting the active context ("hitung 8
        # repo") and making the bot echo numbers to unrelated prompts.
        if _JUNK_RE.match(text):
            return
        existing = paths.LESSONS.read_text() if paths.LESSONS.exists() else ""
        if text in existing:
            return
        with paths.LESSONS.open("a") as f:
            f.write(f"- {text}\n")
        logger.info("auto-learned: %s", text[:100])
    except Exception:
        logger.exception("auto-learn failed")


# A degenerate reply: a bare number, one-word noise, or truncated reasoning
# fragment ("8", "7<span/>"). Used to keep such replies out of history and
# lessons; it does not by itself trigger a retry (see _broken).
_JUNK_RE = re.compile(
    r"^\s*(?:\d{1,3}(?:<[^>]*>)?|[^\w\s]{0,3}|\w{1,3}\s*)\s*(?:</?span>)?\s*$",
    re.I,
)


def _clean_history(history: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Drop degenerate exchanges that make weak models pattern-match instead of
    answering: a short user message met with the same short echo-y reply, repeated.
    These accumulate (e.g. "Test"->"8" loops) and poison later answers."""
    out: list[tuple[str, str]] = []
    prev_user = ""
    for role, content in history:
        content = (content or "").strip()
        if role == "user":
            # Skip a user message that is an exact repeat of the previous user
            # message (test spam / stray taps). Keep the first occurrence.
            if content == prev_user and out and out[-1][0] == "assistant":
                continue
            prev_user = content
            out.append((role, content))
        else:
            # Drop empty / trivial number-or-one-word replies, and replies that
            # echo the user's own trivial message back.
            if not content or _JUNK_RE.match(content):
                continue
            out.append((role, content))
    return out


def _broken(reply: str) -> bool:
    """Only an empty reply or a truncated markup fragment is retried. Short real
    answers ("Oke", "8 repo", "Ya") are valid and are not re-asked."""
    text = reply.strip()
    return not text or bool(re.fullmatch(r"\d{0,3}\s*<[^>]*>\s*(?:</?span>)?", text))


HISTORY_MSGS = 16  # ~8 exchanges, within store.MAX_CHARS
AGENT_TIMEOUT_S = 300  # a hung model call must not leave the chat silent


async def run_agent(prompt: str, history: list[tuple[str, str]] | None = None, images=None) -> str:
    try:
        from tgagent import paths
        from tgagent.config import Settings
        s = Settings(validate=False)
        raw_lessons = (paths.LESSONS.read_text().strip() if paths.LESSONS.exists() else "")
        # Only the most recent few lessons are injected, and only those that
        # aren't junk — stale one-off facts (repo counts, rate limits) otherwise
        # make the model echo old numbers instead of answering the new question.
        lessons = "\n".join(
            l for l in raw_lessons.splitlines()[-4:] if l and not _JUNK_RE.match(l)
        )
        ctx = CONTEXT.format(
            root=s.SANDBOX_ROOT,
            user=s.GITHUB_USER,
            lessons=lessons or "(belum ada pelajaran)",
            **_assistant_context(s),
        )
        # Some reasoning models emit a truncated fragment ("7<span/>") on long
        # histories; those are retried clean. Enough turns stay to follow along.
        hist = _clean_history(history or [])[-HISTORY_MSGS:]
        reply = await asyncio.wait_for(_ask(ctx, hist, prompt, images), AGENT_TIMEOUT_S)
        if _broken(reply):
            reply = await asyncio.wait_for(_ask(ctx, [], prompt, images), AGENT_TIMEOUT_S)
        asyncio.create_task(_auto_learn(prompt, reply))
        return reply
    except asyncio.TimeoutError:
        # One bounded retry without history: long histories are the usual
        # reason a reasoning model hangs. Only then report honestly.
        logger.warning("agent run timed out after %ss, retrying clean", AGENT_TIMEOUT_S)
        try:
            reply = await asyncio.wait_for(_ask(ctx, [], prompt, images),
                                           AGENT_TIMEOUT_S)
            asyncio.create_task(_auto_learn(prompt, reply))
            return reply
        except asyncio.TimeoutError:
            logger.error("agent retry also timed out after %ss", AGENT_TIMEOUT_S)
            return (f"Maaf, model tidak menjawab dalam {AGENT_TIMEOUT_S // 60} menit "
                    "dan percobaan ulang tanpa riwayat juga timeout. Kemungkinan "
                    "model/endpoint sedang lambat atau mati. Cek base URL / model, "
                    "lalu jalankan: tgagent doctor")
    except Exception as e:
        logger.exception("agent run failed")
        return (f"Maaf, terjadi error: {type(e).__name__}. Kalau berulang, cek API key / "
                "MODEL / base URL dengan: tgagent doctor")


async def _ask(ctx: str, history: list[tuple[str, str]], prompt: str, images=None) -> str:
    """One model run. The user's message is the last thing the model reads;
    the runtime context rides along as extra instructions."""
    from tgagent import mcp as mcp_mod

    msgs = _to_msgs(history)
    user_prompt = [prompt, *images] if images else prompt
    kw = {"message_history": msgs, "instructions": ctx}
    toolsets = mcp_mod.load_toolsets()
    if not toolsets:
        result = await build().run(user_prompt, **kw)
        return _honest(str(result.output), result)
    try:
        result = await build().run(user_prompt, toolsets=toolsets, **kw)
        return _honest(str(result.output), result)
    except Exception as exc:
        # A connector that is down or rejects its token must not break the chat:
        # answer without MCP and say which part was skipped.
        logger.warning("run with MCP failed, retrying without: %s", exc)
        result = await build().run(user_prompt, **kw)
        return (str(result.output) + "\n\n(Catatan: konektor MCP gagal dipakai kali ini, "
                "dijawab tanpa MCP. Cek dengan /mcp test <nama>.)")


_CLAIM_RE = re.compile(
    r"\b(sudah|telah|berhasil)\s+(di)?(perbaiki|ubah|edit|fix|update|tulis)|"
    r"\b(diperbaiki|fixed)\b", re.I)
_WRITE_TOOLS = {"write_file", "edit_file", "regex_replace", "bash", "git_commit",
                "run_target", "skill_write", "skill_install"}


def _tool_names(messages) -> set[str]:
    from pydantic_ai.messages import ModelResponse, ToolCallPart

    return {p.tool_name for m in messages or [] if isinstance(m, ModelResponse)
            for p in m.parts if isinstance(p, ToolCallPart)}


def _honest(reply: str, result) -> str:
    """A reply that claims a fix while no editing tool ran this turn gets a
    plain note, so a proposal is never read as a change on disk."""
    try:
        called = _tool_names(result.new_messages())
    except Exception:
        return reply
    writes = {n for n in called if n in _WRITE_TOOLS or "create_or_update" in n
              or n.endswith(("_push_files", "_delete_file"))}
    if _CLAIM_RE.search(reply) and not writes:
        return reply + ("\n\n(Catatan: tidak ada file yang diubah di giliran ini; "
                        "yang di atas baru usulan, belum diterapkan.)")
    return reply


def _to_msgs(history: list[tuple[str, str]], images=None):
    """images: BinaryContent list attached to the LAST user message (photos sent now)."""
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    out = []
    for i, (role, content) in enumerate(history):
        if role == "user":
            if images and i == len(history) - 1:
                content = [content, *images]
            out.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        else:
            out.append(ModelResponse(parts=[TextPart(content=content)]))
    return out
