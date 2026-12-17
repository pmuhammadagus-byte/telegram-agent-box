"""Skills: SKILL.md packages installed from GitHub (or by the owner) and reused.

The agent never writes skills itself; skills are installed from the terminal
only (CLI `tgagent skill install/hapus`, `skills.cli()`) and read via skill_read.

Each skill is ~/.tgagent/skills/<name>/SKILL.md with a small header:

    ---
    name: deploy-vps
    description: Langkah deploy app ke VPS Instabox
    ---
    1. ...

Only names and descriptions go into every prompt; the body is read on demand
with skill_read(), so many skills cost few tokens.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import tarfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from tgagent import paths, policy

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_BODY = 20000


# Satu sumber pesan penolakan mutasi skill lewat chat: dipakai bot.py dan
# skill_install. Jalur resminya terminal (tgagent skill ...); ubah teks di sini saja.
# (Konstanta ini dulu ditulis dua kali di file ini: definisi kedua menimpa yang
# pertama, sehingga teks yang disunting lebih dulu tidak pernah terpakai.)
SKILL_TERMINAL_ONLY = (
    "Pasang/hapus skill hanya lewat terminal: "
    "tgagent skill install <owner/repo> atau tgagent skill hapus <nama>. "
    "/skills di chat hanya untuk melihat daftar."
)


def _dir() -> Path:
    return Path(paths.SKILLS_DIR)


def _check(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("nama skill: huruf kecil, angka, '-', maks 40 karakter")
    return name


def _front(text: str) -> tuple[dict[str, str], str]:
    """Frontmatter keys (single-line, quoted or folded `|`/`>` values) and body."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.DOTALL)
    if not m:
        return {}, text
    out: dict[str, str] = {}
    key = None
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if km:
            key, val = km.group(1), km.group(2).strip()
            out[key] = "" if val in ("|", ">", "|-", ">-") else val
        elif key and line.startswith((" ", "\t")):
            out[key] = (out[key] + " " + line.strip()).strip()
    for k, v in out.items():
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            out[k] = v[1:-1]
    return out, m.group(2)


def _parse(text: str) -> tuple[str, str]:
    """Return (description, body)."""
    meta, body = _front(text)
    return " ".join(meta.get("description", "").split()), body


def files(name: str) -> list[str]:
    """Extra files shipped with a skill (installed skills often have some)."""
    d = _dir() / _check(name)
    return sorted(
        str(p.relative_to(d))
        for p in d.rglob("*")
        if p.is_file() and p.name not in ("SKILL.md", SOURCE_FILE)
    )


def read(name: str, file: str = "") -> str:
    d = _dir() / _check(name)
    if not (d / "SKILL.md").exists():
        raise FileNotFoundError(f"skill '{name}' tidak ada")
    if not file:
        text = (d / "SKILL.md").read_text()
        extra = files(name)
        if extra:
            text += "\n\n[file pendukung, baca dengan skill_read(name, file=...)]\n" + "\n".join(
                f"- {x}" for x in extra
            )
        return text
    f = (d / file).resolve()
    if not f.is_relative_to(d.resolve()) or not f.is_file():
        raise FileNotFoundError(f"file '{file}' tidak ada di skill '{name}'")
    return f.read_text(errors="replace")


def delete(name: str) -> bool:
    d = _dir() / _check(name)
    if not (d / "SKILL.md").exists():
        return False
    shutil.rmtree(d, ignore_errors=True)
    return True


def index() -> list[tuple[str, str]]:
    out = []
    for f in sorted(_dir().glob("*/SKILL.md")):
        try:
            desc, _ = _parse(f.read_text())
        except OSError:
            continue
        out.append((f.parent.name, desc))
    return out


def render() -> str:
    return "\n".join(f"- {n}: {d[:200]}" for n, d in index())


# ---- install from GitHub ----------------------------------------------------

SOURCE_FILE = ".source"
MAX_DOWNLOAD = 30 * 1024 * 1024
MAX_SKILL_FILES = 100
MAX_SKILL_BYTES = 2 * 1024 * 1024
_SRC_RE = re.compile(
    r"^(?:https?://github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?"
    r"(?:@([\w./-]+?))?(?:/tree/([\w.-]+))?(?:/(.*?))?/?$"
)


@dataclass
class Package:
    name: str
    description: str
    path: str  # folder inside the repo
    files: dict[str, bytes] = field(default_factory=dict)
    repo: str = ""  # owner/repo it really came from (after name matching)


class RepoNotFound(FileNotFoundError):
    def __init__(self, msg: str, suggestion: str = ""):
        super().__init__(msg)
        self.suggestion = suggestion


