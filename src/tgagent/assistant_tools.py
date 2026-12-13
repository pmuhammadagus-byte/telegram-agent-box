"""Tools that make the bot a long-running assistant, not a one-shot coder:
memory about the person, reusable skills, routines, and progress updates.

Each acts for the chat/user in runtime.current, set by the bot per turn.
"""

from __future__ import annotations

from zoneinfo import ZoneInfo

from tgagent import memory, routines, runtime, skills
from tgagent.config import Settings
from tgagent.tools import _logged

MAX_UPDATES_PER_TURN = 5


def _tz() -> ZoneInfo:
    return ZoneInfo(Settings(validate=False).TIMEZONE)


@_logged("remember")
async def remember(fact: str) -> str:
    """Simpan fakta/preferensi tentang user untuk sesi berikutnya (nama, proyek,
    keputusan, gaya jawaban yang disukai). Satu fakta pendek per panggilan.
    Panggil SETIAP kali user menyebut sesuatu yang akan berguna lagi."""
    t = runtime.get()
    mem_id, created = memory.add(t.user_id, fact)
    return f"{'saved' if created else 'already saved'} as memory #{mem_id}"


@_logged("forget")
async def forget(memory_id: int) -> str:
    """Hapus satu memori (pakai id dari daftar memori), mis. bila sudah basi atau salah."""
    t = runtime.get()
    return "deleted" if memory.delete(t.user_id, int(memory_id)) else "ERROR: memory id not found"


@_logged("list_memories")
async def list_memories() -> str:
    """Tampilkan semua memori tentang user ini, dengan id-nya."""
    t = runtime.get()
    rows = memory.items(t.user_id)
    return "\n".join(f"[{i}] {x}" for i, x in rows) or "(belum ada memori)"


@_logged("skill_list")
async def skill_list() -> str:
    """Daftar skill (nama: kapan dipakai). Cek ini sebelum tugas yang mungkin pernah dikerjakan."""
    return skills.render() or "(belum ada skill)"


@_logged("skill_read")
async def skill_read(name: str, file: str = "") -> str:
    """Baca isi lengkap satu skill sebelum mengerjakan tugas yang cocok dengannya.
    file: file pendukung di folder skill itu (daftarnya ada di akhir SKILL.md)."""
    return skills.read(name, file)


@_logged("skill_install")
async def skill_install(source: str, overwrite: bool = False) -> str:
    """Pasang skill dari GitHub saat user memintanya, mis. 'obra/superpowers',
    'owner/repo/skills/nama', atau URL github.com/.../tree/main/skills. Setiap
    folder berisi SKILL.md jadi satu skill. Pemilik bot diminta menyetujui lewat
    tombol sebelum ditulis. overwrite=True mengganti skill bernama sama."""
    import asyncio

    turn = runtime.current.get()
    if turn is None or turn.confirm is None:
        return ("ERROR: pasang skill butuh persetujuan pemilik lewat tombol di chat bot; "
                "atau pemilik kirim /skills install <sumber>.")
    try:
        pkgs = await asyncio.to_thread(skills.fetch, source)
    except (ValueError, FileNotFoundError, PermissionError) as exc:
        return f"ERROR: {exc}"
    names = ", ".join(p.name for p in pkgs)
    origin = pkgs[0].repo or source
    ok = await turn.confirm(f"Pasang {len(pkgs)} skill dari {origin}? {names[:600]}")
    if not ok:
        return "Pemilik menolak; skill tidak dipasang."
    res = skills.save(pkgs, overwrite)
    head = f"sumber: {origin}" + (f" (dicocokkan dari '{source}')" if origin != source else "")
    return head + "\n" + "\n".join(f"{n}: {s}" for n, s in res)


@_logged("skill_write")
async def skill_write(name: str, description: str, body: str) -> str:
    """Buat/perbarui skill: langkah kerja yang terbukti berhasil, supaya lain kali
    langsung dipakai. name: huruf kecil-dan-strip. description: kapan dipakai.
    body: langkah bernomor, perintah persis, jebakan yang ditemui.
    BUKAN untuk skill dari GitHub/pihak lain (mis. obra/superpowers): pakai
    skill_install, jangan menulis tiruannya sendiri."""
    from tgagent import verify

    turn = runtime.current.get()
    if turn is not None and verify.install_request(turn.request):
        # Tonight's failure: "install skill obra superpower" produced a home-made
        # imitation. An install request is served by skill_install only.
        return ("ERROR: user minta MEMASANG skill dari luar, bukan menulis skill baru. "
                "Pakai skill_install dengan sumber GitHub-nya, mis. "
                "skill_install('obra/superpowers'); nama tidak persis juga boleh "
                "('obra superpower'), akan dicocokkan ke repo yang ada.")
    f = skills.write(name, description, body)
    return f"skill saved: {f.parent.name}"


@_logged("routine_add")
async def routine_add(task: str, when: str) -> str:
    """Jadwalkan tugas yang dijalankan otomatis lalu hasilnya dikirim ke chat ini.
    task: instruksi lengkap (mis. 'cari berita AI terbaru dan ringkas'). when:
    'in 30m' | 'at 2026-12-24 07:00' | 'every 2h' | 'daily 07:00' (waktu lokal)."""
    t = runtime.get()
    tz = _tz()
    r = routines.add(t.chat_id, t.user_id, task, when, tz)
    return "scheduled " + routines.describe(r, tz)


@_logged("routine_list")
async def routine_list() -> str:
    """Daftar routine aktif di chat ini."""
    t = runtime.get()
    tz = _tz()
    rows = routines.active(t.chat_id)
    return "\n".join(routines.describe(r, tz) for r in rows) or "(tidak ada routine)"


@_logged("routine_delete")
async def routine_delete(routine_id: int) -> str:
    """Hentikan satu routine (id dari routine_list)."""
    t = runtime.get()
    return "stopped" if routines.delete(t.chat_id, int(routine_id)) else "ERROR: routine not found"


@_logged("send_update")
async def send_update(text: str) -> str:
    """Kirim kabar progres singkat ke user DI TENGAH tugas panjang (temuan penting,
    blocker, atau 'sedang menjalankan test'). Bukan untuk jawaban akhir."""
    t = runtime.get()
    if t.send is None:
        return "ERROR: no chat to send to"
    if t.updates_sent >= MAX_UPDATES_PER_TURN:
        return "ERROR: update limit reached for this task; put the rest in the final answer"
    text = text.strip()
    if not text:
        return "ERROR: empty update"
    await t.send(text[:1000])
    t.updates_sent += 1
    return "sent"


ALL = [
    remember, forget, list_memories,
    skill_list, skill_read, skill_write, skill_install,
    routine_add, routine_list, routine_delete,
    send_update,
]
