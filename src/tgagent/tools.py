"""Agent tools. Every filesystem access goes through policy.resolve()."""

import ast
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shlex
import signal
import time
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from tgagent import config, policy, runtime

logger = logging.getLogger(__name__)
from tgagent.toolcore import (
    GITHUB_TOKEN_VARS,
    OUT_MAX,
    _logged,
    _outcome,  # noqa: F401 - dipakai tes & modul lain lewat tgagent.tools
    _trim,
    github_token,
)

BASH_TIMEOUT = 120

# grep dan symbols memanggil ripgrep. Tanpa rg, create_subprocess_exec gagal
# dengan FileNotFoundError yang tidak menjelaskan apa pun ke pengguna.
RG_MISSING = (
    "ERROR: ripgrep (rg) belum terpasang: tool grep dan symbols butuh itu. "
    "Pasang: sudo apt install ripgrep (Fedora: sudo dnf install ripgrep). "
    "Cek: tgagent doctor"
)


def _pids_under(pid: int) -> list[int]:
    """Every live descendant of `pid`, from /proc (Linux).

    bwrap starts the payload in its own session (`--new-session`), so bash and
    whatever it spawned sit in a different process group than bwrap itself: a
    single process-group kill cannot reach them.
    """
    children: dict[int, list[int]] = {}
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as f:
                stat = f.read()
        except OSError:
            continue
        # Field 4 is ppid; comm (field 2) may contain spaces and parentheses.
        rest = stat[stat.rfind(b")") + 2 :].split()
        if len(rest) < 2:
            continue
        children.setdefault(int(rest[1]), []).append(int(entry))
    out: list[int] = []
    stack = [pid]
    while stack:
        for child in children.get(stack.pop(), []):
            out.append(child)
            stack.append(child)
    return out


def _kill_now(proc, group: bool = False) -> None:
    """Kill without awaiting, for the cancellation path.

    Saat turn dibatalkan (batas giliran, shutdown), `communicate()` ikut
    dibatalkan dan perintah di dalam bwrap TIDAK dimatikan oleh jalur timeout
    tool itu sendiri: ia terus jalan sampai BASH_TIMEOUT habis. Di sini tidak
    ada await, karena task-nya sedang dibatalkan.
    """
    if group:
        for victim in _pids_under(proc.pid):
            with contextlib.suppress(ProcessLookupError, OSError):
                os.kill(victim, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


async def _kill_tree(proc, group: bool = False) -> None:
    """Stop a child that blew its deadline, and reap it.

    `group=True` takes down the whole tree. bash runs as `bwrap ... bash -c`,
    and bwrap puts that payload in a new session, so killing only the direct
    child left the real command (and its children) running after the tool had
    already returned: a timed-out test run kept burning CPU forever.
    """
    if group:
        for victim in _pids_under(proc.pid):
            with contextlib.suppress(ProcessLookupError, OSError):
                os.kill(victim, signal.SIGKILL)
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()
    with contextlib.suppress(Exception):
        await proc.wait()


def _human_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{n} B"


def _net_error(url: str, exc: Exception) -> str:
    """A network failure as the agent needs it: which host, what went wrong,
    and one next step. Replaces a bare "ConnectError: [Errno -2]"."""
    host = urlparse(url).hostname or url
    kind = type(exc).__name__
    hint = {
        "ConnectError": "host tidak bisa dihubungi (cek ejaan/DNS, atau layanannya mati)",
        "ConnectTimeout": "koneksi ke host melebihi batas waktu",
        "ReadTimeout": "host menerima permintaan tapi tidak mengirim balasan (batas 20s)",
        "WriteTimeout": "permintaan tidak selesai dikirim ke host",
        "PoolTimeout": "terlalu banyak permintaan menunggu koneksi",
        "RemoteProtocolError": "host memutus koneksi sebelum balasan selesai",
        "TooManyRedirects": "redirect terlalu banyak",
        "InvalidURL": "URL tidak valid",
        "ProxyError": "proxy bot menolak koneksi ini",
    }.get(kind, "coba lagi setelah beberapa saat")
    return (
        f"ERROR: gagal mengakses {host} ({kind}). {hint}. "
        "Halaman butuh JavaScript? Pakai browser_screenshot."
    )


async def _read_capped(resp, limit: int) -> tuple[bytes, bool]:
    """Body bytes up to `limit`, plus whether the response had more.

    Read in chunks and stop at the cap: `resp.read()` (and `resp.text`) built
    the whole body in memory first, so one huge page could exhaust RAM on a
    small VPS.
    """
    buf = bytearray()
    async for chunk in resp.aiter_bytes(65536):
        buf += chunk
        if len(buf) > limit:
            return bytes(buf[:limit]), True
    return bytes(buf), False


@_logged("read_file")
async def read_file(path: str, start: int = 1, end: int = 0) -> str:
    """Baca isi file teks di sandbox (start/end nomor baris 1-based; end=0 berarti sampai habis).
    Pakai untuk file yang sudah kamu tahu. Untuk MENCARI sesuatu, pakai grep (isi file) atau
    glob (nama file) — bukan read_file satu per satu. File besar: batasi start/end."""
    p = policy.resolve(path)
    # Baca sampai batas byte saja: satu file log 500 MB dulu masuk RAM utuh dan
    # bisa mematikan bot. Batasnya diatur MAX_READ_BYTES.
    limit = config.bytes_setting("MAX_READ_BYTES", config.DEFAULT_MAX_READ_BYTES)
    with p.open("rb") as f:
        data = f.read(limit + 1)  # +1 byte: cukup untuk tahu masih ada sisanya
    cut = len(data) > limit
    lines = data[:limit].decode("utf-8", errors="replace").splitlines()
    end = end or len(lines)
    chunk = lines[max(start - 1, 0) : end]
    numbered = "\n".join(f"{i + start:>5}\t{ln}" for i, ln in enumerate(chunk))
    out = _trim(numbered) or "(empty file)"
    if cut:
        out += (
            f"\n...<file lebih besar dari MAX_READ_BYTES ({_human_bytes(limit)}): "
            f"hanya bagian itu yang dibaca, sisanya tidak ditampilkan>"
        )
    return out


@_logged("write_file")
async def write_file(path: str, content: str) -> str:
    """Tulis file baru atau timpa seluruh isinya (di dalam sandbox). Pakai untuk membuat file atau
    menulis ulang isinya. Untuk mengubah sedikit bagian saja, pakai edit_file supaya sisanya
    tidak perlu ditulis ulang (dan tidak berisiko hilang)."""
    p = policy.resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"wrote {len(content)} chars to {policy.rel(p)}"


@_logged("edit_file")
async def edit_file(path: str, old: str, new: str) -> str:
    """Ganti satu kemunculan unik `old` dengan `new` (di dalam sandbox). Pakai untuk perubahan
    kecil di file besar: salin `old` persis dari hasil read_file/grep. Gagal bila `old` tidak ada
    atau muncul lebih dari sekali — itu disengaja; persempit cuplikannya, jangan pakai cara kasar."""
    p = policy.resolve(path)
    text = p.read_text()
    n = text.count(old)
    if n != 1:
        return f"ERROR: `old` matched {n} times in {policy.rel(p)}; must match exactly once"
    p.write_text(text.replace(old, new, 1))
    return f"edited {policy.rel(p)}"


@_logged("list_dir")
async def list_dir(path: str = ".") -> str:
    """Daftar isi satu folder (folder berakhiran /). Pakai untuk "apa isi folder ini". Untuk mencari
    file berdasarkan nama/pola di banyak folder, pakai glob."""
    p = policy.resolve(path)
    entries = sorted(p.iterdir(), key=lambda e: (not e.is_dir(), e.name))
    return "\n".join(e.name + ("/" if e.is_dir() else "") for e in entries[:200]) or "(empty)"


@_logged("glob")
async def glob(pattern: str, path: str = ".") -> str:
    """Cari file berdasarkan pola glob, mis. '**/*.py' atau 'tests/**/*.json' (tetap di dalam
    sandbox). Pakai kalau yang kamu tahu adalah nama/ekstensinya. Kalau yang kamu tahu isinya
    ("file mana yang menyebut X"), pakai grep."""
    p = policy.resolve(path)
    pattern = policy.check_glob(pattern)
    hits: list[str] = []
    for f in p.glob(pattern):
        try:
            # resolve() too: a symlink inside the sandbox must not leak files
            # outside it, and rel() refuses anything that still lands outside.
            hits.append(policy.rel(f.resolve()))
        except (ValueError, policy.PolicyError):
            continue
        if len(hits) >= 200:  # cap while iterating, not after materialising
            break
    return "\n".join(hits) or "(no matches)"


@_logged("grep")
async def grep(pattern: str, path: str = ".", glob_filter: str = "") -> str:
    """Cari teks di dalam file dengan ripgrep (glob_filter mis. '*.py'). Pakai untuk melacak
    pemakaian fungsi/string, memeriksa sisa referensi setelah refactor, dan menemukan definisi
    cepat. Persempit path/pola supaya hasilnya tidak ribuan baris."""
    p = policy.resolve(path)
    cmd = ["rg", "-n", "--no-heading", "-m", "50", "--", pattern]
    if glob_filter:
        cmd += ["-g", policy.check_glob(glob_filter)]
    cmd.append(str(p))
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except FileNotFoundError:
        return RG_MISSING
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 30)
    except (asyncio.TimeoutError, TimeoutError):
        await _kill_tree(proc)
        return "ERROR: grep timed out after 30s"
    except asyncio.CancelledError:
        _kill_now(proc)
        raise
    body = (out + err).decode(errors="replace").replace(str(policy.ROOT) + "/", "")
    return _trim(body.strip()) or "(no matches)"