def parse_source(source: str) -> tuple[str, str, str, str]:
    """'obra/superpowers', 'owner/repo/sub/dir', 'owner/repo@ref' or a
    github.com URL (…/tree/<ref>/<dir>) -> (owner, repo, ref, subdir).
    Spoken forms like 'obra superpower' are read as owner/repo."""
    source = source.strip()
    words = source.split()
    if "/" not in source and len(words) == 2:
        source = "/".join(words)
    m = _SRC_RE.match(source)
    if not m:
        raise ValueError("sumber skill: owner/repo, owner/repo/folder, atau URL github.com")
    owner, repo, ref, tree_ref, sub = m.groups()
    return owner, repo, (tree_ref or ref or ""), (sub or "").strip("/")


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", text.strip().lower()).strip("-")
    return s[:40].rstrip("-")


def _suggest(repo: str, names: list[str]) -> str:
    """Closest existing repo name for a mistyped one ('superpower' ->
    'superpowers'), or '' when nothing is close enough."""
    import difflib

    low = {n.lower(): n for n in names}
    if repo.lower() in low and low[repo.lower()] != repo:
        return low[repo.lower()]
    hit = difflib.get_close_matches(repo.lower(), list(low), n=1, cutoff=0.8)
    return low[hit[0]] if hit else ""


def _owner_repos(client, owner: str, headers: dict) -> list[str]:
    """Public repo names of a user or org (first 300); [] on any error."""
    names: list[str] = []
    try:
        for page in (1, 2, 3):
            r = client.get(
                f"https://api.github.com/users/{owner}/repos",
                params={"per_page": 100, "page": page},
                headers=headers,
            )
            if r.status_code != 200:
                break
            batch = [x.get("name", "") for x in r.json() if isinstance(x, dict)]
            names += batch
            if len(batch) < 100:
                break
    except Exception:  # noqa: BLE001 - klien disuntikkan; galat apa pun -> daftar kosong
        return names
    return names


def _download(owner: str, repo: str, ref: str) -> bytes:
    """Unduh tarball repo dari api.github.com.

    Dua kali lewat `policy.check_url`: URL awal dan alamat akhir (setelah
    redirect). Sebelumnya jalur ini tidak melewatinya sama sekali; URL-nya
    memang dibentuk dari owner/repo, tapi redirect GitHub (dan proxy yang
    dipakai di mesin pengguna) bisa mendarat di loopback/alamat metadata —
    sama seperti lubang SSRF yang dulu ditutup di tools web dan browser.
    """
    import httpx

    url = f"https://api.github.com/repos/{owner}/{repo}/tarball" + (f"/{ref}" if ref else "")
    policy.check_url(url)
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "tgagent"}
    token = (
        os.environ.get("GITHUB_TOKEN")
        or os.environ.get("MCP_GITHUB_TOKEN")
        or os.environ.get("GITHUB_MCP_TOKEN")
    )
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with (
        httpx.Client(timeout=60, follow_redirects=True) as c,
        c.stream("GET", url, headers=headers) as r,
    ):
        policy.check_url(str(r.url))  # alamat akhir setelah redirect
        if r.status_code == 404:
            hint = _suggest(repo, _owner_repos(c, owner, headers))
            tip = (
                (f" Mungkin maksudnya: {owner}/{hint} ? Coba: /skills install {owner}/{hint}")
                if hint
                else ""
            )
            raise RepoNotFound(
                f"repo {owner}/{repo}{'@' + ref if ref else ''} tidak ditemukan di GitHub "
                "(404: salah nama, atau private tanpa akses)." + tip,
                hint,
            )
        if r.status_code in (401, 403):
            raise PermissionError(f"GitHub menolak ({r.status_code}): rate limit atau token")
        r.raise_for_status()
        buf = io.BytesIO()
        for chunk in r.iter_bytes():
            buf.write(chunk)
            if buf.tell() > MAX_DOWNLOAD:
                raise ValueError("repo terlalu besar untuk dipasang sebagai skill")
    return buf.getvalue()


