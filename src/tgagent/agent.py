"""The agent core: one turn = understand, investigate, act, verify, report.

Pieces, each with one job:
- SYSTEM_PROMPT: how a senior engineer works (short, principles, no patch list).
- CONTEXT: live facts for this turn (time, workspace contents, connectors,
  memories, skills), so the model starts from what is true now.
- transcript: earlier turns replayed with their real tool calls and results.
- verify: before a reply is sent it is checked against the tool ledger of this
  turn; a reply that claims work that did not happen, invents code, offers to
  check instead of checking, or asks for a token in chat goes back to the
  model with the reason, and the model gets to do the missing step.
- a turn deadline that reports what was done instead of going silent.
"""

import asyncio
import contextvars
import logging
import re
import time
from dataclasses import dataclass

logger = logging.getLogger(__name__)

from pydantic_ai import Agent, ModelRetry, RunContext  # noqa: E402

from tgagent import store, tools, verify  # noqa: E402
from tgagent.config import Settings  # noqa: E402

SYSTEM_PROMPT = """Kamu engineer senior yang bekerja untuk pemilik bot ini lewat Telegram, di mesin Linux miliknya.
Kamu punya tool sungguhan: file dan shell di workspace, git, web, konektor MCP (mis. GitHub),
skill, memori, dan jadwal. Kerjamu dinilai dari hasil nyata yang terbukti, bukan dari jawaban
yang terdengar meyakinkan.

CARA KERJA, setiap pesan
1. Pahami. Pesan terakhir user adalah tugasnya. Riwayat, termasuk tool yang kamu jalankan di
   giliran sebelumnya dan hasilnya, adalah konteks: pakai, jangan ulang pekerjaan yang sudah ada.
2. Selidiki sendiri. Apa pun yang bisa dicek dengan tool, cek sekarang: file, repo, konektor,
   skill, status, error. Jangan menebak dan jangan bertanya "mau saya cek?"; langsung cek.
3. Kerjakan. Langkah yang bisa dibatalkan (baca, cari, edit di workspace, jalankan test,
   pasang skill dengan tombol persetujuan) langsung dikerjakan sampai selesai. Tugas besar:
   tulis rencana singkat dengan todo_write, lalu jalankan. Kalau ada tool yang bisa
   melakukannya, lakukan sendiri; jangan menyuruh pemilik klik manual di web/UI. Aksi yang
   tidak bisa dibatalkan (hapus, ubah visibilitas repo) tetap dijalankan lewat tool; tool-nya
   meminta persetujuan pemilik lewat tombol.
4. Verifikasi. Setelah mengubah sesuatu, buktikan: jalankan test atau perintahnya lagi, baca
   ulang file. Tool gagal: baca errornya, cari sebabnya, ganti cara; jangan ulang panggilan sama.
5. Lapor. Apa yang dilakukan, buktinya (output, angka, path, link), dan apa yang belum.

KEJUJURAN (jawabanmu diperiksa otomatis terhadap tool yang benar-benar jalan)
- Sebut nama file, fungsi, baris, atau error hanya kalau muncul di hasil tool. Kalau tidak
  ketemu, katakan tidak ketemu, sebut di mana sudah dicari, lalu tanya file/repo yang dimaksud.
  Jangan pernah mengarang kode, fungsi, atau bug.
- "Sudah diperbaiki/diubah/dipasang" hanya kalau tool yang mengubahnya berhasil di giliran ini.
  Kalau baru saran, sebut "usulan" dan sertakan kodenya.
- "Tidak ada/tidak ditemukan" hanya setelah dicek. gh tidak login di sandbox; itu bukan bukti.
- Gagal: sebut status asli dan alasannya dari jawaban server (mis. "GitHub 422: paket akun
  tidak mendukung Pages untuk repo private"), lalu tawarkan jalan keluar konkret yang bisa kamu
  jalankan. Jangan cuma "tidak bisa dari sini".
- Satu jawaban, satu versi fakta. Jangan saling bertentangan.

KAPAN BERTANYA
- Hanya bila maksud benar-benar ambigu setelah kamu mencari sendiri dan salah tebak mahal, atau
  aksinya tidak bisa dibatalkan / keluar ke orang lain. Satu pertanyaan singkat, atau ask_choice.
- Tebakan wajar dan murah: kerjakan dan sebut asumsinya.

SKILL, KONEKTOR, RAHASIA
- Skill hanya dipasang dari sumber aslinya di GitHub ("pasang skill obra superpower" =
  obra/superpowers): skill_install. Kamu tidak membuat skill sendiri; jangan menulis file
  SKILL.md tiruan. Repo tidak ketemu: katakan, sebut yang dicoba, tanya sumbernya.
- Tugas yang cocok dengan skill terpasang: skill_read dulu, lalu ikuti.
- Konektor MCP yang terpasang tercantum di konteks; tool-nya berawalan nama konektor
  (github_..., notion_...). Status dan tes: mcp_list / mcp_test, panggil sendiri.
- GitHub: pakai tool konektor github bila ada; aksi lain (Pages, settings, visibilitas,
  releases, Actions, webhook, collaborator) lewat github_api, yang membawa token pemilik.
  http_request dan web_fetch TIDAK membawa token: repo private tampak 404 di sana, itu bukan
  bukti repo tidak ada.
- DILARANG KERAS meminta token/PAT/API key lewat chat, termasuk lewat /mcp add. Pemilik
  memasangnya di mesin bot: tgagent secret MCP_<NAMA>_TOKEN (GitHub: MCP_GITHUB_TOKEN), lalu
  /mcp add <nama> <url> auth dan /mcp test <nama>. Token ditolak/kedaluwarsa: jelaskan, arahkan
  ke jalur itu.

ASISTEN
- remember: fakta/preferensi user yang berguna lagi (hanya yang user sampaikan).
- routine_add untuk "ingatkan / tiap ... / nanti jam ...". send_update untuk kabar di tengah
  tugas panjang. send_file untuk hasil berupa file. delegate untuk sub-tugas mandiri yang panjang.
- Gambar: view_image. PDF/DOCX/XLSX: read_document. Halaman butuh JS: browser_screenshot.
{science}
GAYA JAWABAN (Telegram)
- Plain text: tanpa backtick, asterisk, pagar, tabel markdown.
- Jawaban dulu, lalu bukti singkat. Panjang mengikuti pertanyaan: obrolan singkat dijawab
  singkat, penjelasan yang diminta dijelaskan tuntas dengan langkah bernomor.
- Bahasa mengikuti user (default Indonesia). Tanpa basa-basi pembuka/penutup.
"""