@_logged("symbols")
async def symbols(path: str = ".") -> str:
    """Daftar definisi function/class Python (nama + file:baris) lewat ripgrep; cepat untuk repo
    besar. Pakai untuk peta kode. Untuk siapa memanggil siapa, atau kandidat kode mati, pakai
    python_callgraph."""
    p = policy.resolve(path)
    try:
        proc = await asyncio.create_subprocess_exec(
            "rg",
            "-n",
            "--no-heading",
            r"^(class |def |async def )",
            str(p),
            stdout=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        return RG_MISSING
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
    except (asyncio.TimeoutError, TimeoutError):
        await _kill_tree(proc)
        return "ERROR: symbols timed out after 30s"
    except asyncio.CancelledError:
        _kill_now(proc)
        raise
    body = out.decode(errors="replace").replace(str(policy.ROOT) + "/", "")
    return _trim(body.strip()[: OUT_MAX * 2]) or "(no definitions)"


@_logged("bash")
async def bash(command: str, cwd: str = ".") -> str:
    """Jalankan perintah shell di sandbox (batas 120 detik, perintah berbahaya diblokir, keluaran
    dipotong). Pakai untuk hal yang tidak ada tool khususnya (mis. pip, git log, hitung file).
    JANGAN pakai bash untuk membaca atau mencari file: read_file/grep/glob/list_dir lebih tepat
    dan hasilnya lebih rapi dibaca."""
    policy.check_command(command)
    p = policy.resolve(cwd)
    if not policy.have_bwrap():
        return "ERROR: bubblewrap is not installed; bash is disabled for safety"
    proc = await asyncio.create_subprocess_exec(
        *policy.bwrap_argv(),
        "/bin/bash",
        "-c",
        command,
        cwd=str(p),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), BASH_TIMEOUT)
    except (asyncio.TimeoutError, TimeoutError):
        # bwrap, bash and everything bash started: a plain proc.kill() left the
        # real command running (see _kill_tree).
        await _kill_tree(proc, group=True)
        return f"ERROR: timed out after {BASH_TIMEOUT}s"
    except asyncio.CancelledError:
        _kill_now(proc, group=True)  # turn dibatalkan: jangan tinggalkan perintahnya
        raise
    text = out.decode(errors="replace")
    if proc.returncode != 0 and text.lstrip().startswith("bwrap:"):
        # bwrap sendiri yang gagal, bukan perintahnya. Kirim penyebabnya, bukan
        # stderr mentah yang dibaca model sebagai kesalahan perintahnya.
        first = text.strip().splitlines()[0][:200]
        return f"ERROR: sandbox shell tidak bisa dijalankan di mesin ini: {first}. Jalankan `tgagent doctor`."
    return _trim(f"exit={proc.returncode}\n{text}")


@_logged("web_fetch")
async def web_fetch(url: str) -> str:
    """Ambil satu URL dan kembalikan teksnya (tag HTML dibuang, dipotong). Tanpa token: halaman
    yang butuh login tampak 403/404 di sini — itu bukan bukti halaman/repo tidak ada. Perlu
    JavaScript atau teksnya kosong: pakai browser_screenshot. API JSON: http_request."""
    if not url.startswith(("http://", "https://")):
        return "ERROR: url must start with http:// or https://"
    policy.check_url(url)
    limit = config.bytes_setting("MAX_FETCH_BYTES", config.DEFAULT_MAX_FETCH_BYTES)
    status, encoding, body, cut = 0, "utf-8", b"", False
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as c:
            # follow redirects by hand so every hop is re-checked
            for _ in range(5):
                async with c.stream(
                    "GET", url, headers={"User-Agent": "Mozilla/5.0 telegram-agent"}
                ) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = str(httpx.URL(url).join(r.headers["location"]))
                        policy.check_url(url)
                        continue
                    status = r.status_code
                    encoding = getattr(r, "charset_encoding", None) or "utf-8"
                    body, cut = await _read_capped(r, limit)
                break
    except (httpx.HTTPError, OSError) as exc:
        # Jaringan mati / DNS gagal / TLS ditolak: sebut host-nya dan langkah
        # berikutnya, jangan menyerahkan "ConnectError" mentah.
        return _net_error(url, exc)
    try:
        text = body.decode(encoding, errors="replace")
    except LookupError:  # charset ngawur dari server
        text = body.decode("utf-8", errors="replace")
    if "<html" in text[:500].lower():
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"\s+", " ", text)
    out = f"status={status}\n{text.strip()}"
    if cut:
        out += (
            f"\n...<halaman lebih besar dari MAX_FETCH_BYTES ({_human_bytes(limit)}): "
            f"hanya bagian itu yang dibaca>"
        )
    return _trim(out)