def fetch(source: str) -> list[Package]:
    """Download a GitHub repo and return every skill folder (one SKILL.md
    each) under the requested subdir. Nothing is written yet."""
    owner, repo, ref, sub = parse_source(source)
    try:
        raw = _download(owner, repo, ref)
    except RepoNotFound as exc:
        # "obra/superpower" -> obra/superpowers: one close match by the same
        # owner is taken (the owner still approves the exact source shown).
        if not exc.suggestion:
            raise
        repo = exc.suggestion
        raw = _download(owner, repo, ref)
    entries: dict[str, tarfile.TarInfo] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for mem in tar.getmembers():
            parts = PurePosixPath(mem.name).parts[1:]  # drop "<owner>-<repo>-<sha>/"
            if not parts or ".." in parts or not mem.isfile():
                continue
            entries["/".join(parts)] = mem
        skill_dirs = sorted(
            str(PurePosixPath(p).parent) if "/" in p else ""
            for p in entries
            if PurePosixPath(p).name == "SKILL.md"
            and (not sub or p == f"{sub}/SKILL.md" or p.startswith(sub + "/"))
        )
        pkgs: list[Package] = []
        used: set[str] = set()
        for d in skill_dirs:
            prefix = f"{d}/" if d else ""
            text = tar.extractfile(entries[prefix + "SKILL.md"]).read().decode("utf-8", "replace")
            meta, body = _front(text)
            name = _slug(meta.get("name") or PurePosixPath(d).name or repo)
            if not name or not NAME_RE.match(name) or name in used:
                continue
            desc = " ".join(meta.get("description", "").split())
            if not desc:
                desc = next((l.strip("# ").strip() for l in body.splitlines() if l.strip()), name)
            pkg = Package(name, desc, d or ".")
            total = 0
            for p, mem in entries.items():
                if not p.startswith(prefix):
                    continue
                rel = p[len(prefix) :]
                # a nested skill folder is its own package
                if any(
                    f"{prefix}{'/'.join(PurePosixPath(rel).parts[:i])}" in skill_dirs
                    for i in range(1, len(PurePosixPath(rel).parts))
                ):
                    continue
                total += mem.size
                if len(pkg.files) >= MAX_SKILL_FILES or total > MAX_SKILL_BYTES:
                    break
                pkg.files[rel] = tar.extractfile(mem).read()
            if not meta.get("description"):
                # index() reads the header, so give header-less skills one
                pkg.files["SKILL.md"] = (
                    f"---\nname: {name}\ndescription: {desc}\n---\n{body}"
                ).encode()
            used.add(name)
            pkgs.append(pkg)
    if not pkgs:
        where = f"{owner}/{repo}" + (f"/{sub}" if sub else "")
        raise FileNotFoundError(f"tidak ada SKILL.md di {where}")
    for p in pkgs:
        p.repo = f"{owner}/{repo}"
        p.files.setdefault(
            SOURCE_FILE, f"github:{owner}/{repo}{'@' + ref if ref else ''}/{p.path}\n".encode()
        )
    return pkgs


def save(pkgs: list[Package], overwrite: bool = False) -> list[tuple[str, str]]:
    """Write fetched packages to ~/.tgagent/skills. Returns (name, status)."""
    out = []
    root = paths.private_dir(_dir())  # 0700, sama seperti isi ~/.tgagent lain
    for p in pkgs:
        dest = root / p.name
        if (dest / "SKILL.md").exists() and not overwrite:
            out.append((p.name, "dilewati (sudah ada)"))
            continue
        tmp = root / f".{p.name}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        for rel, data in p.files.items():
            f = (tmp / rel).resolve()
            if not f.is_relative_to(tmp.resolve()):
                continue
            # Isi skill privat: direktori 0700, berkas 0600 (seperti
            # ~/.tgagent lain). chmod 0644 dulu membuat isinya terbaca user
            # lokal lain begitu SKILLS_DIR dibuat lebih longgar oleh umask.
            paths.private_dir(f.parent)
            f.write_bytes(data)
            paths.restrict(f, paths.FILE_MODE)
        shutil.rmtree(dest, ignore_errors=True)
        tmp.rename(dest)
        out.append((p.name, "dipasang"))
    return out


def install(source: str, overwrite: bool = False) -> list[tuple[str, str]]:
    return save(fetch(source), overwrite)


def cli(argv: list[str]) -> int:
    """`tgagent skill ...`: jalur resmi pasang/hapus skill dari terminal."""
    if len(argv) >= 2 and argv[0] in ("install", "pasang"):
        overwrite = "--ganti" in argv[2:] or "--overwrite" in argv[2:]
        print(f"Mengunduh skill dari {argv[1]}...")
        try:
            res = install(argv[1], overwrite)
        except (ValueError, FileNotFoundError, PermissionError) as exc:
            print(f"Gagal: {exc}")
            return 1
        except Exception as exc:  # noqa: BLE001 - galat jaringan/izin jadi pesan 'Gagal mengunduh'
            print(f"Gagal mengunduh: {type(exc).__name__}: {exc}")
            return 1
        for name, status in res:
            print(f"{name}: {status}")
        return 0
    if len(argv) == 2 and argv[0] in ("hapus", "remove", "rm"):
        try:
            ok = delete(argv[1])
        except ValueError as exc:
            print(f"Gagal: {exc}")
            return 1
        print("Skill dihapus." if ok else "Skill tidak ditemukan.")
        return 0 if ok else 1
    if argv[:1] == ["list"]:
        print(render() or "Belum ada skill.")
        return 0
    print(
        "Pakai: tgagent skill install <owner/repo> [--ganti] | "
        "tgagent skill hapus <nama> | tgagent skill list"
    )
    return 2