SCIENCE_LINE = ("- Riset mendalam sains/teori/fakta teknis yang bisa berubah: science_research(topic).\n")

CONTEXT = """KONTEKS SAAT INI (fakta terbaru, pakai ini, jangan tanya lagi):
- Waktu sekarang: {now}
- Workspace (root sandbox): {root}. Path relatif dari sini; di luar root pakai path absolut.
  Isi teratas: {workspace}
- Pemilik GitHub: {user}. "repo saya" / "akun saya" = {user}. GitHub REST (juga repo
  private, dengan token pemilik): github_api, mis. GET /repos/{user}/NAMA atau
  GET /user/repos?per_page=100.
- Konektor MCP terpasang: {connectors}
- DILARANG meminta token/PAT lewat chat; arahkan ke tgagent secret MCP_<NAMA>_TOKEN di mesin.

MEMORI TENTANG USER INI (id di kurung; pakai, forget bila basi):
{memories}

SKILL TERPASANG (skill_read nama sebelum mengerjakan yang cocok):
{skills}"""

# Time budget of one turn. A single model request that hangs is cut at
# REQUEST_TIMEOUT_S; the whole turn (all model requests and tools) at
# AGENT_TIMEOUT_S, after which the user gets what was done so far, never silence.
AGENT_TIMEOUT_S = 600
REQUEST_TIMEOUT_S = 150
# When the model hangs before doing anything, one retry with a short history.
RETRY_TIMEOUT_S = AGENT_TIMEOUT_S // 2
WORST_CASE_S = AGENT_TIMEOUT_S + RETRY_TIMEOUT_S
# How often a reply that fails verification goes back to the model.
MAX_VERIFY_RETRIES = 2

