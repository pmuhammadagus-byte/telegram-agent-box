"""Where runtime state lives. Override with TGAGENT_HOME."""

import os
from pathlib import Path

HOME = Path(os.getenv("TGAGENT_HOME", str(Path.home() / ".tgagent"))).expanduser()
ENV = HOME / ".env"
DB = HOME / "store.db"
AUDIT = HOME / "audit.log"
TOOLS_DIR = HOME / "tools"
SKILLS_DIR = HOME / "skills"

# Isi ~/.tgagent itu privat: token (.env), transkrip chat (store.db + audit.log),
# memori, dan rencana tugas. mkdir/write memakai umask proses, jadi umask 022
# meninggalkan direktori 0755 dan file 0644 — bisa dibaca user lokal lain.
DIR_MODE = 0o700
FILE_MODE = 0o600


def restrict(path, mode: int = FILE_MODE) -> None:
    """Tighten an existing path to `mode`, but only when it is too open.

    Files/dirs that are already correct are left alone (no churn on every
    start), and a path we cannot stat or chmod (not ours, read-only fs) is
    simply left as is: this must never take the bot down.
    """
    try:
        if Path(path).stat().st_mode & 0o077:
            os.chmod(path, mode)
    except OSError:
        pass


def private_dir(path) -> Path:
    """mkdir -p with 0700, and fix a directory an older version left at 0755."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    restrict(path, DIR_MODE)
    return path


def private_file(path, mode: int = FILE_MODE) -> Path:
    """Pre-create a file with 0600, and fix one that is already group/world-readable.

    sqlite3.connect()/write_text() create their file with the process umask
    (0644 normally), which is how store.db — every chat transcript — ended up
    readable by other local users.
    """
    path = Path(path)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, mode)
            os.close(fd)
        except OSError:
            pass  # race with another writer: the connect/create still works
    restrict(path, mode)
    return path


def ensure_home() -> Path:
    """Siapkan ~/.tgagent dan isinya, saat benar-benar dipakai.

    Dulu modul ini membuat direktori dan berkas saat diimpor, jadi `import
    tgagent` (termasuk `tgagent doctor` di mesin yang belum disetel, atau tes
    yang cuma mengimpor paket) sudah menulis ke home pengguna. Pemanggil yang
    tahu dirinya butuh folder itu sekarang yang memanggil fungsi ini; pembuatan
    berkas lain (store.db, tools/, skills/, todos/) sudah malas di modulnya
    masing-masing.
    """
    private_dir(HOME)
    private_dir(TOOLS_DIR)
    private_dir(SKILLS_DIR)
    private_file(AUDIT)  # 0600: baris audit memuat command line
    restrict(ENV)  # jangan dibuat kalau belum ada, hanya dikencangkan
    return HOME
