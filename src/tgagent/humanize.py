"""Teks untuk manusia: ubah langkah internal jadi bahasa Indonesia biasa.

Temuan 16 Des: chat pemilik menerima "Masih dikerjakan. Langkah terakhir:
github_api /repos/owner/car-racer/page" - nama tool dan endpoint mentah bocor
ke percakapan. Nama tool, skema/parameter, dan sintaks tool-call adalah detail
internal: yang berguna bagi pemilik adalah APA yang sedang dikerjakan.

Modul ini satu tempat untuk itu:
- `step()`/`steps_text()`: langkah internal -> kalimat Indonesia ("mengakses
  GitHub repo owner/car-racer"), dipakai untuk catatan progres dan ringkasan.
- `scrub()`: jaring pengaman terakhir sebelum teks dikirim ke chat: baris jejak
  tool-call dibuang, nama tool yang masih lolos diganti frasa netral, kecuali
  pemilik sendiri yang menanyakan nama tool itu.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

# (frasa umum, cetakan detail) per tool. Cetakan kosong = tanpa detail.
# Detail selalu disaring: hanya nama file/repo/host/pola yang aman, bukan
# parameter mentah.
_INFO: dict[str, tuple[str, str]] = {
    "read_file": ("membaca file", "{d}"),
    "write_file": ("menulis file", "{d}"),
    "edit_file": ("mengubah file", "{d}"),
    "regex_replace": ("mengganti teks di banyak file", ""),
    "list_dir": ("melihat isi folder", "{d}"),
    "glob": ("mencari file", '"{d}"'),
    "grep": ("mencari", '"{d}" di dalam file'),
    "symbols": ("memetakan definisi kode", "{d}"),
    "bash": ("menjalankan perintah di sandbox", "({d})"),
    "run_target": ("menjalankan program", "{d}"),
    "run_pytest": ("menjalankan test", "{d}"),
    "web_fetch": ("membaca halaman web", "{d}"),
    "web_search": ("mencari di web", '"{d}"'),
    "http_request": ("memanggil API", "{d}"),
    "browser_screenshot": ("membuka halaman di browser", "{d}"),
    "github_api": ("mengakses GitHub", "{d}"),
    "json_query": ("membaca data JSON", "{d}"),
    "code_stats": ("menghitung statistik kode", "{d}"),
    "git_diff": ("memeriksa perubahan repo", "{d}"),
    "git_log": ("membaca riwayat repo", "{d}"),
    "git_commit": ("membuat commit", "{d}"),
    "python_ast": ("menganalisis struktur kode Python", "{d}"),
    "python_check": ("memeriksa sintaks Python", "{d}"),
    "python_imports": ("memeriksa impor Python", "{d}"),
    "python_complexity": ("mengukur kompleksitas kode", "{d}"),
    "python_callgraph": ("memetakan alur pemanggilan", "{d}"),
    "python_security": ("memindai keamanan kode", "{d}"),
    "science_research": ("meneliti topik teknis", "{d}"),
    "add_tool": ("menyiapkan tool baru (butuh persetujuanmu)", ""),
    "delegate": ("menugaskan sub-agent", ""),
    "todo_read": ("membaca daftar tugas", ""),
    "todo_write": ("memperbarui daftar tugas", ""),
    "remember": ("mencatat ke memori", ""),
    "forget": ("menghapus dari memori", ""),
    "list_memories": ("membaca memori", ""),
    "skill_list": ("mendaftar skill", ""),
    "skill_read": ("membaca skill", "{d}"),
    "skill_install": ("memasang skill", "{d}"),
    "mcp_list": ("mendaftar konektor", ""),
    "mcp_test": ("menguji konektor", "{d}"),
    "mcp_remove": ("menutup akses konektor", ""),
    "routine_add": ("menjadwalkan routine", "{d}"),
    "routine_list": ("mendaftar routine", ""),
    "routine_delete": ("menghentikan routine", ""),
    "send_file": ("mengirim file", "{d}"),
    "view_image": ("melihat gambar", "{d}"),
    "read_document": ("membaca dokumen", "{d}"),
    "system_status": ("memeriksa status mesin bot", ""),
    "ask_choice": ("menanyakan pilihanmu", ""),
    "send_update": ("mengirim kabar", ""),
}

# Nama tool konektor MCP berbentuk <konektor>_<tool>; awalan yang dikenali
# dipetakan ke frasa manusia. Tidak pernah masuk daftar nama-terlarang: kata
# "github"/"mcp" juga muncul wajar di percakapan pemilik.
_PREFIXES = {
    "mcp": "memakai konektor MCP",
    "github": "memakai konektor GitHub",
    "netlify": "memakai konektor Netlify",
    "instabox": "memakai konektor InstaBox",
    "slack": "memakai konektor Slack",
    "gmail": "memakai konektor Gmail",
    "gcal": "memakai konektor Google Calendar",
    "gdrive": "memakai konektor Google Drive",
    "browser": "mengendalikan browser",
}

_GENERIC = "mengerjakan langkah internal"

_CTRL = re.compile(r"[\x00-\x1f\x7f]+")
_SPACE = re.compile(r"\s+")
_UNSAFE = re.compile(r"[^\w.,\-/ @()*+]+")
_WORD = re.compile(r"^[A-Za-z][\w.\-]{0,19}$")
_REPO = re.compile(r"/repos/([\w.\-]+/[\w.\-]+)")
_HOST = re.compile(r"^[a-z]+://([^/?#]+)")

# Jejak tool-call / pesan internal yang tidak boleh sampai ke chat.
_TRACE_LINE = re.compile(
    r"(ToolCallPart|ToolReturnPart|ModelRequest|ModelResponse|tool_calls?\b|functions\.\w+|"
    r"assistant to=|<\s*/?\s*tool_[a-z_]*\s*>|\bToolCall\b)",
    re.IGNORECASE,
)
_TRACE_INLINE = re.compile(
    r"(ToolCallPart\([^\n]*|ToolReturnPart\([^\n]*|<\s*/?\s*tool_[a-z_]*\s*>|"
    r"assistant to=functions\.\w+|functions\.\w+\([^\n]*|\{\s*\"tool_call[a-z_]*\"[^\n]*)",
    re.IGNORECASE,
)

_TOOL_NAMES: set[str] | None = None


def tool_names() -> set[str]:
    """Nama semua tool yang benar-benar terpasang (termasuk MCP/dinamis bila
    bisa diimpor). Tidak pernah melempar: dipakai juga di jalur kirim chat."""
    global _TOOL_NAMES
    if _TOOL_NAMES is not None:
        return _TOOL_NAMES
    names = set(_INFO)
    try:
        from tgagent import tools

        names |= {getattr(t, "__name__", "") for t in tools.ALL}
        names |= {getattr(t, "__name__", "") for t in getattr(tools, "DYNAMIC", []) or []}
    except Exception as e:  # noqa: BLE001 - daftar cadangan (_INFO) sudah cukup
        logger.debug("daftar nama tool tidak bisa dibaca: %s: %s", type(e).__name__, e)
    _TOOL_NAMES = {n for n in names if n and len(n) > 2}
    return _TOOL_NAMES


def suspect_names() -> set[str]:
    """Nama yang jelas-jelas internal: mengandung "_" (gaya penamaan tool),
    atau berupa <konektor>_<tool>. Kata sehari-hari yang kebetulan sama dengan
    nama tool (grep, bash, glob, symbols) tidak dimasukkan: pemilik sendiri
    memakai kata itu, dan menggantinya malah merusak kalimat."""
    return {n for n in tool_names() if "_" in n}


def _short(value, cap: int = 40) -> str:
    text = _CTRL.sub(" ", str(value))
    text = _SPACE.sub(" ", _UNSAFE.sub(" ", text)).strip(" .")
    return text[:cap].strip()


def _detail(name: str, args: dict) -> str:
    """Detail yang aman untuk manusia; tidak pernah parameter mentah."""
    if name == "github_api":
        m = _REPO.search(str(args.get("path", "")))
        return f"repo {m.group(1)}" if m else ""
    url = args.get("url")
    if name in ("web_fetch", "http_request", "browser_screenshot") and url:
        m = _HOST.match(str(url))
        return m.group(1) if m else ""
    if name == "bash":
        first = str(args.get("command", "")).strip().split(" ")[0]
        first = first.split("/")[-1]
        return _short(first, 20) if _WORD.match(first) else ""
    if name in ("grep", "glob"):
        return _short(args.get("pattern", ""), 30)
    if name == "git_commit":
        return ""
    for key in ("path", "file", "name", "source", "key", "task", "query", "when", "title"):
        value = args.get(key)
        if value:
            text = _short(value)
            if (
                name
                in (
                    "read_file",
                    "write_file",
                    "edit_file",
                    "list_dir",
                    "read_document",
                    "send_file",
                    "view_image",
                    "skill_read",
                    "symbols",
                    "todo_read",
                    "schema",
                    "code_stats",
                    "python_ast",
                    "python_check",
                    "python_imports",
                    "python_complexity",
                    "python_callgraph",
                    "python_security",
                    "run_pytest",
                    "run_target",
                    "json_query",
                    "git_diff",
                    "git_log",
                )
                and "/" in text
            ):
                text = text.rsplit("/", 1)[-1]  # cukup nama berkasnya
            return text
    return ""


def _mcp_phrase(name: str) -> str:
    head = name.split("_", 1)[0]
    return _PREFIXES.get(head, "")


def step(name: str, args: dict | None = None) -> str:
    """Satu langkah internal -> kalimat Indonesia tanpa nama tool."""
    args = args or {}
    info = _INFO.get(name)
    generic = info[0] if info else (_mcp_phrase(name) or _GENERIC)
    detail = _detail(name, args) if info else ""
    out = (
        f"{generic} {info[1].format(d=detail)}".strip() if info and detail and info[1] else generic
    )
    return _clean(out)


def steps_text(steps, limit: int = 5) -> str:
    """Gabungkan langkah jadi satu baris; kalau ada yang terbuang, sebutkan."""
    steps = [s for s in (steps or []) if s]
    if not steps:
        return ""
    shown = steps[-limit:]
    extra = len(steps) - len(shown)
    return (f"({extra} langkah sebelumnya), " if extra > 0 else "") + ", ".join(shown)


def _clean(text: str) -> str:
    """Jaminan keras: hasilnya tidak memuat nama tool apa pun."""
    text = _SPACE.sub(" ", _CTRL.sub(" ", text)).strip()
    return _strip_names(text)


def _strip_names(text: str, keep: str = "") -> str:
    """Ganti nama tool internal dengan frasa netral. Frasa pengganti harus
    tetap masuk akal kalau muncul di tengah kalimat."""
    names = suspect_names()
    if keep:
        keep_low = keep.lower()
        names = {n for n in names if n.lower() not in keep_low}
    for n in sorted(names, key=len, reverse=True):
        text = re.sub(rf"(?<![\w.]){re.escape(n)}(?![\w])", "langkah internal", text)
    return text


# Endpoint/parameter API mentah (diawali "/"): "/repos/owner/car-racer/pages".
# Path berkas relatif (src/tgagent/bot.py) sengaja dibiarkan: itu berguna.
_API_PATH = re.compile(r"(?<![\w/])/[A-Za-z][\w.\-]*(?:/[\w.\-]+)+/?")

# Path absolut di mesin pemilik adalah BUKTI yang dia minta ("sebut path-nya"),
# jadi tidak boleh ikut dibuang bersama endpoint API. Dulu scrub menghapus semua
# pola mirip path, termasuk /home/.../app.py, setiap kali ada nama tool yang
# perlu disensor.
_FS_ROOTS = (
    "/home",
    "/usr",
    "/etc",
    "/var",
    "/tmp",
    "/opt",
    "/srv",
    "/root",
    "/data",
    "/mnt",
    "/media",
    "/sbin",
    "/bin",
    "/lib",
    "/boot",
    "/proc",
    "/dev",
    "/run",
    "/snap",
)
_FILE_EXT = re.compile(
    r"\.(py|js|ts|tsx|jsx|json|md|txt|ya?ml|toml|cfg|ini|html|css|sh|db|log|pdf|csv|xlsx?)$",
    re.IGNORECASE,
)


def _drop_api_paths(text: str) -> str:
    """Buang endpoint API, sisakan path berkas nyata."""

    def repl(m: re.Match) -> str:
        path = m.group(0)
        if path.startswith(_FS_ROOTS) or _FILE_EXT.search(path.rstrip("/")):
            return path
        return ""

    return _API_PATH.sub(repl, text)


def scrub(text: str, prompt: str = "") -> str:
    """Bersihkan teks sebelum dikirim ke chat.

    Baris yang memuat jejak pemanggilan tool dibuang; nama tool yang masih lolos
    diganti frasa netral - kecuali pemilik sendiri yang menyebutnya (dia boleh
    bertanya soal kapabilitas bot). `prompt` = pesan pemilik giliran ini.

    Baris dan spasi asli dipertahankan sebanyak mungkin: yang berubah hanya
    bagian yang memang detail internal.
    """
    if not text:
        return text
    changed = False
    kept = []
    for line in text.split("\n"):
        if _TRACE_LINE.search(line):
            cleaned = _SPACE.sub(" ", _TRACE_INLINE.sub("", line)).strip(" ,;:-")
            changed = True
            if not cleaned:
                continue
            line = cleaned
        kept.append(line)
    text = "\n".join(kept)
    before = text
    text = _strip_names(text, prompt)
    if changed or text != before:
        # Nama tool sudah dibuang: sisa argumen/endpoint mentahnya ikut dibuang.
        text = _drop_api_paths(text)
        text = re.sub(r"[ \t]+([,;.])", r"\1", text)
        text = text.replace(" :", ":")
    return text