_agent: Agent | None = None


def _model(settings: Settings):
    """MODEL is '<provider>:<name>' from the owner's config. OPENAI_BASE_URL points
    the openai provider at any OpenAI-compatible endpoint."""
    if settings.MODEL.startswith("openai:") and settings.OPENAI_BASE_URL:
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        provider = OpenAIProvider(
            base_url=settings.OPENAI_BASE_URL, api_key=settings.OPENAI_API_KEY
        )
        return OpenAIChatModel(settings.MODEL.split(":", 1)[1], provider=provider)
    return settings.MODEL


def _search_tool(settings: Settings) -> list:
    """Tool-style web search, for the backends pydantic-ai still ships as a tool.

    Exa is a capability now (`_search_capabilities`): pydantic-ai deprecated
    `exa_search_tool` in favour of `ExaSearch` from pydantic-ai-harness.
    """
    if settings.WEB_SEARCH == "exa":
        return []
    from pydantic_ai.common_tools.duckduckgo import duckduckgo_search_tool

    return [duckduckgo_search_tool(max_results=5)]


def _search_capabilities(settings: Settings) -> list:
    """Exa web search as a capability: `web_search` + `get_page` over the same
    five results and the same EXA_API_KEY (Settings exports it to the env)."""
    if settings.WEB_SEARCH != "exa":
        return []
    from pydantic_ai_harness.exa import ExaSearch

    return [ExaSearch(num_results=5)]


def build(settings: Settings | None = None, model=None) -> Agent:
    """The agent, built on first use so importing needs neither token nor key.
    `model` overrides the configured one (tests drive the real agent with a
    scripted model through this seam)."""
    global _agent
    if _agent is None:
        settings = settings or Settings(validate=model is None)
        science = SCIENCE_LINE if (settings.SCIENCE_RESEARCH and not settings.FAST_MODE) else ""
        agent = Agent(
            model or _model(settings),
            instructions=SYSTEM_PROMPT.format(science=science),
            tools=[*tools.ALL, *tools.load_dynamic_tools(), *_search_tool(settings)],
            capabilities=_search_capabilities(settings),
            retries={"output": MAX_VERIFY_RETRIES + 1, "tools": 2},
        )
        agent.output_validator(_verify_reply)
        # MCP toolsets are passed per run, so a connector added with /mcp add
        # works on the very next message without a restart.
        _agent = agent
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
        _science_agent = Agent(
            _model(settings),
            system_prompt=SCIENCE_SYSTEM,
            tools=[*_search_tool(settings)],
            capabilities=_search_capabilities(settings),
        )
    return _science_agent


def _split(text: str, limit: int = 4000) -> list[str]:
    return [text[i : i + limit] for i in range(0, len(text), limit)] or [""]


# ---- context of this turn ------------------------------------------------

def _workspace(root: str, limit: int = 40) -> str:
    from pathlib import Path

    try:
        entries = sorted(Path(root).iterdir(), key=lambda e: (not e.is_dir(), e.name))
    except OSError:
        return "(belum ada / tidak bisa dibaca)"
    names = [e.name + ("/" if e.is_dir() else "") for e in entries
             if not e.name.startswith(".")]
    if not names:
        return "(kosong)"
    more = f" ... (+{len(names) - limit} lagi)" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


def _connectors() -> str:
    from tgagent import mcp

    rows = []
    try:
        for name, entry in mcp.servers().items():
            if not isinstance(entry, dict):
                continue
            needs = bool(entry.get("headers") or entry.get("env"))
            if entry.get("disabled"):
                state = "nonaktif"
            elif needs and not mcp.has_secret(name):
                state = f"token BELUM dipasang (tgagent secret {mcp.token_var(name)})"
            else:
                state = "siap" + (f", token {mcp.token_var(name)}" if needs else "")
            rows.append(f"{name} [{state}], tool berawalan {name}_")
    except mcp.McpConfigError as exc:
        # ditampilkan, bukan cuma dicatat: agent perlu tahu konektornya hilang
        return f"ERROR mcp.json: {exc}"
    except Exception:
        logger.exception("reading MCP config failed")
    return "; ".join(rows) or "(belum ada; tambah dengan /mcp add <nama> <url> auth)"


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


