"""Tools that give the bot the reach of a full AI coworker: send files and
buttons back to the chat, see images, read documents, hand work to a
sub-agent, look at a web page in a real browser, and manage MCP connectors.

Like assistant_tools, each acts for the chat in runtime.current.
"""

from __future__ import annotations

import logging
import mimetypes
import re
import zipfile
from pathlib import Path

from tgagent import mcp, policy, routines, runtime
from tgagent.toolcore import _logged, _trim

MAX_FILES_PER_TURN = 10
MAX_CHOICES = 8
MAX_FILE_BYTES = 49 * 1024 * 1024  # Telegram bot upload limit is 50 MB
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024
DOC_CHARS = 30000

logger = logging.getLogger("tgagent.tools")


@_logged("send_file")
async def send_file(path: str, caption: str = "") -> str:
    """Kirim file dari sandbox ke chat (laporan, CSV, gambar, PDF, zip).
    Gambar dikirim sebagai foto, lainnya sebagai dokumen. caption opsional."""
    t = runtime.get()
    if t.send_file is None:
        return "ERROR: no chat to send to"
    if t.files_sent >= MAX_FILES_PER_TURN:
        return "ERROR: file limit reached for this task"
    p = policy.resolve(path)
    if not p.is_file():
        return f"ERROR: not a file: {path}"
    if p.stat().st_size > MAX_FILE_BYTES:
        return "ERROR: file lebih dari 49 MB (batas Telegram bot); kompres atau pecah dulu"
    await t.send_file(str(p), caption[:1000])
    t.files_sent += 1
    return f"sent {p.name}"


@_logged("ask_choice")
async def ask_choice(question: str, options: list[str]) -> str:
    """Kirim pertanyaan dengan tombol pilihan (2-8 opsi pendek). Pakai untuk keputusan
    yang hanya user bisa ambil. Setelah memanggil ini, AKHIRI jawabanmu singkat:
    pilihan user datang sebagai pesan berikutnya."""
    t = runtime.get()
    if t.send_choices is None:
        return "ERROR: no chat to send to"
    opts = [o.strip()[:60] for o in options if o and o.strip()]
    if not 2 <= len(opts) <= MAX_CHOICES:
        return f"ERROR: need 2-{MAX_CHOICES} options"
    await t.send_choices(question.strip()[:1000], opts)
    return "buttons sent; wait for the user's choice in their next message"


@_logged("view_image")
async def view_image(path: str):
    """Lihat isi gambar (png/jpg/webp/gif) di sandbox: screenshot, foto, chart, struk.
    Foto yang dikirim user ada di folder uploads/."""
    from pydantic_ai import BinaryContent

    p = policy.resolve(path)
    if p.suffix.lower() not in IMAGE_EXT:
        return "ERROR: bukan gambar (png/jpg/webp/gif)"
    if p.stat().st_size > MAX_IMAGE_BYTES:
        return "ERROR: gambar lebih dari 10 MB"
    media = mimetypes.guess_type(p.name)[0] or "image/png"
    return BinaryContent(data=p.read_bytes(), media_type=media)


