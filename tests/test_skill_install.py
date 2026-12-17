"""Installing SKILL.md skills from a GitHub repo tarball."""

import io
import stat
import tarfile

import pytest

from tgagent import paths, policy, runtime, skills


def _tarball(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"obra-superpowers-abc123/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


REPO = {
    "README.md": "# superpowers",
    "skills/brainstorming/SKILL.md": '---\nname: brainstorming\ndescription: "Use before writing code"\n---\n# Brainstorming\nAsk.',
    "skills/systematic-debugging/SKILL.md": "---\nname: Systematic Debugging\ndescription: >\n  Use when a bug\n  appears\n---\nSteps.",
    "skills/systematic-debugging/root-cause.md": "trace back",
    "skills/systematic-debugging/scripts/check.sh": "#!/bin/sh\ntrue\n",
    "skills/no-front/SKILL.md": "# Plain heading\nbody",
    "../escape/SKILL.md": "---\nname: evil\ndescription: x\n---\n",
}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "SKILLS_DIR", tmp_path)
    seen = []

    def fake(owner, repo, ref):
        seen.append((owner, repo, ref))
        return _tarball(REPO)

    monkeypatch.setattr(skills, "_download", fake)
    return seen


@pytest.mark.parametrize(
    "src,want",
    [
        ("obra/superpowers", ("obra", "superpowers", "", "")),
        (
            "obra/superpowers/skills/brainstorming",
            ("obra", "superpowers", "", "skills/brainstorming"),
        ),
        ("https://github.com/obra/superpowers", ("obra", "superpowers", "", "")),
        (
            "https://github.com/obra/superpowers/tree/main/skills",
            ("obra", "superpowers", "main", "skills"),
        ),
        ("obra/superpowers@v4.0.0", ("obra", "superpowers", "v4.0.0", "")),
    ],
)
def test_parse_source(src, want):
    assert skills.parse_source(src) == want


def test_install_whole_repo(tmp_path):
    res = dict(skills.install("obra/superpowers"))
    assert res == {
        "brainstorming": "dipasang",
        "systematic-debugging": "dipasang",
        "no-front": "dipasang",
    }
    idx = dict(skills.index())
    assert idx["brainstorming"] == "Use before writing code"
    assert idx["systematic-debugging"] == "Use when a bug appears"
    assert idx["no-front"] == "Plain heading"
    text = skills.read("systematic-debugging")
    assert "root-cause.md" in text
    assert skills.read("systematic-debugging", "root-cause.md") == "trace back"
    assert "evil" not in idx and not (tmp_path.parent / "escape").exists()
    assert (
        (tmp_path / "brainstorming" / ".source").read_text().startswith("github:obra/superpowers")
    )


def test_install_subdir_and_no_overwrite():
    assert skills.install("obra/superpowers/skills/brainstorming") == [
        ("brainstorming", "dipasang")
    ]
    assert skills.install("obra/superpowers/skills/brainstorming") == [
        ("brainstorming", "dilewati (sudah ada)")
    ]
    assert skills.install("obra/superpowers/skills/brainstorming", overwrite=True) == [
        ("brainstorming", "dipasang")
    ]


def test_cli_install_hapus_list(capsys):
    """`tgagent skill ...` adalah jalur resmi pasang/hapus skill dari terminal."""
    assert skills.cli(["install", "obra/superpowers"]) == 0
    out = capsys.readouterr().out
    assert "brainstorming: dipasang" in out and "systematic-debugging: dipasang" in out

    assert skills.cli(["hapus", "brainstorming"]) == 0
    assert "Skill dihapus." in capsys.readouterr().out

    assert skills.cli(["hapus", "tidak-ada"]) == 1
    assert "Skill tidak ditemukan." in capsys.readouterr().out

    assert skills.cli(["list"]) == 0
    assert "systematic-debugging" in capsys.readouterr().out

    assert skills.cli([]) == 2
    assert "tgagent skill install" in capsys.readouterr().out


def test_read_file_cannot_escape(tmp_path):
    skills.install("obra/superpowers")
    with pytest.raises(FileNotFoundError):
        skills.read("brainstorming", "../systematic-debugging/root-cause.md/../../../x")


def test_no_skill_found():
    with pytest.raises(FileNotFoundError):
        skills.fetch("obra/superpowers/docs")


def test_delete_removes_folder(tmp_path):
    skills.install("obra/superpowers")
    assert skills.delete("systematic-debugging")
    assert not (tmp_path / "systematic-debugging").exists()