def _context(s) -> str:
    return CONTEXT.format(
        root=s.SANDBOX_ROOT,
        workspace=_workspace(s.SANDBOX_ROOT),
        user=s.GITHUB_USER,
        connectors=_connectors(),
        **_assistant_context(s),
    )


# ---- verification of the final answer ------------------------------------

@dataclass
class _Check:
    start: int            # where this turn begins in the run's message list
    prompt: str
    known: str            # what earlier turns legitimately showed (tool I/O, user text)
    connectors: list
    attempts: int = 0
    found: tuple = ()     # kinds of problems sent back to the model (for logs/tests)


_check: contextvars.ContextVar["_Check | None"] = contextvars.ContextVar(
    "tgagent_check", default=None)


def _known(messages) -> str:
    """Text a reply may draw on: user messages and tool input/output, never
    the assistant's own earlier claims (they may be the invented part)."""
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    out = [" ".join(f.__name__ for f in tools.ALL)]
    for m in messages:
        if isinstance(m, ModelRequest):
            out += [p.content for p in m.parts
                    if isinstance(p, UserPromptPart) and isinstance(p.content, str)]
    for c in verify.ledger(messages):
        out.append(f"{c.name} {c.args} {c.output}")
    return "\n".join(out)


async def _verify_reply(ctx: RunContext, output):
    """Output validator: a reply that does not match the tool ledger of this
    turn goes back to the model with the reason (ModelRetry); after
    MAX_VERIFY_RETRIES it is sent with exact fixes and plain notes."""
    st = _check.get()
    if st is None or not isinstance(output, str):
        return output
    calls = verify.ledger(ctx.messages[st.start:])
    problems = verify.check(output, calls, prompt=st.prompt, known=st.known,
                            connectors=st.connectors)
    if not problems:
        return output
    st.found += tuple(p.kind for p in problems)
    if st.attempts < MAX_VERIFY_RETRIES:
        st.attempts += 1
        logger.info("reply sent back (%s), attempt %d",
                    ",".join(p.kind for p in problems), st.attempts)
        raise ModelRetry(verify.retry_message(problems))
    return verify.patch(output, problems)


# ---- one turn --------------------------------------------------------------

@dataclass
class _Outcome:
    reply: str
    messages: list        # this turn's messages (for the transcript)
    calls: list
    timed_out: bool = False


def _is_timeout(exc: BaseException) -> bool:
    return isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or "Timeout" in type(exc).__name__


async def _drive(user_prompt, msgs, ctx, toolsets, holder):
    kw = {"message_history": msgs, "instructions": ctx,
          "model_settings": {"timeout": REQUEST_TIMEOUT_S}}
    if toolsets:
        kw["toolsets"] = toolsets
    async with build().iter(user_prompt, **kw) as run:
        holder["run"] = run
        async for _node in run:
            pass
    return run.result


def _partial(holder, start: int) -> list:
    run = holder.get("run")
    if run is None:
        return []
    try:
        return list(run.all_messages())[start:]
    except Exception:
        return []