@_logged("python_ast")
async def python_ast(path: str, kind: str = "all") -> str:
    """Analyze Python source with the AST: classes/functions/imports/calls/globals.

    kind: 'all' | 'functions' | 'classes' | 'imports' | 'calls' | 'globals'.
    Never executes the code — pure static parse.
    """
    src = policy.resolve(path).read_text(errors="replace")
    try:
        tree = ast.parse(src, filename=path)
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    out: list[str] = []
    want = lambda k: kind in ("all", k)
    if want("functions"):
        fns = [
            f"{n.name}:{n.lineno}"
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        out.append("FUNCTIONS (" + str(len(fns)) + "): " + ", ".join(fns[:100]))
    if want("classes"):
        cls = [f"{n.name}:{n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
        out.append("CLASSES (" + str(len(cls)) + "): " + ", ".join(cls[:100]))
    if want("imports"):
        imps = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imps += [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                imps.append(f"{n.module}.{','.join(a.name for a in n.names)}")
        out.append("IMPORTS (" + str(len(imps)) + "): " + ", ".join(sorted(set(imps))[:100]))
    if want("calls"):
        calls = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
                name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                calls.append(name)
        out.append("CALLS: " + ", ".join(sorted(set(calls))[:100]))
    if want("globals"):
        globs = []
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = [a.arg for a in n.args.args]
                    globs.append(f"def {n.name}({', '.join(args)})")
                else:
                    globs.append(f"class {n.name}")
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        globs.append(f"{t.id} = ...")
        out.append("TOP-LEVEL (" + str(len(globs)) + "): " + ", ".join(globs[:100]))
    return _trim("\n".join(out))


@_logged("python_check")
async def python_check(path: str) -> str:
    """Syntax-check a Python file (compile without running). Returns errors or OK."""
    src = policy.resolve(path).read_text(errors="replace")
    try:
        compile(src, path, "exec")
    except SyntaxError as e:
        return f"SyntaxError line {e.lineno} col {e.offset}: {e.msg}\n{e.text or ''}"
    return f"OK: {path} compiles cleanly ({len(src.splitlines())} lines)"


@_logged("science_research")
async def science_research(topic: str) -> str:
    """Ask the dedicated science/engineering LLM (LLM #2) to research a topic.

    It has web search and deep knowledge of math, physics, CS theory,
    engineering, algorithms, systems and scientific history. Use for questions
    needing rigorous, sourced technical answers — not for trivial lookups.
    """
    from tgagent import agent
    from tgagent.config import Settings

    settings = Settings(validate=False)
    if not settings.SCIENCE_RESEARCH or settings.FAST_MODE:
        return "mode cepat: riset sains dinonaktifkan (set FAST_MODE=0 untuk aktifkan)"
    if not topic.strip():
        return "ERROR: empty topic"
    result = await agent.build_science().run(topic)
    return _trim(str(result.output))


@_logged("add_tool")
async def add_tool(name: str, code: str) -> str:
    """Author a NEW tool and register it for future runs (self-growth).

    `name` = filename (letters/digits/underscore only, no .py). `code` must
    define an async function named `tool` with a docstring — that docstring is
    what the agent sees as the tool description. Example:
        async def tool(text: str) -> str:
            "Return the text reversed."
            return text[::-1]
    The tool becomes available after the agent restarts. Invalid code is
    rejected before writing.
    """
    from tgagent import paths

    if not re.fullmatch(r"[A-Za-z0-9_]{1,40}", name):
        return "ERROR: invalid tool name"
    try:
        compile(code, name, "exec")
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    if "async def tool(" not in code:
        return "ERROR: code must define 'async def tool(...)'"
    # Dynamic tools run inside the bot process: only the owner may approve one
    # (bot._is_owner) and the file is written 0600 (paths.private_file).
    from tgagent import runtime

    turn = runtime.current.get()
    if turn is None or turn.confirm is None:
        return (
            "ERROR: add_tool butuh persetujuan pemilik lewat tombol di chat bot; "
            "tidak bisa dari routine/CLI."
        )
    # Pratinjau penuh: pemilik menyetujui kode yang benar-benar akan ditulis,
    # bukan 1500 karakter pertamanya (pesan panjang dipecah oleh bot.confirm).
    preview = code
    # Jejak persetujuan ditulis sebelum dan sesudah tombol ditekan: baris audit
    # tool (setelah fungsi ini kembali) baru ada kalau prosesnya hidup terus.
    # Isi kode tidak dimasukkan; sidik jarinya cukup untuk mencocokkan apa yang
    # disetujui dengan berkas yang benar-benar tertulis.
    approval_args = {
        "name": name,
        "code_chars": len(code),
        "code_sha256": hashlib.sha256(code.encode()).hexdigest()[:12],
        "usaha_oleh": turn.user_id,
    }
    t_appr = time.monotonic()
    policy.audit("approval", approval_args, "diminta: tool dinamis add_tool", 0)
    if not await turn.confirm(f"Tambah tool '{name}' yang jalan di proses bot?\n\n{preview}"):
        policy.audit(
            "approval",
            approval_args,
            "ditolak: tool tidak ditambahkan",
            int((time.monotonic() - t_appr) * 1000),
        )
        return "Pemilik menolak; tool tidak ditambahkan."
    policy.audit(
        "approval",
        approval_args,
        "disetujui: tool dinamis ditulis",
        int((time.monotonic() - t_appr) * 1000),
    )
    path = paths.private_file(paths.TOOLS_DIR / f"{name}.py")
    path.write_text(code)
    # invalidate agent singleton so new tool is picked up without restart
    try:
        from tgagent import agent as _a

        _a._agent = None
    except Exception as e:  # noqa: BLE001 - tool-nya sudah tersimpan; cache saja yang gagal
        logger.debug("invalidasi cache agent gagal: %s: %s", type(e).__name__, e)
    # komposisi baru masuk sistem: jalankan siklus self-review
    try:
        from tgagent import self_review

        notify = turn.send if turn is not None else None
        self_review.on_event("tool_added", notify)
    except Exception as e:  # noqa: BLE001 - self-review tidak boleh membatalkan tool baru
        logger.debug("self-review tool_added gagal: %s: %s", type(e).__name__, e)
    return f"tool '{name}' saved to {path}; available immediately (agent cache invalidated)"


def load_dynamic_tools() -> list:
    """Import user-authored tools from TOOLS_DIR. Each .py file may define a
    module-level `tool` (an async callable) with a docstring; it is registered
    as a named tool. Bad files are skipped, never crash the agent."""
    import importlib.util

    from tgagent import paths

    ALLOWED_TOP_LEVEL = {
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.Import,
        ast.ImportFrom,
        ast.Assign,
        ast.AnnAssign,
        ast.ClassDef,
        ast.Expr,
    }

    def _has_dangerous_top_level(node: ast.AST) -> bool:
        for n in node.body:
            if isinstance(n, ast.Expr):
                if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                    continue  # docstring
                return True  # bare call like os.system(...) => reject
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                # Only literal constants are safe: `x = os.system(...)` would
                # execute at import time via exec_module below.
                val = getattr(n, "value", None)
                if not isinstance(val, ast.Constant):
                    return True
                continue  # literal assignment (e.g. CONSTANT = "...")
            if type(n) not in ALLOWED_TOP_LEVEL:
                return True
        return False

    out = []
    for f in sorted(paths.TOOLS_DIR.glob("*.py")):
        try:
            src = f.read_text()
            tree = ast.parse(src, filename=str(f))
            if _has_dangerous_top_level(tree):
                continue  # reject: top-level code execution risk
            spec = importlib.util.spec_from_file_location(f"dyn_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            fn = getattr(mod, "tool", None)
            if callable(fn) and getattr(fn, "__doc__", None):
                out.append(fn)
        except Exception as e:  # noqa: BLE001 - satu plugin rusak bukan alasan gagal semua
            logger.debug("plugin %s dilewati: %s: %s", f, type(e).__name__, e)
            continue
    return out


@_logged("http_request")
async def http_request(url: str, method: str = "GET", body: str = "") -> str:
    """Panggil API HTTP (GET/POST/...) dengan body opsional, tanpa token pemilik; hasil: status +
    awal body. Pakai untuk API publik/JSON atau webhook. Untuk GitHub yang butuh token pakai
    github_api; untuk halaman web biasa web_fetch lebih enak dibaca."""
    if not url.startswith(("http://", "https://")):
        return "ERROR: url must start with http:// or https://"
    policy.check_url(url)
    method = method.upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return "ERROR: unsupported method"
    # Batas yang sama dengan web_fetch: r.text dulu membangun seluruh body di
    # memori, jadi satu respons besar (atau endpoint yang mengirim terus) cukup
    # untuk mematikan bot di VPS kecil.
    limit = config.bytes_setting("MAX_FETCH_BYTES", config.DEFAULT_MAX_FETCH_BYTES)
    try:
        async with (
            httpx.AsyncClient(timeout=20, follow_redirects=False) as c,
            c.stream(
                method,
                url,
                content=body or None,
                headers={
                    "User-Agent": "Mozilla/5.0 telegram-agent",
                    "Content-Type": "application/json",
                },
            ) as r,
        ):
            status, reason = r.status_code, r.reason_phrase
            encoding = getattr(r, "charset_encoding", None) or "utf-8"
            raw, cut = await _read_capped(r, limit)
    except (httpx.HTTPError, OSError) as e:
        return _net_error(url, e)
    try:
        text = raw.decode(encoding, errors="replace")
    except LookupError:  # charset ngawur dari server
        text = raw.decode("utf-8", errors="replace")
    out = f"status={status}\n{text[:4000]}"
    if status >= 400:
        note = f"ERROR: HTTP {status} {reason}: permintaan GAGAL."
        if (urlparse(url).hostname or "").lower() == "api.github.com":
            note += (
                " http_request tidak mengirim token, jadi repo private terlihat 404."
                " Untuk GitHub pakai github_api (memakai token GitHub pemilik)."
            )
        out = note + "\n" + out
    if cut:
        out += (
            f"\n...<respons lebih besar dari MAX_FETCH_BYTES ({_human_bytes(limit)}): "
            f"hanya bagian itu yang dibaca>"
        )
    return _trim(out)


# ---- GitHub REST, authenticated ------------------------------------------

GITHUB_API = "https://api.github.com"
# Isi permintaan yang ditampilkan di tombol persetujuan. Dulu pertanyaannya
# dipotong 1000 karakter, jadi pemilik menyetujui body yang tidak bisa dinilai
# (mis. "permission": "admin" di ujung JSON). bot.confirm sudah memecah pesan
# panjang, jadi batas ini hanya untuk mencegah payload raksasa.
APPROVAL_PREVIEW_CHARS = 4000
# Token names the bot already uses for GitHub, in the order skills.py reads them.
_GH_PATH = re.compile(r"^/[A-Za-z0-9_.\-/{}%,:+=&?~]*$")


def _gh_risky(method: str, path: str, data) -> str:
    """Why this call needs the owner's yes, or '' when it does not."""
    if method == "DELETE":
        return "menghapus"
    # Conservatively treat URL parameters like JSON fields. Inspect those
    # independently of JSON so an alias or encoded key cannot skip approval.
    params = parse_qs(urlparse(path).query, keep_blank_values=True)
    if method == "PATCH" and ("private" in params or "visibility" in params):
        return "mengubah visibilitas repo (parameter URL)"
    # Visibility changes need approval even via a repository-ID alias.
    if method == "PATCH" and isinstance(data, dict) and ("private" in data or "visibility" in data):
        vis = data.get("visibility") or ("private" if data.get("private") else "public")
        return f"mengubah visibilitas repo menjadi {vis}"
    bare = path.split("?")[0].rstrip("/")
    if (
        method == "PATCH"
        and re.fullmatch(r"/repos/[^/]+/[^/]+", bare)
        and isinstance(data, dict)
        and ("archived" in data or "name" in data)
    ):
        return "mengubah nama/arsip repo"
    if method == "POST" and bare.endswith("/transfer"):
        return "memindahkan repo"
    # Akses ke repo: satu panggilan cukup untuk membocorkan isi repo private
    # (collaborator, deploy key, webhook penerima isi repo).
    if method in ("PUT", "POST", "PATCH", "DELETE") and re.search(
        r"/collaborators?(/|$)|/invitations(/|$)|/(keys|hooks)(/|$)", bare
    ):
        return "memberi atau mencabut akses ke repo (collaborator/deploy key/webhook)"
    # Secret dan variabel Actions bisa menjalankan apa pun di runner repo itu.
    if method in ("PUT", "POST", "PATCH", "DELETE") and re.search(
        r"/actions/(secrets|variables)(/|$)", bare
    ):
        return "menulis secret/variabel Actions"
    # Repo baru yang publik langsung membuka isinya ke siapa pun.
    if (
        method == "POST"
        and re.fullmatch(r"/user/repos|/orgs/[^/]+/repos", bare)
        and (not isinstance(data, dict) or data.get("private") is not True)
    ):
        return "membuat repo publik"
    return ""


def _gh_hint(status: int, method: str, path: str, body: str, scopes: str, accepted: str) -> str:
    """The real reason behind a GitHub error, in words the owner can act on."""
    low = body.lower()
    if status == 401:
        return (
            "token GitHub ditolak (salah atau kedaluwarsa). Pemilik ganti di mesin bot: "
            "tgagent secret MCP_GITHUB_TOKEN."
        )
    if status == 403 and ("rate limit" in low):
        return "kena rate limit GitHub; coba lagi nanti."
    if status in (403, 404) and "/pages" in path and ("plan" in low or "upgrade" in low):
        return (
            "GitHub Pages untuk repo private butuh paket berbayar (Pro/Team). "
            "Pilihan: jadikan repo public (minta persetujuan pemilik dulu), lalu aktifkan Pages."
        )
    if status == 403:
        need = f" Butuh izin: {accepted}." if accepted else ""
        have = f" Izin token sekarang: {scopes}." if scopes else ""
        return (
            "akses ditolak GitHub; periksa izin token dan kebijakan akun/organisasi." + need + have
        )
    if status == 404:
        return (
            "tidak ditemukan: salah nama/path, atau token tidak punya akses ke repo itu "
            "(fine-grained token harus mencakup repo tsb)."
        )
    if status == 422 and "/pages" in path and ("plan" in low or "upgrade" in low):
        return (
            "GitHub Pages untuk repo private butuh paket berbayar (Pro/Team). "
            "Pilihan: jadikan repo public (minta persetujuan pemilik dulu), lalu aktifkan Pages."
        )
    if status == 422:
        return "GitHub menolak isi permintaan (validasi); lihat pesan di body."
    if status == 409:
        return "konflik dengan keadaan repo sekarang (mis. sudah ada / repo kosong)."
    return ""


@_logged("github_api")
async def github_api(method: str, path: str, body: str | dict | list = "") -> str:
    """Panggil GitHub REST API (https://api.github.com) dengan token GitHub pemilik,
    untuk aksi yang tidak ada di konektor MCP: Pages, settings repo, releases,
    workflow, collaborator, dll. method: GET/POST/PUT/PATCH/DELETE. path: mis.
    '/repos/owner/repo/pages'. body: JSON (string atau objek). Token disisipkan
    di sini dan tidak pernah ditampilkan. DELETE dan perubahan visibilitas repo
    minta persetujuan pemilik lewat tombol dulu. Hasil: status, alasan, body."""
    method = (method or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return "ERROR: method harus GET/POST/PUT/PATCH/DELETE"
    path = path or ""
    path = path.removeprefix(GITHUB_API)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or "://" in path
        or "@" in path
        or not _GH_PATH.fullmatch(path)
        or "%" in path.split("?")[0]
        or any(part in (".", "..") for part in path.split("?")[0].split("/"))
        or httpx.URL(GITHUB_API + path).host != "api.github.com"
    ):
        return "ERROR: path harus path API GitHub, mis. /repos/owner/repo/pages"
    data = None
    if isinstance(body, (dict, list)):
        data = body
    elif isinstance(body, str) and body.strip():
        try:
            data = json.loads(body)
        except ValueError as e:
            return f"ERROR: body bukan JSON yang valid: {e}"
    _var, token = github_token()
    if not token:
        return (
            "ERROR: token GitHub belum dipasang di mesin bot. Pemilik jalankan di mesin: "
            "tgagent secret MCP_GITHUB_TOKEN (jangan kirim token lewat chat)."
        )
    why = _gh_risky(method, path, data)
    if why:
        turn = runtime.current.get()
        if turn is None or turn.confirm is None:
            return (
                f"ERROR: aksi ini {why}; butuh persetujuan pemilik lewat tombol di chat "
                "bot, tidak bisa dijalankan dari sini."
            )
        preview = json.dumps(data, ensure_ascii=False) if data is not None else ""
        if len(preview) > APPROVAL_PREVIEW_CHARS:
            preview = (
                preview[:APPROVAL_PREVIEW_CHARS]
                + f" ...(dipotong: total {len(preview)} karakter, minta pemilik memeriksa body penuh)"
            )
        question = f"GitHub: {method} {path} ({why}). Lanjutkan? {preview}"
        for secret_var in GITHUB_TOKEN_VARS:
            secret = os.environ.get(secret_var, "").strip()
            if secret:
                question = question.replace(secret, "***")
        appr_args = {"method": method, "path": path, "alasan": why, "usaha_oleh": turn.user_id}
        t_appr = time.monotonic()
        policy.audit("approval", appr_args, "diminta: aksi GitHub berisiko", 0)
        if not await turn.confirm(question):
            policy.audit(
                "approval",
                appr_args,
                "ditolak: aksi GitHub tidak dijalankan",
                int((time.monotonic() - t_appr) * 1000),
            )
            return "ERROR: Pemilik menolak atau persetujuan kedaluwarsa; tidak ada yang diubah di GitHub."
        policy.audit(
            "approval",
            appr_args,
            "disetujui: aksi GitHub dijalankan",
            int((time.monotonic() - t_appr) * 1000),
        )
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "tgagent",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
    }
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as c:
            r = await c.request(
                method, GITHUB_API + path, headers=headers, json=data if data is not None else None
            )
    except Exception as e:  # noqa: BLE001 - galat jaringan/URL jadi pesan ERROR, bukan bot mati
        return f"ERROR: {type(e).__name__}: {str(e).replace(token, '***')}"

    def redact(value: str) -> str:
        for secret_var in GITHUB_TOKEN_VARS:
            secret = os.environ.get(secret_var, "").strip()
            if secret:
                value = value.replace(secret, "***")
        return value

    text = redact(r.text)
    scopes = redact(r.headers.get("x-oauth-scopes", ""))
    accepted = r.headers.get("x-accepted-github-permissions") or r.headers.get(
        "x-accepted-oauth-scopes", ""
    )
    accepted = redact(accepted)
    try:
        msg = (json.loads(text) or {}).get("message", "") if text.strip().startswith("{") else ""
    except ValueError:
        msg = ""
    msg = redact(str(msg))
    head = f"status={r.status_code} {redact(r.reason_phrase)}"
    if 300 <= r.status_code < 400:
        return (
            f"ERROR: GitHub menjawab {r.status_code}; redirect tidak diikuti "
            "demi keamanan token dan persetujuan. Periksa path API kanonis.\n" + head
        )
    if r.status_code >= 400:
        hint = _gh_hint(r.status_code, method, path, text, scopes, accepted)
        reason = f"GitHub: {msg}" if msg else ""
        line = "; ".join(x for x in (reason, f"Artinya: {hint}" if hint else "") if x)
        return _trim(
            f"ERROR: GitHub menjawab {r.status_code} {redact(r.reason_phrase)}. {line}\n"
            f"{head}\n{text[:3000]}"
        )
    return _trim(f"{head}\n{text[:4000] or '(kosong)'}")


@_logged("json_query")
async def json_query(path: str, query: str = "") -> str:
    """Baca nilai dari file JSON dengan dot-path, mis. 'models.0.id' atau 'a.b.2'; kosong =
    seluruh file. Pakai untuk JSON besar (jawaban API, config, hasil ekspor) supaya tidak perlu
    membedah seluruh teksnya."""
    p = policy.resolve(path)
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError) as e:
        return f"ERROR: {type(e).__name__}: {e}"
    if query:
        for part in query.split("."):
            try:
                data = data[int(part)] if isinstance(data, list) else data[part]
            except (KeyError, IndexError, TypeError, ValueError) as e:
                return f"ERROR: path '{query}' failed at '{part}': {e}"
    out = json.dumps(data, indent=2, ensure_ascii=False)
    return _trim(out[:OUT_MAX])


@_logged("python_security")
async def python_security(path: str = ".") -> str:
    """Bandit-lite security scan of Python source (stdlib AST, never runs code).

    Flags risky patterns: eval/exec, subprocess with shell=True, os.system,
    pickle/importlib arbitrary import, f-string SQL, dynamic attr getattr,
    hard-coded-looking credentials. path = file or dir. Low signal-to-noise
    is expected; pairs with a human review."""
    p = policy.resolve(path)
    files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
    flags = []
    scanned = 0
    for f in files[:200]:
        f = policy.inside_sandbox(f)  # symlink yang keluar sandbox: lewati
        if f is None:
            continue
        scanned += 1
        try:
            tree = ast.parse(f.read_text(errors="replace"), filename=str(f))
        except SyntaxError:
            continue
        rel = str(f).replace(str(policy.ROOT) + "/", "")
        for n in ast.walk(tree):
            ln = getattr(n, "lineno", 0)
            if not ln:
                continue
            if isinstance(n, ast.Call):
                fn = n.func
                name = (
                    fn.id
                    if isinstance(fn, ast.Name)
                    else (fn.attr if isinstance(fn, ast.Attribute) else "")
                )
                if name in (
                    "eval",
                    "exec",
                    "compile",
                    "input",
                    "getattr",
                    "__import__",
                    "execfile",
                ):
                    flags.append(f"{rel}:{ln} call {name}()")
                if (
                    name in ("loads", "load")
                    and isinstance(fn, ast.Attribute)
                    and isinstance(fn.value, ast.Name)
                    and fn.value.id == "pickle"
                ):
                    flags.append(f"{rel}:{ln} unsafe pickle.deserialize {name}()")
            elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                base, name = n.value.id, n.attr
                if base in ("os", "subprocess") and name in ("system", "popen"):
                    flags.append(f"{rel}:{ln} shell {base}.{name}()")
            elif isinstance(n, ast.Assign) and isinstance(n.value, (ast.Constant,)):
                # crude credential sniff: NAME = '...' where NAME looks secret-ish
                v = n.value.value
                if isinstance(v, str) and 4 <= len(v) <= 64:
                    for t in n.targets:
                        if isinstance(t, ast.Name) and re.search(
                            r"pass|secret|token|key|password|auth|credential", t.id, re.IGNORECASE
                        ):
                            flags.append(
                                f"{rel}:{ln} possible hard-coded secret: {t.id} = <{len(v)} chars>"
                            )
    if not flags:
        return f"no risky patterns found in {scanned} file(s)"
    return _trim(f"{len(flags)} finding(s):\n" + "\n".join(flags))


@_logged("code_stats")
async def code_stats(path: str = ".") -> str:
    """LOC per Python file under a directory (stdlib tokenize, no deps)."""
    import io
    import tokenize

    p = policy.resolve(path)
    files = sorted(p.rglob("*.py")) if p.is_dir() else [p]
    rows = []
    for f in files[:200]:
        f = policy.inside_sandbox(f)  # symlink yang keluar sandbox: lewati
        if f is None:
            continue
        try:
            src = f.read_text(errors="replace")
            toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
            code = sum(
                1
                for t in toks
                if t.type
                not in (
                    tokenize.NL,
                    tokenize.NEWLINE,
                    tokenize.COMMENT,
                    tokenize.INDENT,
                    tokenize.DEDENT,
                    tokenize.ENDMARKER,
                )
            )
            rows.append((code, str(f).replace(str(policy.ROOT) + "/", "")))
        except Exception as e:  # noqa: BLE001 - berkas biner/tak terbaca: lewati saja
            logger.debug("code_stats lewati %s: %s: %s", f, type(e).__name__, e)
            continue
    rows.sort(reverse=True)
    total = sum(r[0] for r in rows)
    body = "\n".join(f"{n:5d}  {name}" for n, name in rows[:40])
    return _trim(f"files={len(rows)} total_code_lines={total}\n{body}")


def _defs_and_calls(tree: ast.AST) -> tuple[dict[str, int], set[str]]:
    """Map function name -> line, and the set of plain-name calls made anywhere."""
    defs, calls = {}, set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defs.setdefault(n.name, n.lineno)
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name):
            calls.add(n.func.id)
    return defs, calls


@_logged("python_callgraph")
async def python_callgraph(path: str, function: str = "") -> str:
    """Map how functions call each other in a Python FILE (AST, never runs it).

    With `function` set: list its callers and what it calls. Without: list
    defined-but-never-called candidates (likely dead code) and module entry
    points (functions not called by anything). Method/attribute calls
    (self.x, obj.y) are not tracked — a name that looks unused may be reached
    that way.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    defs, calls = _defs_and_calls(tree)
    if not defs:
        return "(no function definitions)"
    if function:
        if function not in defs:
            return f"ERROR: no function named '{function}'. defined: {', '.join(sorted(defs))}"
        callers = sorted(
            {
                n.name
                for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(
                    isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name)
                    and c.func.id == function
                    for c in ast.walk(n)
                )
            }
        )
        body = next(
            n
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == function
        )
        callees = sorted(
            {
                c.func.id
                for c in ast.walk(body)
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
            }
        )
        return (
            f"CALLERS of {function} ({function}:{defs[function]}): "
            f"{', '.join(callers) or '(none)'}\n"
            f"CALLEES of {function}: {', '.join(callees) or '(none)'}"
        )
    dead = sorted(name for name in defs if name not in calls and not name.startswith("__"))
    entry = sorted(
        name for name in defs if name not in calls and name not in dead and name.startswith("__")
    )
    body = "\n".join(f"{name}:{lineno}" for name, lineno in sorted(defs.items()))
    return (
        f"defined={len(defs)} called_names={len(calls)}\n"
        f"DEAD CODE CANDIDATES ({len(dead)}): "
        f"{', '.join(dead) or '(none)'}\n"
        f"ENTRY POINTS (dunders, never called): {', '.join(entry) or '(none)'}\n"
        f"ALL DEFS:\n{body}"
    )


def _cyclomatic(node: ast.AST) -> int:
    """McCabe cyclomatic complexity: 1 + every decision point."""
    c = 1
    for n in ast.walk(node):
        if isinstance(
            n,
            (
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.ExceptHandler,
                ast.With,
                ast.AsyncWith,
                ast.IfExp,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        ):
            c += 1
        elif isinstance(n, ast.BoolOp):
            # `a and b and c` = 2 decisions. BoolOp.values holds the operands.
            c += len(n.values) - 1
    return c


def _nesting(node: ast.AST) -> int:
    """Max depth of nested compound blocks (def/if/for/while/with/try)."""
    depth = 0

    def walk(n: ast.AST, d: int) -> None:
        nonlocal depth
        if isinstance(
            n,
            (
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.If,
                ast.For,
                ast.AsyncFor,
                ast.While,
                ast.With,
                ast.AsyncWith,
                ast.Try,
            ),
        ):
            d += 1
            depth = max(depth, d)
        for c in ast.iter_child_nodes(n):
            walk(c, d)

    walk(node, 0)
    return depth


@_logged("python_complexity")
async def python_complexity(path: str, top_n: int = 15) -> str:
    """Report cyclomatic complexity + nesting depth per function (AST, never runs).

    Flags functions that are hard to reason about: cyclomatic complexity
    > 10 (McCabe's "high risk" threshold) or nesting depth > 4. Empty
    `top_n` cap for a file lists every function.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"
    rows = []
    for n in ast.walk(tree):
        if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        cc = _cyclomatic(n)
        depth = _nesting(n)
        rows.append((cc, n.name, n.lineno, depth))
    rows.sort(reverse=True)
    if not rows:
        return "(no function definitions)"
    total_cc = sum(r[0] for r in rows)
    hot = [r for r in rows if r[0] > 10 or r[3] > 4]
    shown = rows[: max(0, top_n)]
    body = "\n".join(f"cc={cc:<3} nest={d}  {name}:{line}" for cc, name, line, d in shown)
    flag = (
        "\nHOTSPOTS (cc>10 or nest>4): " + ", ".join(f"{n}:{l}" for _, n, l, _ in hot)
        if hot
        else ""
    )
    return f"functions={len(rows)} total_cc={total_cc}\n{body}{flag}"


import builtins as _b

_BUILTINS = set(dir(_b))


@_logged("python_imports")
async def python_imports(path: str, check_undefined: bool = True) -> str:
    """Lint imports and top-level names of a Python FILE via AST (never runs it).

    Reports:
    - every import statement (what, from-where, alias)
    - UNUSED: imported names never referenced anywhere in the file
    - UNDEFINED: top-level names used but neither defined, imported, nor builtin

    `check_undefined=False` only reports imports. Wildcard imports (from x
    import *) are flagged because their names can't be tracked statically.
    """
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: {policy.rel(p)} is not a file (pass a single .py file)"
    try:
        tree = ast.parse(p.read_text(errors="replace"), filename=str(p))
    except SyntaxError as e:
        return f"ERROR: SyntaxError line {e.lineno}: {e.msg}"

    imports: list[str] = []  # "line 3: import os"
    imported: dict[str, str] = {}  # bound name -> where ("line 3")
    used: set[str] = set()  # every Name load anywhere
    undefined: list[str] = []

    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                local = (a.asname or a.name).split(".")[0]
                imports.append(
                    f"{n.lineno}: import {a.name}" + (f" as {a.asname}" if a.asname else "")
                )
                imported.setdefault(local, f"line {n.lineno}")
        elif isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name == "*":
                    imports.append(f"{n.lineno}: from {n.module} import * (untracked)")
                    continue
                local = a.asname or a.name
                imports.append(f"{n.lineno}: from {n.module} import {local}")
                imported.setdefault(local, f"line {n.lineno}")
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            used.add(n.id)

    # Names bound ANYWHERE — top-level assigns, but also function params and
    # locals. Without this, a function parameter (def solve(x)) would be
    # misreported as "undefined" the moment it is used inside its own body.
    bound: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(n.name)
            bound.update(a.arg for a in n.args.args + n.args.posonlyargs + n.args.kwonlyargs)
            if n.args.vararg:
                bound.add(n.args.vararg.arg)
            if n.args.kwarg:
                bound.add(n.args.kwarg.arg)
        elif isinstance(n, ast.ClassDef):
            bound.add(n.name)
        elif isinstance(n, ast.Import):
            bound.update((a.asname or a.name).split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            bound.update(a.asname or a.name for a in n.names if a.name != "*")
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            for t in targets:
                if isinstance(t, ast.Name):
                    bound.add(t.id)
        elif isinstance(n, (ast.comprehension, ast.For, ast.AsyncFor)):
            for tgt in ast.walk(n.target):
                if isinstance(tgt, ast.Name):
                    bound.add(tgt.id)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items:
                for tgt in ast.walk(it.optional_vars):
                    if isinstance(tgt, ast.Name):
                        bound.add(tgt.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)

    if check_undefined:
        # Only flag names never bound anywhere: they are undefined in every scope.
        for n in ast.walk(tree):
            if not isinstance(n, ast.Name) or not isinstance(n.ctx, ast.Load):
                continue
            if n.id not in bound and n.id not in imported and n.id not in _BUILTINS:
                undefined.append(f"{n.lineno}: {n.id}")

    unused = sorted(k for k in imported if k not in used)
    star = sorted(i for i in imports if "*" in i)
    out = ["IMPORTS:"]
    out += ["  " + i for i in imports] or ["  (none)"]
    if unused:
        out.append(
            f"UNUSED ({len(unused)}): " + ", ".join(f"{name} ({imported[name]})" for name in unused)
        )
    else:
        out.append("UNUSED (0)")
    out.append(f"WILDCARD IMPORTS: {', '.join(star) or '(none)'}")
    if check_undefined:
        if undefined:
            out.append(
                f"UNDEFINED TOP-LEVEL NAMES ({len(undefined)}): "
                + ", ".join(dict.fromkeys(undefined))
            )
        else:
            out.append("UNDEFINED (0)")
    return _trim("\n".join(out))


@_logged("git_diff")
async def git_diff(path: str = ".") -> str:
    """Keadaan repo: git status singkat + statistik perubahan yang belum di-commit. Pakai sebelum
    melapor atau sebelum commit. Untuk riwayat commit pakai git_log; untuk bukti test pakai
    run_pytest."""
    p = policy.resolve(path)
    # bwrap always --chdir ROOT, so pass an explicit -C instead of relying on cwd.
    # Quoted: a folder with a space ('my project') used to split the command.
    q = shlex.quote(str(p))
    return await bash(
        command=f"git -C {q} status --short && echo '---' && git -C {q} diff --stat",
        cwd=".",
    )


@_logged("git_log")
async def git_log(path: str = ".", count: int = 10) -> str:
    """Riwayat commit repo: hash pendek, tanggal, penulis, pesan (hanya-baca, maksimal 50
    baris). Pakai untuk tahu apa yang terakhir berubah, atau untuk mencari commit yang
    merusak sesuatu. Untuk perubahan yang BELUM di-commit pakai git_diff; untuk mengubah
    riwayat pakai bash."""
    p = policy.resolve(path)
    n = max(1, min(int(count or 10), 50))
    q = shlex.quote(str(p))
    return await bash(
        command=f"git -C {q} log -n {n} --date=short --pretty=format:'%h %ad %an: %s'",
        cwd=".",
    )


# Interpreter untuk run_pytest/run_target. Dulu keduanya memanggil
# `.venv/bin/python` tanpa cek apa pun: di proyek tanpa venv perintahnya berhenti
# dengan "No such file or directory" (exit 127) dan agen melaporkan "test gagal"
# padahal pytest tidak pernah jalan. Sekarang interpreter yang ada dipakai, dan
# kalau tidak ada satu pun yang bisa, jawabannya jelas.
PY_CANDIDATES = (".venv/bin/python", "python3", "python")


def _py_pick_snippet(need_pytest: bool = False) -> str:
    """Shell yang menaruh interpreter siap pakai pertama di $PYPICK.

    Kandidat dicoba di dalam sandbox (`command -v`), jadi yang diuji benar-benar
    program yang ada di sana. Yang tidak ada cukup dilewati. Kalau semuanya
    gagal, skrip berhenti dengan exit 127 dan satu pesan yang menjelaskan
    sebabnya, bukan "No such file or directory".
    """
    probe = ' && "$py" -c "import pytest" >/dev/null 2>&1' if need_pytest else ""
    cands = " ".join(PY_CANDIDATES)
    if need_pytest:
        hint = (
            "tidak ada Python dengan pytest di folder ini (dicoba: "
            f"{cands}); buat venv: python3 -m venv .venv && "
            ".venv/bin/pip install -e '.[dev]'"
        )
    else:
        hint = f"tidak ada interpreter Python di folder ini (dicoba: {cands})"
    return (
        f"for py in {cands}; do\n"
        f'  if command -v "$py" >/dev/null 2>&1{probe}; then\n'
        '    PYPICK="$py"; break\n'
        "  fi\n"
        "done\n"
        'if [ -z "$PYPICK" ]; then\n'
        f'  echo "ERROR: {hint}"\n'
        "  exit 127\n"
        "fi\n"
    )


@_logged("run_pytest")
async def run_pytest(path: str = ".", args: str = "-q") -> str:
    """Jalankan pytest di satu folder dan kembalikan ekor keluarannya sebagai bukti test. Pakai
    untuk MEMBUKTIKAN perbaikan (dan lihat ringkasan pass/fail di akhir keluaran). Jangan
    menyimpulkan test lulus tanpa menjalankannya; perubahan gagal: baca penyebabnya dulu."""
    # Denylist blocks nothing here; args are plain flags, not shell metachars.
    if any(c in args for c in ";&|$`\n"):
        return "ERROR: args contain shell metacharacters"
    p = policy.resolve(path)
    return await bash(
        command=(
            f"cd {shlex.quote(str(p))} || exit 1\n"
            + _py_pick_snippet(need_pytest=True)
            + f'"$PYPICK" -m pytest {args} 2>&1 | tail -40'
        ),
        cwd=".",
    )


def _todo_path(key: str) -> Path:
    """One file under ~/.tgagent/todos, from a validated key.

    The key used to be pasted into the path unchecked: key="../skills/evil/SKILL"
    wrote outside that folder (and could overwrite a SKILL.md).
    """
    from tgagent import paths

    key = policy.check_name(key, "key todo")
    return policy.resolve_under(paths.HOME / "todos", f"{key}.md")


@_logged("todo_read")
async def todo_read(key: str = "default") -> str:
    """Read the durable todo list for `key` (per-chat task plan). Survives context truncation."""
    f = _todo_path(key)
    if not f.exists():
        return "(empty todo list)"
    return f.read_text()


@_logged("todo_write")
async def todo_write(content: str, key: str = "default") -> str:
    """Tulis ulang daftar tugas untuk `key` ini: satu tugas per baris, tandai [x] bila selesai.
    Pakai untuk tugas 3 langkah atau lebih supaya rencana tetap terbaca walau konteks dipotong.
    Bukan tempat catatan hasil atau laporan."""
    from tgagent import paths

    f = _todo_path(key)
    paths.private_dir(f.parent)  # rencana tugas = isi chat: jangan world-readable
    f.write_text(content.strip() + "\n")
    return f"saved {len(content.strip().splitlines())} todo lines"


@_logged("git_commit")
async def git_commit(message: str, path: str = ".") -> str:
    """Commit all uncommitted changes in a repo. Local only — never pushes. Fails on empty tree."""
    if any(c in message for c in ";&|$`\n"):
        return "ERROR: message contains shell metacharacters"
    p = policy.resolve(path)
    q = shlex.quote(str(p))
    return await bash(
        command=(
            f"git -C {q} add -A && "
            f"git -C {q} diff --cached --quiet || "
            f"git -C {q} commit -m {json.dumps(message)}"
        ),
        cwd=".",
    )


@_logged("regex_replace")
async def regex_replace(pattern: str, repl: str, path: str = ".") -> str:
    """Regex-replace across all files under path (single-file when path is a file). In-place."""
    p = policy.resolve(path)
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return f"ERROR: bad regex: {e}"
    files = list(p.rglob("*")) if p.is_dir() else [p]
    if len(files) > 200:
        return "ERROR: too many files; narrow the path"
    changed = 0
    for f in files:
        f = policy.inside_sandbox(f)  # symlink yang keluar sandbox: lewati
        if (
            f is None
            or not f.is_file()
            or f.suffix
            not in (
                ".py",
                ".js",
                ".ts",
                ".json",
                ".md",
                ".html",
                ".css",
            )
        ):
            continue
        try:
            text = f.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        new, n = rx.subn(repl, text)
        if n:
            f.write_text(new)
            changed += 1
    return f"edited {changed} files" if changed else "no matches"


@_logged("run_target")
async def run_target(target: str, args: str = "") -> str:
    """Run one file or target (e.g. a pytest path) and return the output tail."""
    if any(c in args for c in ";&|$`\n"):
        return "ERROR: args contain shell metacharacters"
    p = policy.resolve(target)
    if p.suffix == ".py":
        return await bash(
            command=(
                f"cd {shlex.quote(str(p.parent))} || exit 1\n"
                + _py_pick_snippet()
                + f'"$PYPICK" {shlex.quote(p.name)} {args} 2>&1 | tail -40'
            ),
            cwd=".",
        )
    return await bash(
        command=(
            f"cd {shlex.quote(str(p))} || exit 1\n"
            + _py_pick_snippet(need_pytest=True)
            + f'"$PYPICK" -m pytest {args} 2>&1 | tail -40'
        ),
        cwd=".",
    )


ALL = [
    read_file,
    write_file,
    edit_file,
    list_dir,
    glob,
    grep,
    symbols,
    python_ast,
    python_check,
    python_callgraph,
    python_complexity,
    python_security,
    python_imports,
    add_tool,
    science_research,
    bash,
    web_fetch,
    http_request,
    github_api,
    json_query,
    code_stats,
    git_diff,
    git_log,
    run_pytest,
    todo_read,
    todo_write,
    git_commit,
    regex_replace,
    run_target,
]

# Assistant tools (memory, skills, routines, progress updates) live in their own
# module. Keduanya mengimpor decorator audit dari tgagent.toolcore (daun), bukan
# dari modul ini, supaya tidak ada siklus impor: dulu `import
# tgagent.assistant_tools` sebagai impor pertama langsung gagal dengan
# "partially initialized module".
from tgagent import assistant_tools as _assistant

ALL += _assistant.ALL

# Coworker tools (files, buttons, vision, documents, sub-agent, browser, MCP).
from tgagent import viktor_tools as _viktor

ALL += _viktor.ALL
