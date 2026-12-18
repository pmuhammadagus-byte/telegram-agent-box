"""Sandbox path resolution, destructive-command denylist, and audit log."""

import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from tgagent import paths
from tgagent.config import Settings

logger = logging.getLogger(__name__)

# Unvalidated on purpose: importing must not need a token, and tests retarget ROOT.
ROOT = Path(Settings(validate=False).SANDBOX_ROOT)
AUDIT = paths.AUDIT

# Patterns rejected outright. Not a security boundary — the sandbox and git
# are. This catches the usual footguns before they run.
DENY = [
    re.compile(r"rm\s+-[a-zA-Z]*r[a-zA-Z]*\s+(/|~|\$HOME)(\s|$)"),
    re.compile(r"rm\s+-[a-zA-Z]*f[a-zA-Z]*\s+(/|~|\$HOME)(\s|$)"),
    re.compile(r"\bmkfs"),
    re.compile(r"\bdd\b[^|]*of=/dev/"),
    re.compile(r"\b(shutdown|reboot|halt|poweroff)\b"),
    re.compile(r"\binit\s+0\b"),
    re.compile(r":\s*\(\s*\)\s*\{"),
    re.compile(r"git\s+push\b[^|]*\s(--force|-f)(\s|$)"),
    re.compile(r"git\s+reset\s+--hard"),
    re.compile(r"git\s+clean\s+-[a-zA-Z]*f[a-zA-Z]*d"),
    re.compile(r">\s*/dev/sd[a-z]"),
    re.compile(r">\s*/etc/"),
]


class PolicyError(Exception):
    """Raised to the agent as a tool error."""


def resolve(path: str) -> Path:
    """Resolve `path` (relative to sandbox root) and refuse anything outside."""
    p = Path(path)
    p = (p if p.is_absolute() else ROOT / p).resolve()
    if not p.is_relative_to(ROOT):
        raise PolicyError(f"path outside sandbox {ROOT}: {path}")
    return p


def resolve_under(base: Path, path: str) -> Path:
    """Resolve `path` inside `base` and refuse anything that leaves it.

    For names that are not tool arguments but look like paths (todo keys):
    '..' and absolute paths are rejected, and resolve() follows symlinks so a
    link inside base cannot be used to reach outside it.
    """
    base = Path(base).resolve()
    p = Path(path)
    p = (p if p.is_absolute() else base / p).resolve()
    if p != base and not p.is_relative_to(base):
        raise PolicyError(f"path di luar {base}: {path}")
    return p


def inside_sandbox(p) -> Path | None:
    """`p` as a real file inside ROOT, or None when it must be skipped.

    Tool yang menyusuri isi folder (rglob) tidak lewat resolve(): satu symlink
    di dalam sandbox bisa menunjuk keluar, sehingga berkas di luar sandbox ikut
    terbaca - dan regex_replace bahkan menulis lewat symlink itu. Symlink
    dilewati, dan hasil resolve() yang mendarat di luar ROOT juga.
    """
    try:
        if Path(p).is_symlink():
            return None
        real = Path(p).resolve()
    except OSError:
        return None
    return real if real.is_relative_to(ROOT) else None


# One safe path component: no separator, no '..', no leading dot/dash.
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def check_name(value: str, what: str = "nama") -> str:
    """Validate a single path component that will be pasted into a path.

    todo_read/todo_write used to build ~/.tgagent/todos/<key>.md from an
    unvalidated key, so key="../skills/evil/SKILL" wrote outside that folder and
    could overwrite a skill's SKILL.md (permanent instruction injection)."""
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        raise PolicyError(
            f"{what} tidak valid: {value!r}. Pakai huruf/angka/'.'/'_'/'-' saja "
            "(tanpa '/', '..', atau path absolut)."
        )
    return value


def check_glob(pattern: str) -> str:
    """Reject a glob pattern that would walk out of the sandbox.

    Path.glob() follows '..' and absolute patterns, so glob("../*") listed
    ~/.tgagent (tokens, mcp.json) from inside the sandbox.
    """
    if not isinstance(pattern, str) or not pattern.strip():
        raise PolicyError("pattern kosong")
    pat = pattern.strip()
    if pat.startswith(("/", "~")) or os.path.isabs(pat) or "\\" in pat:
        raise PolicyError(f"pattern absolut/tidak valid: {pattern!r}")
    if any(part == ".." for part in pat.split("/")):
        raise PolicyError(f"pattern keluar sandbox ('..'): {pattern!r}")
    return pat


def rel(p: Path) -> str:
    return str(p.relative_to(ROOT)) or "."


def have_bwrap() -> bool:
    return shutil.which("bwrap") is not None


# Hasil probe, sekali per proses: None = belum diperiksa.
_BWRAP_PROC: bool | None = None