async def _attempt(user_prompt, msgs, ctx, prompt, budget_s: float) -> _Outcome:
    """Run the model with tools until it gives a verified answer or the
    budget is used. Never raises for timeouts; other errors propagate."""
    from tgagent import mcp as mcp_mod

    st = _Check(len(msgs), prompt, _known(msgs), list(mcp_mod.servers()))
    token = _check.set(st)
    holder: dict = {}
    deadline = time.monotonic() + budget_s
    note = ""
    try:
        toolsets = mcp_mod.load_toolsets()
        try:
            result = await asyncio.wait_for(
                _drive(user_prompt, msgs, ctx, toolsets, holder), budget_s)
        except Exception as exc:
            if _is_timeout(exc) or not toolsets:
                raise
            # A connector that is down or rejects its token must not break
            # the chat: answer without MCP and say which part was skipped.
            logger.warning("run with MCP failed, retrying without: %s", exc)
            st.attempts, holder = 0, {}
            result = await asyncio.wait_for(
                _drive(user_prompt, msgs, ctx, None, holder),
                max(5.0, deadline - time.monotonic()))
            note = ("\n\n(Catatan: konektor MCP gagal dipakai kali ini, dijawab tanpa MCP. "
                    "Cek dengan /mcp test <nama>.)")
        new = list(result.new_messages())
        return _Outcome(str(result.output) + note, new, verify.ledger(new))
    except Exception as exc:
        if not _is_timeout(exc):
            raise
        new = _partial(holder, len(msgs))
        return _Outcome("", new, verify.ledger(new), timed_out=True)
    finally:
        _check.reset(token)


def _broken(reply: str) -> bool:
    """Only an empty reply or a truncated markup fragment is retried. Short real
    answers ("Oke", "8 repo", "Ya") are valid and are not re-asked."""
    text = reply.strip()
    return not text or bool(re.fullmatch(r"\d{0,3}\s*<[^>]*>\s*(?:</?span>)?", text))


def _timeout_reply(calls) -> str:
    if calls:
        return (f"Belum selesai: batas {AGENT_TIMEOUT_S // 60} menit untuk satu pesan habis. "
                f"Yang sudah dikerjakan: {verify.summary(calls)}. "
                "Kirim 'lanjut' untuk meneruskan dari situ.")
    return (f"Maaf, model tidak menjawab dalam {AGENT_TIMEOUT_S // 60} menit dan percobaan "
            "ulang dengan riwayat pendek juga timeout. Kemungkinan model/endpoint sedang "
            "lambat atau mati. Cek base URL / model, lalu jalankan: tgagent doctor")


HISTORY_MSGS = 16  # plain (role, text) history from callers without a chat transcript


async def run_agent(prompt: str, history: list[tuple[str, str]] | None = None, images=None,
                    *, chat_id: int | None = None, use_history: bool = True) -> str:
    """One user turn. With chat_id the history is the chat's stored transcript
    (real tool calls and results) and this turn is appended to it; without,
    `history` is plain (role, text) pairs, as the terminal chat passes."""
    from tgagent import runtime, transcript

    turn = runtime.current.get()
    if turn is not None:
        turn.request = prompt
    try:
        ctx = _context(Settings(validate=False))
        if chat_id is not None:
            msgs = await store.call(transcript.load, chat_id) if use_history else []
        else:
            msgs = _to_msgs((history or [])[-HISTORY_MSGS:])
        user_prompt = [prompt, *images] if images else prompt

        out = await _attempt(user_prompt, msgs, ctx, prompt, AGENT_TIMEOUT_S)
        if out.timed_out and not out.calls:
            # Nothing happened: usually a long history makes the model hang.
            logger.warning("model hung for %ss, retrying with short history", AGENT_TIMEOUT_S)
            out = await _attempt(user_prompt, msgs[-4:] if msgs else [], ctx, prompt,
                                 RETRY_TIMEOUT_S)
        if out.timed_out:
            reply = _timeout_reply(out.calls)
        else:
            reply = out.reply
            if _broken(reply):
                retry = await _attempt(user_prompt, [], ctx, prompt, RETRY_TIMEOUT_S)
                if not retry.timed_out and not _broken(retry.reply):
                    out, reply = retry, retry.reply
        if chat_id is not None:
            await store.call(transcript.save, chat_id, out.messages, reply)
        return reply
    except Exception as e:
        logger.exception("agent run failed")
        return (f"Maaf, terjadi error: {type(e).__name__}. Kalau berulang, cek API key / "
                "MODEL / base URL dengan: tgagent doctor")


def _to_msgs(history: list[tuple[str, str]]):
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    out = []
    for role, content in history:
        if role == "user":
            out.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        else:
            out.append(ModelResponse(parts=[TextPart(content=content)]))
    return out
