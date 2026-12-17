"""Check a final answer against what the agent actually did this turn.

The model's text is compared with the tool ledger (every tool call, its
arguments and its result, taken from the real message list). Problems found
here go back to the model as a retry ("do the missing step, then answer
again"); only when the model keeps repeating them does the bot add a plain
note to the reply. Pure functions, so every rule is tested without a model.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# Tools whose success means something on disk / remote really changed.
WRITE_TOOLS = {
    "write_file",
    "edit_file",
    "regex_replace",
    "git_commit",
    "bash",
    "delegate",
    "add_tool",
}
# A bash call counts as a change only when the command can change something.
_BASH_WRITE = re.compile(
    r"sed\s+-i|perl\s+-[a-z]*i|(?<![0-9&>])>{1,2}(?!&)|\btee\b|\bmv\b|\bcp\b|\brm\b|\bpatch\b|\bmkdir\b|"
    r"\btouch\b|\bchmod\b|\bln\b|\bgit\s+(commit|apply|checkout|reset|merge|push|am|mv|rm)\b|"
    r"\b(pip|pip3|npm|pnpm|yarn|apt|apt-get|uv|cargo|go)\s+(install|add|get|sync)\b|"
    r"\bcurl\b[^|]*\s-[a-zA-Z]*o\b|\bwget\b"
)
# MCP tools are named <connector>_<tool>; these fragments mean a write.
_MCP_WRITE = (
    "create_or_update",
    "push_files",
    "delete_file",
    "create_branch",
    "create_pull_request",
    "update_",
    "merge_",
    "create_issue",
    "add_",
)

# Secret names the bot itself reads; any MCP_<NAME>_TOKEN is valid too.
KNOWN_SECRETS = {
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "EXA_API_KEY",
    "GITHUB_TOKEN",
    "AUTH_CODE",
    "WEBHOOK_SECRET",
}


@dataclass
class Call:
    name: str
    args: dict
    ok: bool
    output: str


@dataclass
class Problem:
    kind: str
    retry: str  # what the model is told to do about it
    note: str = ""  # appended to the reply when the model will not fix it
    rewrites: dict[str, str] = field(default_factory=dict)  # exact fixes in the text


def _args(part) -> dict:
    a = getattr(part, "args", None)
    if isinstance(a, dict):
        return a
    if isinstance(a, str):
        try:
            v = json.loads(a)
            return v if isinstance(v, dict) else {"_": a}
        except ValueError:
            return {"_": a}
    return {}


def _text(content) -> str:
    if isinstance(content, str):
        return content
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(content)


def ledger(messages) -> list[Call]:
    """Every tool call in `messages`, paired with its result by call id."""
    from pydantic_ai.messages import (
        ModelRequest,
        ModelResponse,
        RetryPromptPart,
        ToolCallPart,
        ToolReturnPart,
    )

    calls: dict[str, Call] = {}
    order: list[str] = []
    for m in messages or []:
        for p in getattr(m, "parts", []):
            if isinstance(m, ModelResponse) and isinstance(p, ToolCallPart):
                cid = p.tool_call_id or f"_{len(order)}"
                calls[cid] = Call(p.tool_name, _args(p), False, "")
                order.append(cid)
            elif isinstance(m, ModelRequest) and isinstance(p, ToolReturnPart):
                c = calls.get(p.tool_call_id)
                if c:
                    out = _text(p.content)
                    c.output = out
                    c.ok = not out.lstrip().startswith("ERROR")
                    if c.name == "bash" and re.match(r"exit=(?!0\b)\d+", out):
                        c.ok = False
            elif isinstance(m, ModelRequest) and isinstance(p, RetryPromptPart):
                c = calls.get(p.tool_call_id or "")
                if c:
                    c.output, c.ok = _text(p.content), False
    return [calls[c] for c in order]


def is_write(c: Call) -> bool:
    if not c.ok:
        return False
    if c.name == "regex_replace":
        return c.output.startswith("edited")
    if c.name == "github_api":
        return str(c.args.get("method", "GET")).upper() != "GET" and bool(
            re.match(r"status=2\d\d\b", c.output)
        )
    if c.name == "bash":
        return bool(_BASH_WRITE.search(str(c.args.get("command", ""))))
    return c.name in WRITE_TOOLS or any(f in c.name for f in _MCP_WRITE)


def summary(calls: list[Call], limit: int = 12) -> str:
    """'grep showOrder (no matches), read_file app.js, edit_file app.js (gagal)'."""
    out = []
    for c in calls[-limit:]:
        hint = next(
            (
                str(c.args[k])
                for k in ("path", "pattern", "command", "source", "name", "url", "task", "query")
                if c.args.get(k)
            ),
            "",
        )
        item = c.name + (f" {hint[:40]}" if hint else "")
        if not c.ok:
            item += " (gagal)"
        out.append(item)
    more = len(calls) - limit
    return ("..., " if more > 0 else "") + ", ".join(out) if out else "belum ada"


def human_summary(calls: list[Call], limit: int = 12) -> str:
    """Ringkasan langkah yang aman dibaca PEMILIK (tanpa nama tool/parameter).
    `summary()` tetap ada untuk log dan pesan ke model; yang ini untuk chat."""
    from tgagent import humanize

    out = []
    for c in calls[-limit:]:
        item = humanize.step(c.name, c.args)
        if not c.ok:
            item += " (gagal)"
        out.append(item)
    more = len(calls) - limit
    prefix = "(langkah-langkah awal dilewati) " if more > 0 else ""
    return prefix + ", ".join(out) if out else "belum ada"


# ---- rules -----------------------------------------------------------------

_NEG = re.compile(r"(belum|tidak|tak|bukan|jangan|gagal|nggak|gak)\s+(\w+\s+){0,1}$", re.IGNORECASE)

# "fixed / changed" needs a tool that changed files or a repo
_FIX_CLAIM = re.compile(
    r"\b(diperbaiki|dibetulkan|fixed)\b|"
    r"\b(sudah|telah|berhasil|selesai)\s+(saya\s+|kami\s+)?(di)?"
    r"(perbaiki|betulkan|ubah|edit|fix|update|tulis|ganti|commit|push)\w*",
    re.IGNORECASE,
)
# "added / removed / installed / scheduled" also accepts the assistant's own state tools
_DONE_CLAIM = re.compile(
    r"\b(sudah|telah|berhasil|selesai)\s+(saya\s+|kami\s+)?(di)?"
    r"(tambah|hapus|pasang|install|instal|simpan|jadwalkan)\w*",
    re.IGNORECASE,
)
STATE_TOOLS = {"routine_add", "routine_delete", "remember", "forget", "todo_write", "send_file"}

_OFFER = re.compile(
    r"\b(mau|perlu|ingin|boleh|apakah)\s+(saya\s+|aku\s+|kamu\s+|anda\s+|kita\s+)?"
    r"(saya\s+)?(cek|periksa|tes|test|lihat|verifikasi|pastikan)\w*[^.?\n]{0,60}\?",
    re.IGNORECASE,
)

_TOKEN_ASK = re.compile(
    r"\b(kirim|kirimkan|berikan|kasih|paste|tempel|tempelkan|bagikan|share|masukkan)\w*"
    r"\s+(\w+\s+){0,4}(token|pat|api[ _-]?key|password|kata sandi|secret)\b",
    re.IGNORECASE,
)
_TOKEN_SAFE = re.compile(r"tgagent secret|di mesin|\.env", re.IGNORECASE)

_SECRET_CMD = re.compile(r"tgagent\s+secret\s+([A-Za-z0-9_\-]+)")

_MISSING = re.compile(
    r"\b(repo|repositori|repository|file|berkas|folder|direktori|skill|konektor|branch|"
    r"fungsi|function|akun|user)\b[^.\n]{0,60}?\b(tidak ada|tidak ditemukan|tidak exist|"
    r"tidak eksis|belum ada|nggak ada|gak ada|does not exist|doesn't exist|not found)\b",
    re.IGNORECASE,
)

_DIAGNOSIS = re.compile(
    r"\b(bug|rusak|salah|keliru|crash|masalah\w*|penyebab\w*|biang|diperbaiki|perbaiki|fix\w*)\b",
    re.IGNORECASE,
)
# Jejak tool-call yang tidak boleh sampai ke pemilik (bocor 16 Des ke chat).
_TRACE_TEXT = re.compile(
    r"ToolCallPart|ToolReturnPart|ModelResponse|ModelRequest|tool_calls?\b|"
    r"functions\.\w+|assistant to=|<!?\s*/?\s*tool_[a-z_]*\s*>",
    re.IGNORECASE,
)


def _tool_leaks(reply: str, prompt: str, turn: list[Call], known: str = "") -> list[str]:
    """Nama tool internal yang muncul di jawaban pemilik.

    Dua tingkat, supaya tidak menuduh yang wajar:
    - nama bergaya internal (mengandung "_", mis. github_api/read_file): selalu
      dianggap bocor;
    - nama satu kata yang juga kata sehari-hari (grep, bash, glob, symbols):
      hanya kalau jelas dipakai sebagai argumen tool ("grep(" / "grep /x").
    Nama yang memang disebut pemilik sendiri, atau muncul di keluaran tool yang
    dibacanya, tidak dihitung: di situ menyebutnya justru benar.
    """
    from tgagent import humanize

    grounded = (
        prompt + "\n" + known + "\n" + "\n".join(_text(c.args) + "\n" + c.output for c in turn)
    ).lower()
    suspects = humanize.suspect_names()
    out = []
    for name in sorted(humanize.tool_names()):
        if name.lower() in grounded:
            continue
        if name in suspects:
            hit = re.search(rf"(?<![\w.]){re.escape(name)}(?![\w])", reply)
        else:
            hit = re.search(rf"(?<![\w.]){re.escape(name)}\s*[/(=]", reply)
        if hit:
            out.append(name)
    return out


_IDENT = re.compile(r"(?<![\w.$/])((?:[A-Za-z_$][\w$]*\.)*[A-Za-z_$][\w$]*)\(")

_COMMON = {
    "print",
    "len",
    "range",
    "open",
    "str",
    "int",
    "float",
    "dict",
    "list",
    "set",
    "map",
    "filter",
    "format",
    "join",
    "split",
    "append",
    "get",
    "post",
    "put",
    "fetch",
    "require",
    "import",
    "super",
    "self",
    "this",
    "main",
    "init",
    "log",
    "type",
    "repr",
    "sum",
    "min",
    "max",
    "sorted",
    "isinstance",
    "input",
    "then",
    "catch",
    "error",
    "warn",
    "info",
    "debug",
    "push",
    "pop",
    "keys",
    "values",
    "items",
    "run",
    "exec",
    "eval",
    "test",
    "assert",
    "return",
    "if",
    "for",
    "while",
}

# Telling the owner to do by hand what a tool could do.
_HANDOFF = re.compile(
    r"\b(secara manual|manual(ly)? (lewat|di|via)|lakukan (sendiri|manual)|"
    r"(buka|masuk ke|pergi ke)\s+(halaman\s+)?(settings|pengaturan|setelan)|"
    r"settings\s*(>|→|->)|klik\s+(tombol\s+)?\w+|"
    r"(di|lewat|melalui|via)\s+(ui|web|website|situs|dashboard)\s+github)",
    re.IGNORECASE,
)
_HOWTO = re.compile(
    r"\b(cara(nya)?|gimana|bagaimana|langkah|tutorial|jelaskan|how)\b", re.IGNORECASE
)
_CANT = re.compile(
    r"\b(tidak|tak|nggak|gak|belum)\s+(bisa|dapat|mampu)\s+(\w+\s+){0,3}?"
    r"(dari sini|lewat sini|di sini|otomatis|lewat api|via api|lewat bot)|"
    r"\b(di luar|bukan) (kemampuan|wewenang)ku\b|tidak punya akses",
    re.IGNORECASE,
)
_HTTP_STATUS = re.compile(r"(?:status=|HTTP |menjawab )(\d{3})\b")
_GITHUB_ACT = ("github_api",)
_GITHUB_MENTION = re.compile(r"github|\brepo\b|pages", re.IGNORECASE)


def _status(c: Call) -> int:
    m = _HTTP_STATUS.search(c.output or "")
    return int(m.group(1)) if m else 0


def _gh_tool(c: Call) -> bool:
    return c.name in _GITHUB_ACT or c.name.startswith("github_")


def _unauth_github(c: Call) -> bool:
    """An http_request/web_fetch to api.github.com: these never carry a token."""
    return c.name in ("http_request", "web_fetch") and "api.github.com" in str(
        c.args.get("url", "")
    )


_INSTALL_ASK = re.compile(r"\b(install|instal|pasang|pasangkan)\b", re.IGNORECASE)
_SKILLISH = re.compile(r"\b(skill|skills|superpowers?|github)\b|\w/\w", re.IGNORECASE)


# A write that lands in a skills folder or a SKILL.md: a home-made imitation.
_SKILL_FILE = re.compile(r"SKILL\.md|\.tgagent/skills|(^|[\s/'\"])skills/", re.IGNORECASE)


def install_request(prompt: str) -> bool:
    """The user asks to install a skill from outside (GitHub, a named pack)."""
    return bool(_INSTALL_ASK.search(prompt or "") and _SKILLISH.search(prompt or ""))


def _claims(reply: str, rx: re.Pattern) -> list[str]:
    out = []
    for m in rx.finditer(reply):
        if not _NEG.search(reply[max(0, m.start() - 20) : m.start()]):
            out.append(m.group(0))
    return out


def _secret_fix(name: str, connectors: list[str]) -> str:
    low = name.lower().removeprefix("mcp_").removesuffix("_token")
    low = re.sub(r"[^a-z0-9_]", "_", low)
    for c in connectors:
        if c in low or low in c:
            return f"MCP_{c.upper()}_TOKEN"
    return f"MCP_{low.upper()}_TOKEN" if low else "MCP_<NAMA>_TOKEN"


def identifiers(text: str) -> set[str]:
    out = set()
    for m in _IDENT.finditer(text):
        last = m.group(1).split(".")[-1]
        if len(last) >= 3 and last.lower() not in _COMMON:
            out.add(m.group(1))
    return out


def check(
    reply: str,
    turn: list[Call],
    *,
    prompt: str = "",
    known: str = "",
    connectors: list[str] | None = None,
) -> list[Problem]:
    """Problems in `reply` given the calls made this turn. `known` is text the
    reply may legitimately draw on: user messages and tool input/output from
    this and earlier turns, plus the tool names."""
    connectors = connectors or []
    problems: list[Problem] = []
    writes = [c for c in turn if is_write(c)]

    states = [c for c in turn if c.ok and c.name in STATE_TOOLS]
    claims = _claims(reply, _FIX_CLAIM) if not writes else []
    if not writes and not states:
        claims += _claims(reply, _DONE_CLAIM)
    if claims:
        failed = [
            c
            for c in turn
            if not c.ok and (c.name in WRITE_TOOLS or any(f in c.name for f in _MCP_WRITE))
        ]
        why = (
            f" Tool yang mengubah gagal: {summary(failed)}."
            if failed
            else " Tidak ada tool yang mengubah file/sistem yang berhasil di giliran ini."
        )
        problems.append(
            Problem(
                "unverified_claim",
                f'Jawabanmu mengklaim "{claims[0]}" padahal belum terjadi.{why} '
                "Kerjakan perubahannya sekarang dengan tool (baca file dulu, lalu edit_file/"
                "write_file, lalu cek hasilnya), atau tulis ulang jawaban sebagai usulan "
                "tanpa klaim sudah diperbaiki.",
                "(Catatan: tidak ada file yang diubah di giliran ini; yang di atas baru usulan, "
                "belum diterapkan.)",
            )
        )

    grounded = (
        known + "\n" + prompt + "\n" + "\n".join(_text(c.args) + "\n" + c.output for c in turn)
    )
    ghost = sorted(i for i in identifiers(reply) if i.split(".")[-1] not in grounded)
    # Only a diagnosis of existing code must be grounded; new code the user
    # asked for (an example, a snippet) naturally has new names.
    if (
        len(ghost) >= 2
        and _DIAGNOSIS.search(reply)
        and not re.search(r"\busulan", reply, re.IGNORECASE)
    ):
        names = ", ".join(ghost[:6])
        problems.append(
            Problem(
                "ungrounded_code",
                f"Kamu menyebut {names} padahal nama itu tidak muncul di file atau output "
                "tool mana pun yang sudah kamu lihat. Jangan mengarang kode. Cari dulu "
                "(grep/list_dir/read_file); kalau memang tidak ada, katakan tidak ketemu, "
                "sebut di mana sudah dicari, dan tanya file/repo mana yang dimaksud. "
                "Kalau itu kode usulan baru, tulis jelas sebagai usulan.",
                f"(Catatan: {names} tidak ditemukan di file yang dibaca; anggap dugaan, belum dicek.)",
            )
        )

    if _OFFER.search(reply):
        problems.append(
            Problem(
                "offer_to_check",
                'Jangan menawarkan "mau saya cek?". Kalau bisa dicek dengan tool '
                "(mcp_list, mcp_test, list_dir, grep, web_fetch, bash, dll), cek sekarang lalu "
                "laporkan hasilnya. Aksi yang tidak bisa dibatalkan tetap minta konfirmasi.",
            )
        )

    for m in _TOKEN_ASK.finditer(reply):
        before = reply[max(0, m.start() - 25) : m.start()]
        window = reply[max(0, m.start() - 80) : m.end() + 80]
        if _NEG.search(before) or re.search(r"\b(jangan|dilarang)\b", before, re.IGNORECASE):
            continue
        if _TOKEN_SAFE.search(window):
            continue
        problems.append(
            Problem(
                "token_in_chat",
                "Jangan pernah meminta token/PAT/API key lewat chat. Pemilik memasangnya di "
                "mesin bot: tgagent secret MCP_<NAMA>_TOKEN (mis. MCP_GITHUB_TOKEN), lalu "
                "/mcp test <nama>. Tulis ulang jawabannya dengan jalur itu.",
                "(Catatan: jangan kirim token lewat chat. Pasang di mesin bot dengan "
                "tgagent secret MCP_<NAMA>_TOKEN.)",
            )
        )
        break

    bad = {}
    for m in _SECRET_CMD.finditer(reply):
        name = m.group(1)
        if name in KNOWN_SECRETS or re.fullmatch(r"MCP_[A-Z0-9_]+_TOKEN", name):
            continue
        bad[m.group(0)] = f"tgagent secret {_secret_fix(name, connectors)}"
    if bad:
        pairs = "; ".join(f"{k} -> {v}" for k, v in bad.items())
        problems.append(
            Problem(
                "wrong_secret_name",
                f"Nama secret salah: {pairs}. Token konektor MCP selalu bernama "
                "MCP_<NAMA>_TOKEN sesuai nama konektornya (cek dengan mcp_list).",
                rewrites=bad,
            )
        )

    if _MISSING.search(reply) and not turn:
        problems.append(
            Problem(
                "unchecked_missing",
                "Kamu menyimpulkan sesuatu tidak ada tanpa memeriksa apa pun di giliran ini. "
                "Cek dulu dengan tool (list_dir/grep, github_api atau konektor github, "
                "skill_list, mcp_list). 404 = salah nama atau tidak ada akses.",
                "(Catatan: belum dicek dengan tool di giliran ini.)",
            )
        )

    gh_tried = any(_gh_tool(c) for c in turn)
    anon = [c for c in turn if _unauth_github(c) and _status(c) in (401, 403, 404)]
    if anon and not gh_tried:
        problems.append(
            Problem(
                "unauthenticated_github",
                f"{summary(anon)} memanggil api.github.com TANPA token, jadi repo private "
                f"selalu tampak {_status(anon[0])}. Ulangi dengan github_api (membawa token "
                "GitHub pemilik) sebelum menyimpulkan apa pun.",
                "(Catatan: dicek tanpa token GitHub; repo private memang tampak 404 tanpa token.)",
            )
        )

    howto = bool(_HOWTO.search(prompt or ""))
    if (
        _HANDOFF.search(reply)
        and not howto
        and not gh_tried
        and _GITHUB_MENTION.search(prompt + "\n" + reply)
    ):
        problems.append(
            Problem(
                "manual_handoff",
                "Kamu menyuruh pemilik mengerjakannya manual di web/UI, padahal github_api bisa "
                "melakukannya dengan token pemilik (Pages, settings, visibilitas, releases, dll). "
                "Kerjakan sendiri dengan github_api. Kalau GitHub menolak, laporkan status dan "
                "alasan aslinya lalu tawarkan jalan keluar yang bisa kamu jalankan.",
                "(Catatan: ini belum dicoba lewat jalur GitHub.)",
            )
        )

    if _CANT.search(reply):
        failed = [c for c in turn if _status(c) >= 400 or not c.ok]
        codes = {str(_status(c)) for c in failed if _status(c)}
        if not turn:
            problems.append(
                Problem(
                    "cant_untried",
                    "Kamu bilang tidak bisa tanpa mencoba apa pun. Coba dulu dengan tool yang ada "
                    "(github_api, bash, konektor MCP, http_request), lalu laporkan hasil nyatanya.",
                    "(Catatan: belum dicoba dengan tool di giliran ini.)",
                )
            )
        elif codes and not any(code in reply for code in codes):
            problems.append(
                Problem(
                    "vague_failure",
                    f"Kamu bilang tidak bisa, tapi tidak menyebut jawaban sebenarnya (status "
                    f"{', '.join(sorted(codes))}) dari {summary(failed)}. Laporkan status dan "
                    "alasan asli dari output tool, lalu tawarkan jalan keluar konkret yang bisa "
                    "kamu jalankan (dengan persetujuan bila perlu).",
                    f"(Catatan: server menjawab status {', '.join(sorted(codes))}; lihat alasannya "
                    "di output tool.)",
                )
            )

    if install_request(prompt) and any(
        c.ok and is_write(c) and _SKILL_FILE.search(_text(c.args)) for c in turn
    ):
        problems.append(
            Problem(
                "faked_skill",
                "User minta MEMASANG skill dari luar, tapi kamu menulis file skill sendiri. "
                "Skill hanya dipasang lewat terminal: tgagent skill install <owner/repo>.",
                "(Catatan: file skill di atas ditulis sendiri, bukan dipasang dari sumbernya.)",
            )
        )

    leaks = _tool_leaks(reply, prompt, turn, known)
    if leaks or _TRACE_TEXT.search(reply):
        what = ", ".join(leaks[:4]) if leaks else "sintaks pemanggilan tool yang mentah"
        problems.append(
            Problem(
                "tool_leak",
                f"Jawabanmu memuat detail internal ({what}). Pemilik tidak perlu tahu nama tool, "
                "parameter, atau sintaks pemanggilan tool: itu urusan dapur. Tulis ulang dalam "
                'bahasa manusia, sebut APA yang kamu kerjakan (mis. "masih saya kerjakan, langkah '
                'terakhir: membaca halaman repo car-racer di GitHub"), bukan nama tool atau '
                "argumennya.",
                "(Catatan: detail teknis langkah tadi tidak ditampilkan.)",
            )
        )
    return problems


def retry_message(problems: list[Problem]) -> str:
    body = "\n".join(f"- {p.retry}" for p in problems)
    return (
        "PEMERIKSAAN OTOMATIS sebelum jawaban dikirim menemukan masalah:\n"
        + body
        + "\nPerbaiki sekarang: jalankan langkah yang kurang dengan tool, lalu tulis ulang "
        "jawaban akhir yang hanya memuat hal yang terbukti dari hasil tool."
    )


def patch(reply: str, problems: list[Problem]) -> str:
    """Last resort when the model keeps the problem: fix what is exact, note the rest."""
    for p in problems:
        for old, new in p.rewrites.items():
            reply = reply.replace(old, new)
    notes = [p.note for p in problems if p.note]
    return reply + ("\n\n" + "\n".join(dict.fromkeys(notes)) if notes else "")