@pytest.mark.asyncio
async def test_tool_rejected_from_chat(tmp_path, _env):
    """skill_install lewat chat ditolak; jalur resminya CLI `tgagent skill install`.

    Termasuk saat pemilik menekan tombol setuju: tidak ada unduhan dan tidak ada
    folder skill baru. _env mencatat setiap unduhan, jadi ini sekaligus bukti
    bahwa sisa implementasi chat yang dulu ada sudah benar-benar hilang."""
    from tgagent import assistant_tools as at

    tok = runtime.current.set(None)
    out = await at.skill_install(source="obra/superpowers")
    runtime.current.reset(tok)
    assert out.startswith("DITOLAK") and "tgagent skill install" in out
    assert skills.index() == []

    async def allow(q):
        return True

    tok = runtime.current.set(runtime.Turn(1, 2, None, confirm=allow))
    out = await at.skill_install(source="obra/superpowers")
    runtime.current.reset(tok)
    assert out.startswith("DITOLAK") and skills.index() == []
    assert _env == []


def test_suggest_close_repo_name():
    names = ["superpowers", "superpowers-marketplace", "other"]
    assert skills._suggest("superpower", names) == "superpowers"
    assert skills._suggest("SuperPowers", names) == "superpowers"
    assert skills._suggest("zzz-unrelated", names) == ""
    assert skills._suggest("x", []) == ""


def test_installed_files_and_dirs_are_private(tmp_path):
    """Skill yang dipasang tidak boleh terbaca user lokal lain: 0700/0600.

    `save()` dulu menulis berkas skill 0644 (dan direktori mengikuti umask),
    padahal isi skill ikut dipakai agent sebagai instruksi."""
    skills.install("obra/superpowers")
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    d = tmp_path / "systematic-debugging"
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "scripts").stat().st_mode) == 0o700
    for f in (d / "SKILL.md", d / "root-cause.md", d / "scripts" / "check.sh", d / ".source"):
        assert stat.S_IMODE(f.stat().st_mode) == 0o600, f
    # isi SKILL.md dulu 0644: mode lama diperbaiki saat dipasang ulang
    (d / "SKILL.md").chmod(0o644)
    skills.install("obra/superpowers", overwrite=True)
    assert stat.S_IMODE((d / "SKILL.md").stat().st_mode) == 0o600
    assert not (tmp_path / ".systematic-debugging.tmp").exists()


# ---- anti-SSRF di _download (temuan audit R-2) -----------------------------


# Fixture autouse di atas mengganti `skills._download` dengan tarball buatan;
# tes anti-SSRF di bawah justru harus memanggil yang asli.
_REAL_DOWNLOAD = skills._download


class _FakeStream:
    """Konteks `client.stream(...)`: membalas satu "response" buatan."""

    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self.resp

    def __exit__(self, *exc):
        return False


class _FakeClient:
    def __init__(self, resp, seen, **kw):
        self.resp, self.seen = resp, seen

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def stream(self, method, url, headers=None):
        self.seen.append(url)
        return _FakeStream(self.resp)


def _fake_response(url: str):
    return type("Resp", (), {"url": url, "status_code": 200, "raise_for_status": lambda s: None})()


def _patch_httpx(monkeypatch, resp_url: str) -> list[str]:
    """Ganti httpx.Client supaya `_download` "menerima" redirect ke resp_url."""
    import httpx

    seen: list[str] = []
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: _FakeClient(_fake_response(resp_url), seen, **kw)
    )
    return seen


def test_download_checks_url_before_and_after_redirect(monkeypatch):
    """URL awal dan alamat akhir (setelah redirect) dua-duanya lewat check_url.

    Sebelum ini `skills._download` tidak lewat `policy.check_url` sama sekali,
    padahal kliennya `follow_redirects=True`: redirect (atau proxy di mesin
    pengguna) bisa mendarat di loopback/metadata."""
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")  # metadata tetap diblokir
    seen = _patch_httpx(monkeypatch, "http://169.254.169.254/latest/meta-data/")
    checked: list[str] = []
    real = policy.check_url

    def _rec(u):
        checked.append(u)
        real(u)

    monkeypatch.setattr(skills.policy, "check_url", _rec)
    with pytest.raises(policy.PolicyError, match="metadata"):
        _REAL_DOWNLOAD("obra", "superpowers", "")
    assert checked[0] == "https://api.github.com/repos/obra/superpowers/tarball"
    assert checked[-1] == "http://169.254.169.254/latest/meta-data/"
    assert seen == ["https://api.github.com/repos/obra/superpowers/tarball"]


def test_download_blocks_redirect_to_loopback(monkeypatch):
    """Redirect ke loopback (mis. proxy/sidecar lokal) ditolak sebelum dibaca."""
    monkeypatch.delenv("TGAGENT_ALLOW_PRIVATE_NET", raising=False)
    monkeypatch.setattr(policy, "_private_ips", lambda host: [])  # api.github.com: publik
    _patch_httpx(monkeypatch, "http://127.0.0.1:9222/tarball")
    with pytest.raises(policy.PolicyError, match="privat/loopback"):
        _REAL_DOWNLOAD("obra", "superpowers", "")