def bwrap_proc_ok() -> bool:
    """Bisa bwrap me-mount procfs baru di mesin ini?

    MicroVM (InstaBox) dan sebagian kontainer menolak `--proc /proc` dengan
    EPERM walau user namespace-nya jalan: tiap perintah shell lalu gagal dengan
    stderr bwrap mentah, dan semua tool yang butuh shell (bash, git, run_pytest)
    mati tanpa penjelasan. Mount procfs itulah yang membuat /proc host tidak
    terlihat, jadi kalau ditolak sandbox dijalankan tanpa /proc sama sekali
    (bwrap tidak me-mount apa pun), bukan tanpa isolasi.
    """
    global _BWRAP_PROC
    if _BWRAP_PROC is None:
        argv = [
            "bwrap",
            "--die-with-parent",
            "--unshare-pid",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/bin",
            "/bin",
            "--proc",
            "/proc",
            "/bin/true",
        ]
        try:
            _BWRAP_PROC = (
                subprocess.run(argv, check=False, capture_output=True, timeout=10).returncode == 0
            )
        except (OSError, subprocess.SubprocessError):
            _BWRAP_PROC = False
        if not _BWRAP_PROC:
            logger.warning(
                "bubblewrap tidak bisa me-mount /proc di mesin ini: tool shell jalan "
                "tanpa /proc (isolasi PID tetap aktif)"
            )
    return _BWRAP_PROC


def bwrap_argv() -> list[str]:
    """Mount namespace for bash: sandbox root rw, system dirs read-only,
    everything else (including home directories) absent."""
    # --unshare-pid is what makes `--proc /proc` safe. Without it the sandbox
    # shares the host PID namespace, so /proc re-exports every host process:
    # a command could read /proc/<pid>/environ (tokens) or SIGSTOP the bot.
    # In its own PID namespace /proc lists only the sandbox's own processes
    # (bwrap sets up the fresh procfs itself, no extra privilege needed).
    args = ["bwrap", "--die-with-parent", "--new-session", "--unshare-pid", "--clearenv"]
    args += ["--ro-bind", "/usr", "/usr"]
    for link, target in (
        ("/bin", "usr/bin"),
        ("/sbin", "usr/sbin"),
        ("/lib", "usr/lib"),
        ("/lib64", "usr/lib64"),
    ):
        args += ["--symlink", target, link]
    # /etc itself is never bound (it holds shadow); only what tools need.
    for f in (
        "/etc/resolv.conf",
        "/etc/hosts",
        "/etc/nsswitch.conf",
        "/etc/ssl",
        "/etc/ca-certificates",
        "/etc/passwd",
        "/etc/group",
        "/etc/localtime",
    ):
        if Path(f).exists():
            args += ["--ro-bind", f, f]
    if bwrap_proc_ok():
        args += ["--proc", "/proc"]
    args += [
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--bind",
        str(ROOT),
        str(ROOT),
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "SANDBOX_ROOT",
        str(ROOT),
        "--chdir",
        str(ROOT),
    ]
    return args


def check_command(cmd: str) -> None:
    for pat in DENY:
        if pat.search(cmd):
            raise PolicyError(
                f"command blocked by denylist ({pat.pattern}). "
                "Try a safer approach or a different command."
            )


# Cloud metadata endpoints never serve a legitimate coding task and hand out
# instance credentials — always blocked. Private/loopback/LAN addresses are
# blocked too (SSRF surface: web content can steer http tools at services on
# the host or LAN); set TGAGENT_ALLOW_PRIVATE_NET=1 to get the old behavior.
# Note: bash inside bwrap still has network access; this guard covers the
# http_request / web_fetch / browser_screenshot tools only.
_METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata"}


def _allow_private_net() -> bool:
    return os.getenv("TGAGENT_ALLOW_PRIVATE_NET", "").lower() in ("1", "true", "yes")


def _ip_unroutable(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return (
        a.is_private
        or a.is_loopback
        or a.is_link_local
        or a.is_reserved
        or a.is_multicast
        or a.is_unspecified
    )


def _private_ips(host: str) -> list[str]:
    """IPs this host resolves to that must not be reached (best effort:
    DNS rebinding between this check and the request is still possible)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return []  # let the request itself surface the DNS error
    return [ai[4][0] for ai in infos if _ip_unroutable(ai[4][0])]


def check_url(url: str) -> None:
    host = (urlparse(url).hostname or "").lower()
    if not host:
        raise PolicyError(f"url tidak punya host: {url}")
    if host in _METADATA_HOSTS:
        raise PolicyError(f"cloud metadata endpoint blocked: {host}")
    if _allow_private_net():
        return
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        ips = _private_ips(host)
    blocked = [ip for ip in ips if _ip_unroutable(ip)]
    if blocked:
        raise PolicyError(
            f"alamat jaringan privat/loopback diblokir: {blocked[0]} ({host}). "
            "Set TGAGENT_ALLOW_PRIVATE_NET=1 di .env bila memang perlu."
        )


_audit_warned = False


def audit(tool: str, args: dict, outcome: str, ms: int) -> None:
    row = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "tool": tool,
        "args": {k: str(v)[:200] for k, v in args.items()},
        "outcome": outcome[:300],
        "ms": ms,
    }
    try:
        if not AUDIT.exists():
            AUDIT.touch(mode=0o600)  # audit rows can contain command lines
        with AUDIT.open("a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError as exc:
        # Dulu senyap: disk penuh berarti tidak ada jejak audit sama sekali dan
        # tak seorang pun tahu. Sekali saja, supaya log tidak dibanjiri.
        global _audit_warned
        if not _audit_warned:
            _audit_warned = True
            logger.warning(
                "audit log tidak bisa ditulis (%s): %s; baris audit dilewati", AUDIT, exc
            )
