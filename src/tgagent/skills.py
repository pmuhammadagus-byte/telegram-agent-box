"""Skills: how-to notes the agent writes for itself and reuses.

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

import re
from pathlib import Path

from tgagent import paths

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
MAX_BODY = 20000


def _dir() -> Path:
    return Path(paths.SKILLS_DIR)


def _check(name: str) -> str:
    name = name.strip().lower()
    if not NAME_RE.match(name):
        raise ValueError("nama skill: huruf kecil, angka, '-', maks 40 karakter")
    return name


def _parse(text: str) -> tuple[str, str]:
    """Return (description, body)."""
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, re.S)
    if not m:
        return "", text
    desc = ""
    for line in m.group(1).splitlines():
        if line.startswith("description:"):
            desc = line.split(":", 1)[1].strip()
    return desc, m.group(2)


def write(name: str, description: str, body: str) -> Path:
    name = _check(name)
    description = " ".join(description.split())[:200]
    if not description:
        raise ValueError("description wajib diisi (kapan skill ini dipakai)")
    if len(body) > MAX_BODY:
        raise ValueError(f"isi skill terlalu panjang (maks {MAX_BODY} karakter)")
    d = _dir() / name
    d.mkdir(parents=True, exist_ok=True)
    f = d / "SKILL.md"
    f.write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body.strip()}\n")
    return f


def read(name: str) -> str:
    f = _dir() / _check(name) / "SKILL.md"
    if not f.exists():
        raise FileNotFoundError(f"skill '{name}' tidak ada")
    return f.read_text()


def delete(name: str) -> bool:
    f = _dir() / _check(name) / "SKILL.md"
    if not f.exists():
        return False
    f.unlink()
    try:
        f.parent.rmdir()
    except OSError:
        pass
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
    return "\n".join(f"- {n}: {d}" for n, d in index())
