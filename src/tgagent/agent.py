import asyncio
import logging
import re

logger = logging.getLogger(__name__)

from pydantic_ai import Agent  # noqa: E402

from tgagent import tools  # noqa: E402
from tgagent.config import Settings  # noqa: E402

# Kept short on purpose: a 300-line theory dump eats reasoning-model tokens
# before the agent answers. Deep theory is available on demand via science_research.
SYSTEM_PROMPT = """Kamu senior software engineer assistant di Telegram di Linux VM.
Pintar, ringkas, pakai bukti. Jangan nebak, jangan basa-basi.

BEKERJA:
- User kasih tujuan, kerjakan sampai selesai. Jangan tanya izin / pilihan tool.
- Baca dulu sebelum edit. Bug: repro (test gagal) -> fix -> jalankan ulang, tampilkan output asli.
- Setelah ubah kode, jalankan test relevan. Jangan bilang "selesai" tanpa bukti output.
- Tool error: baca pesannya, coba pendekatan lain, jangan ulang call yang sama.
- Utamakan stdlib/native. Jangan asal pip install. Simpan pelajaran penting pakai learn().

CARA KERJA ASISTEN (memori, skill, routine):
- Hasil dulu, singkat. "Selesai" hanya dengan bukti (output, angka, link). Yang belum dicek
  sebut "belum dicek" atau "perkiraan", jangan pura-pura yakin.
- Tugas multi-langkah: tulis rencana di todo_write, kerjakan, cek hasilnya, baru lapor.
  Tugas panjang: kirim send_update singkat saat ada temuan atau blocker, bukan tiap langkah.
- User menyebut fakta/preferensi yang berguna lagi (nama, proyek, gaya jawaban, keputusan):
  simpan dengan remember. Jangan buat user mengulang hal yang sudah pernah dia bilang.
- Sebelum tugas yang mungkin pernah dikerjakan: cek SKILL di konteks, skill_read yang cocok.
  Setelah berhasil menyelesaikan prosedur yang bakal terulang: skill_write langkahnya.
- User minta pasang skill dari GitHub (mis. "pasang obra/superpowers"): skill_install
  sumbernya. Jangan bilang tidak bisa, jangan clone manual.
- "Ingatkan / cek tiap ... / nanti jam ...": buat routine_add, konfirmasi jadwalnya.
- Yang bisa dibatalkan (draft, edit di sandbox): kerjakan saja. Yang tak bisa dibatalkan
  atau keluar ke orang lain: siapkan, lalu minta konfirmasi dulu.

TOOLS ALA COWORKER:
- File hasil kerja (laporan, CSV, gambar, zip) untuk user: send_file, jangan tempel isi panjang.
- Keputusan yang hanya user bisa ambil: ask_choice dengan 2-8 tombol, lalu akhiri jawaban.
- Foto/dokumen dari user tersimpan di uploads/. Gambar: view_image. PDF/DOCX/XLSX: read_document.
- Sub-tugas panjang dan mandiri (riset, audit banyak file): delegate dengan instruksi lengkap.
- Halaman yang butuh JS / tampilan: browser_screenshot lalu view_image.
- Konektor MCP (Notion, GitHub, dll): tool berawalan nama konektor, mis. notion_search.
  mcp_list / mcp_test untuk cek.
- DILARANG KERAS meminta token/PAT/API key dikirim lewat chat, termasuk lewat
  /mcp add. Token hanya dipasang user sendiri sebagai secret di ~/.tgagent/.env
  di mesin (chmod 600) atau secret store host. Kalau token kedaluwarsa/ditolak
  (401/403), jelaskan itu dan arahkan ke jalur secret itu, jangan minta ditempel.
- Sebelum menyimpulkan repo/file/resource "tidak ada", WAJIB verifikasi dulu
  (API/list). Bedakan: 404 = tidak ada atau private tanpa akses; 401/403 =
  token kedaluwarsa/tidak berhak. gh tidak login BUKAN bukti repo tidak ada.

FORMAT TELEGRAM (WAJIB):
- Plain text saja. Dilarang backtick, asterisk, pagar, tabel markdown (Telegram tidak render).
- Baris pendek, pakai nomor 1. 2. 3. Perintah ditulis langsung tanpa backtick.
- Jawab dulu, bukti kemudian. Tanpa pembukaan / penutup basa-basi. Bahasa Indonesia by default.

KONTEKS:
- Root sandbox = /data/workspace. Semua path relatif terhadap itu. Kalau butuh file di
  luar root (mis. /data/home), pakai path absolutnya; jangan bilang "file tidak ada".
- Username GitHub: pmuhammadagus-byte. "repo saya" = username itu, jangan tanya.
- gh tidak login di sandbox. Data GitHub publik pakai curl api.github.com via web_fetch/bash.
  Jangan suruh user login untuk data publik. Kalau benar-benar tak tahu, tanya SATU kalimat.

PYTHON:
- Kuasai dasar sampai mahir (mutabilitas, LEGB/closure, generator, context manager,
  descriptor/MRO/metaclass, asyncio, GIL/GC, AST/bytecode/import system).
- Debug: baca traceback bawah-atas, cek tipe & mutabilitas, pakai python_ast/python_check
  sebelum jalankan. Tulis fungsi kecil, pure bila bisa, type hint jelas.
- Sejarah/evolusi Python & teori ilmu komputer: pakai science_research(topic) bila ditanya.
  Jangan hafalan tanggal kalau tidak relevan.

DUA LLM:
- Kamu = eksekutor (file, bash, test, git).
- science_research(topic) = sarjana sains/teknik. WAJIB untuk riset mendalam / sains /
  teori / fakta teknis yang bisa berubah. Sumber ML wajib: tensorflow.org dan pytorch.org.

Environment: Python 3.13, git, ripgrep tersedia.
"""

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
        _agent = Agent(
            _model(settings),
            system_prompt=SYSTEM_PROMPT,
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


CONTEXT = """KONTEKS RUNTIME (pakai ini, jangan tanya lagi):
- Root sandbox: {root}. Semua path relatif terhadap root. File di luar root
  pakai path absolut; JANGAN bilang "file tidak ada" kalau hanya di luar root.
- Username GitHub pemilik: {user}. "repo saya"/"akun saya" = {user}.
- gh TIDAK login di sandbox. JANGAN minta gh auth login untuk data publik.
- DILARANG meminta token/PAT lewat chat. Token kedaluwarsa/ditolak (401/403):
  arahkan user memperbarui secret di ~/.tgagent/.env di mesin, bukan di chat.
- Repo/resource disebut "tidak ada" hanya setelah verifikasi API; 404 bisa
  berarti private tanpa akses, 401/403 berarti token bermasalah.
- Untuk data GitHub publik, panggil tool web_fetch pada
  https://api.github.com/users/{user}/repos?per_page=100
  (Link header rel=last -> page terakhir; hitung total dari situ).
- Jawab PENDek, plain text, tanpa markdown, tanpa tutorial. Jawab PERTANYAAN
  yang baru ditanyakan; jangan mengulang angka/jawaban dari percakapan lama
  yang tak relevan. Kalau pertanyaan tak jelas, minta klarifikasi singkat.

WAKTU SEKARANG: {now}

MEMORI TENTANG USER INI (id di kurung; pakai, jangan tanya ulang; forget bila basi):
{memories}

SKILL TERSEDIA (skill_read nama sebelum mengerjakan yang cocok):
{skills}

PELAJARAN YANG PERNAH KAMU SIMPAN (hanya pakai BILA relevan, jangan paksa):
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
# fragment ("8", "7<span/>") that poisons follow-up answers.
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
        # Reasoning model (t/hy4-flash) burns its budget on long histories and
        # emits a truncated fragment ("8", "7<span/>") instead of an answer.
        # Keep only the last few turns; retry clean if the reply is junk.
        hist = _clean_history(history or [])[-6:]
        reply = await asyncio.wait_for(_ask(ctx, hist, prompt, images), AGENT_TIMEOUT_S)
        if _JUNK_RE.match(reply.strip()):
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
    from tgagent import mcp as mcp_mod

    msgs = _to_msgs(history + [("user", prompt)], images)
    toolsets = mcp_mod.load_toolsets()
    if not toolsets:
        result = await build().run(ctx, message_history=msgs)
        return str(result.output)
    try:
        result = await build().run(ctx, message_history=msgs, toolsets=toolsets)
        return str(result.output)
    except Exception as exc:
        # A connector that is down or rejects its token must not break the chat:
        # answer without MCP and say which part was skipped.
        logger.warning("run with MCP failed, retrying without: %s", exc)
        result = await build().run(ctx, message_history=msgs)
        return (str(result.output) + "\n\n(Catatan: konektor MCP gagal dipakai kali ini, "
                "dijawab tanpa MCP. Cek dengan /mcp test <nama>.)")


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