def _docx_text(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        xml = z.read("word/document.xml").decode("utf8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    return re.sub(r"<[^>]+>", "", xml)


def _xlsx_text(p: Path) -> str:
    with zipfile.ZipFile(p) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            s = z.read("xl/sharedStrings.xml").decode("utf8", "replace")
            shared = [
                re.sub(r"<[^>]+>", "", x) for x in re.findall(r"<si>(.*?)</si>", s, re.DOTALL)
            ]
        out = []
        for name in sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet")):
            out.append(f"# {Path(name).stem}")
            xml = z.read(name).decode("utf8", "replace")
            for row in re.findall(r"<row[^>]*>(.*?)</row>", xml, re.DOTALL):
                cells = []
                for attrs, val in re.findall(
                    r"<c([^>]*)>(?:.*?<v>(.*?)</v>)?.*?</c>", row, re.DOTALL
                ):
                    if 't="s"' in attrs and val.isdigit() and int(val) < len(shared):
                        val = shared[int(val)]
                    cells.append(val or "")
                out.append("\t".join(cells))
    return "\n".join(out)


@_logged("read_document")
async def read_document(path: str, max_chars: int = DOC_CHARS) -> str:
    """Ambil teks dari PDF, DOCX, XLSX, CSV, TXT/MD/JSON di sandbox (mis. dokumen yang
    dikirim user ke uploads/). Untuk PDF hasil scan (tanpa teks), pakai view_image."""
    p = policy.resolve(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(p))
        parts = [
            f"[halaman {i + 1}]\n{pg.extract_text() or ''}" for i, pg in enumerate(reader.pages)
        ]
        text = "\n".join(parts)
        if not re.sub(r"\[halaman \d+\]|\s", "", text):
            return f"PDF {len(reader.pages)} halaman tanpa teks (kemungkinan scan)."
    elif ext == ".docx":
        text = _docx_text(p)
    elif ext == ".xlsx":
        text = _xlsx_text(p)
    else:
        text = p.read_text(errors="replace")
    return _trim(text.strip(), max(1000, min(int(max_chars), 100000))) or "(dokumen kosong)"


DELEGATE_SYSTEM = """Kamu sub-agent. Kerjakan SATU tugas yang diberikan sampai selesai
memakai tools, lalu laporkan hasilnya ringkas dengan bukti (output, angka, path file).
Jangan tanya balik; kalau ada yang tidak bisa, sebut apa dan kenapa."""


@_logged("delegate")
async def delegate(task: str) -> str:
    """Serahkan satu sub-tugas mandiri ke sub-agent dengan tools yang sama dan konteks
    bersih (riset panjang, cek banyak file). Tulis tugasnya lengkap: tujuan, path,
    hasil yang diharapkan. Kembali dengan laporannya."""
    from pydantic_ai import Agent

    from tgagent import agent as agent_mod
    from tgagent import tools
    from tgagent.config import Settings

    t = runtime.get()
    if t.depth >= 1:
        return "ERROR: sub-agent cannot delegate further; do it yourself"
    child = runtime.Turn(
        t.chat_id,
        t.user_id,
        t.send,
        t.updates_sent,
        t.send_file,
        t.send_choices,
        t.files_sent,
        depth=t.depth + 1,
    )
    token = runtime.current.set(child)
    try:
        sub_tools = [
            f for f in tools.ALL if f.__name__ not in ("delegate", "ask_choice", "add_tool")
        ]
        sub = Agent(
            agent_mod._model(Settings(validate=False)),
            system_prompt=DELEGATE_SYSTEM,
            tools=sub_tools,
        )
        result = await sub.run(task, toolsets=mcp.load_toolsets() or None)
    finally:
        runtime.current.reset(token)
    return _trim(str(result.output))


async def _guard_request(route) -> None:
    """Playwright route guard: check every request the page makes, not just the
    URL the model gave us.

    check_url() only saw the first URL, so a public link that answered with a
    redirect (or an <img src>) pointed at http://127.0.0.1:9222/ or
    http://169.254.169.254/ reached the host anyway: classic SSRF by redirect.
    Aborting the request stops it before it is sent.
    """
    url = route.request.url
    if not url.startswith(("http://", "https://")):
        await route.continue_()  # data:, blob:, about: — nothing to reach
        return
    try:
        policy.check_url(url)
    except policy.PolicyError as exc:
        logger.warning("browser: request blocked (%s): %s", exc, url[:200])
        await route.abort("blockedbyclient")
    else:
        await route.continue_()


@_logged("browser_screenshot")
async def browser_screenshot(url: str, full_page: bool = False) -> str:
    """Buka halaman web di Chromium sungguhan (JS jalan), simpan screenshot ke
    sandbox/screenshots/ dan kembalikan teks halaman. Lalu view_image untuk melihatnya
    atau send_file untuk mengirim ke user. Butuh: pip install playwright &&
    playwright install chromium."""
    if not url.startswith(("http://", "https://")):
        return "ERROR: url must start with http:// or https://"
    policy.check_url(url)
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        return (
            "ERROR: browser belum terpasang. Jalankan: "
            "pip install 'telegram-agent-box[browser]' && playwright install --with-deps chromium"
        )
    import time

    out_dir = policy.resolve("screenshots")
    out_dir.mkdir(parents=True, exist_ok=True)
    shot = out_dir / f"shot-{int(time.time())}.png"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            page = await browser.new_page(viewport={"width": 1280, "height": 900})
            # Setiap request (termasuk setiap hop redirect dan subresource)
            # dicek ulang: URL publik yang me-redirect ke host privat diblokir.
            await page.route("**/*", _guard_request)
            try:
                await page.goto(url, wait_until="networkidle", timeout=30000)
            except Exception as exc:  # noqa: BLE001 - dilaporkan sebagai teks
                return (
                    "ERROR: halaman gagal dibuka: ada permintaan/hop yang diblokir "
                    "(host privat/loopback/metadata atau redirect ke sana) atau "
                    f"halamannya memang tidak bisa dimuat ({type(exc).__name__}: "
                    f"{str(exc)[:200]})"
                )
            policy.check_url(page.url)  # alamat akhir setelah redirect
            await page.screenshot(path=str(shot), full_page=bool(full_page))
            title = await page.title()
            text = await page.inner_text("body")
        finally:
            await browser.close()
    rel = shot.relative_to(policy.ROOT) if shot.is_relative_to(policy.ROOT) else shot
    return _trim(f"screenshot: {rel}\ntitle: {title}\n{text.strip()}")


@_logged("mcp_list")
async def mcp_list() -> str:
    """Daftar konektor MCP yang terpasang (nama, URL, pakai token atau tidak). Hanya-baca;
    mengubah config MCP cuma dari terminal (tgagent), bukan lewat chat."""
    return mcp.describe() or (
        "(belum ada konektor MCP; tambah lewat terminal: "
        "edit ~/.tgagent/mcp.json + tgagent secret MCP_<NAMA>_TOKEN, "
        "lalu restart service)"
    )


@_logged("mcp_test")
async def mcp_test(name: str) -> str:
    """Tes koneksi satu konektor MCP dan tampilkan tool yang dimilikinya. Hanya-baca; pakai
    untuk memastikan konektornya hidup sebelum menyalahkan jaringan/impor/token."""
    return await mcp.test(name)


@_logged("mcp_remove")
async def mcp_remove(name: str) -> str:
    """Dinonaktifkan lewat chat: config MCP hanya boleh diubah lewat terminal.

    Backend mcp.remove() tetap ada (dipakai tes), tapi pintu chat-nya ditutup."""
    return "DITOLAK: " + mcp.MCP_TERMINAL_ONLY


@_logged("system_status")
async def system_status() -> str:
    """Status mesin bot, hanya-baca: model & mode pencarian, sandbox (bwrap/ripgrep),
    ruang disk, memori, jumlah konektor MCP, skill, routine aktif, dan self-review.
    Pakai saat pemilik bertanya "bot sehat?", "kok lambat/penuh?", atau sebelum
    menyalahkan kode. TIDAK memuat rahasia (tanpa token/URL berkredensial); untuk
    menguji satu konektor pakai mcp_test, untuk log bot lihat tgagent doctor di terminal."""
    import shutil
    import sys

    from tgagent import config, paths, self_review, skills

    s = config.Settings(validate=False)
    out = ["STATUS MESIN BOT (hanya-baca)"]
    out.append(
        f"- model: {s.MODEL}"
        + (f", cadangan: {s.FALLBACK_MODEL}" if s.FALLBACK_MODEL else ", tanpa model cadangan")
    )
    out.append(
        f"- pencarian web: {s.WEB_SEARCH}"
        + (" (mode cepat)" if s.FAST_MODE else "")
        + f", latar sains: {'aktif' if s.SCIENCE_RESEARCH else 'mati'}"
    )
    out.append(
        f"- python: {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    )
    tools_bin = [n for n in ("bwrap", "rg", "git", "playwright", "curl") if shutil.which(n)]
    missing = [n for n in ("bwrap", "rg") if n not in tools_bin]
    out.append(
        f"- program siap: {', '.join(tools_bin) or '(tidak ada)'}"
        + (f"; BELUM ADA: {', '.join(missing)}" if missing else "")
        + (" (tanpa bwrap: bash mati)" if "bwrap" in missing else "")
    )
    for label, target in (("disk ~/.tgagent", paths.HOME), ("disk workspace", policy.ROOT)):
        try:
            usage = shutil.disk_usage(str(target))
            out.append(f"- {label}: {usage.free // 2**30} GB bebas dari {usage.total // 2**30} GB")
        except OSError as exc:
            out.append(f"- {label}: tidak bisa dibaca ({type(exc).__name__})")
    try:
        mem = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, _, v = line.partition(":")
            mem[k] = int(v.split()[0])
        out.append(
            f"- memori: {mem['MemAvailable'] // 1024} MB bebas dari {mem['MemTotal'] // 1024} MB"
        )
    except (OSError, KeyError, ValueError):
        out.append("- memori: tidak bisa dibaca di sistem ini")
    try:
        servers = mcp.servers()
        out.append(
            f"- konektor MCP: {len(servers)} ({', '.join(sorted(servers)) or '-'})"
            " - rincian: mcp_list, uji: mcp_test <nama>"
        )
    except Exception as exc:  # noqa: BLE001 - status tidak boleh gagal total
        out.append(
            f"- konektor MCP: config tidak bisa dibaca ({type(exc).__name__}); cek "
            "~/.tgagent/mcp.json"
        )
    out.append(f"- skill terpasang: {len(skills.index())} (lihat: skill_list)")
    turn = runtime.current.get()
    if turn is not None:
        try:
            out.append(f"- routine aktif di chat ini: {len(routines.active(turn.chat_id))}")
        except Exception:  # noqa: BLE001 - ringkasan konteks: bagian yang gagal cukup ditandai
            out.append("- routine aktif: tidak bisa dibaca")
    out.append(f"- self-review: {'aktif' if self_review.enabled() else 'mati'}")
    return "\n".join(out)


ALL = [
    send_file,
    ask_choice,
    view_image,
    read_document,
    delegate,
    browser_screenshot,
    mcp_list,
    mcp_test,
    mcp_remove,
    system_status,
]
