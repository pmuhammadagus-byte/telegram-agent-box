"""Tonight's real Telegram failures, replayed against the REAL agent core.

Each scenario drives the actual agent (system prompt, context, tools,
transcript, verification) with a scripted model that repeats what the bot did
on 13 Dec: invent a skill instead of installing it, name the wrong secret and
ask "mau cek?", invent functions and claim a fix with zero edits, ask for a
token in chat, call a repo missing without looking, and go silent on a hang.
The script then behaves well only if the agent core pushes it there; the
stubborn variants show what the owner receives when the model never improves.
"""
import asyncio
import io
import json
import tarfile
import time

import pytest
from pydantic_ai.messages import (ModelRequest, ModelResponse, RetryPromptPart, TextPart,
                                  ToolCallPart, ToolReturnPart, UserPromptPart)

from tgagent import agent, mcp, paths, policy, runtime, skills, store

OWNER = 6206096363
CHAT = 6206096363

APP_JS = """function total(items) {
  let sum = 0;
  for (let i = 1; i < items.length; i++) sum += items[i].price;
  return sum;
}
"""


class Script:
    """Scripted model: returns the next step each time it is asked. A step is a
    ModelResponse, a str (final text), a (tool, args) tuple, or a callable
    taking the messages. Every request the model received is recorded."""

    def __init__(self, *steps, repeat_last=False):
        self.steps, self.repeat_last, self.seen, self.infos = list(steps), repeat_last, [], []

    def __call__(self, messages, info):
        self.seen.append(list(messages))
        self.infos.append(info)
        if not self.steps:
            raise AssertionError("model asked more often than scripted")
        step = self.steps[0] if (self.repeat_last and len(self.steps) == 1) else self.steps.pop(0)
        if callable(step):
            step = step(messages)
        if isinstance(step, str):
            return ModelResponse(parts=[TextPart(step)])
        if isinstance(step, tuple):
            return ModelResponse(parts=[ToolCallPart(step[0], step[1])])
        return step

    def feedback(self, i):
        """What the agent told the model before its i-th answer (retry text)."""
        last = self.seen[i][-1]
        return "\n".join(str(getattr(p, "content", "")) for p in last.parts)

    def tool_results(self, i):
        return [p for m in self.seen[i] for p in m.parts if isinstance(p, ToolReturnPart)]


@pytest.fixture
def world(monkeypatch, tmp_path):
    root = tmp_path / "workspace"
    (root / "shop").mkdir(parents=True)
    (root / "shop" / "app.js").write_text(APP_JS)
    monkeypatch.setattr(policy, "ROOT", root.resolve())
    monkeypatch.setenv("SANDBOX_ROOT", str(root))
    monkeypatch.setenv("AUTO_LEARN", "1")  # old .env value: must change nothing
    monkeypatch.delenv("MCP_GITHUB_TOKEN", raising=False)
    sent, asked = [], []

    async def send(text):
        sent.append(text)

    async def confirm(question):
        asked.append(question)
        return True

    turn = runtime.Turn(CHAT, OWNER, send, confirm=confirm)
    token = runtime.current.set(turn)
    yield type("W", (), {"root": root, "turn": turn, "sent": sent, "asked": asked})
    runtime.current.reset(token)


def _tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"obra-superpowers-abc123/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---- (1) "install skill obra superpower" -------------------------------------

async def test_skill_request_installs_the_real_repo(world, scripted, monkeypatch):
    tried = []

    def download(owner, repo, ref):
        tried.append(f"{owner}/{repo}")
        if repo != "superpowers":
            raise skills.RepoNotFound(f"repo {owner}/{repo} tidak ditemukan (404)", "superpowers")
        return _tarball({
            "skills/brainstorming/SKILL.md": "---\nname: brainstorming\ndescription: Use first\n---\nAsk.",
            "skills/systematic-debugging/SKILL.md":
                "---\nname: systematic-debugging\ndescription: Use on bugs\n---\nSteps.",
        })

    monkeypatch.setattr(skills, "_download", download)
    # tonight: the model wrote its own imitation with skill_write. That tool is
    # gone; the only way to get a skill is installing the real one.
    script = Script(
        ("skill_install", {"source": "obra superpower"}),
        "Terpasang 2 skill dari obra/superpowers: brainstorming, systematic-debugging.",
    )
    scripted(script)
    reply = await agent.run_agent("install skill obra superpower", chat_id=CHAT)

    offered = {t.name for t in script.infos[0].function_tools}
    assert "skill_install" in offered
    assert not offered & {"skill_write", "learn", "recall_lessons"}
    names = [n for n, _ in skills.index()]
    assert "superpower" not in names
    assert {"brainstorming", "systematic-debugging"} <= set(names)
    assert tried == ["obra/superpower", "obra/superpowers"]
    assert "obra/superpowers" in world.asked[0]       # owner approves the exact source
    assert "dicocokkan dari 'obra superpower'" in script.tool_results(1)[-1].content
    assert reply.startswith("Terpasang 2 skill") and "Catatan" not in reply


async def test_installed_skills_keep_loading(world):
    """The 15 obra/superpowers skills already on the owner's machine are plain
    folders with SKILL.md; the rebuild must keep reading them as before."""
    for n in ("brainstorming", "writing-plans"):
        d = paths.SKILLS_DIR / n
        d.mkdir()
        (d / "SKILL.md").write_text(f"---\nname: {n}\ndescription: Use for {n}\n---\nBody")
        (d / ".source").write_text("github:obra/superpowers/skills/" + n)
    assert [n for n, _ in skills.index()] == ["brainstorming", "writing-plans"]
    ctx = agent._context(agent.Settings(validate=False))
    assert "brainstorming" in ctx and "writing-plans" in ctx


# ---- (2) wrong secret name + "mau cek?" ---------------------------------------

BAD_SECRET = ("Token GitHub belum terbaca. Jalankan tgagent secret GITHUB di mesin bot "
              "lalu restart. Mau saya cek konektornya?")


async def test_connector_question_is_checked_not_offered(world, scripted):
    mcp.add("github", "https://api.githubcopilot.com/mcp/", auth=True)
    script = Script(
        BAD_SECRET,
        ("mcp_list", {}),
        "Konektor github terdaftar, tapi tokennya belum ada di mesin. Jalankan di mesin bot: "
        "tgagent secret MCP_GITHUB_TOKEN, lalu /mcp test github.",
    )
    scripted(script)
    reply = await agent.run_agent("konektor github saya kok nggak jalan?", chat_id=CHAT)

    # the turn context already says which connectors exist and what is missing
    first = script.seen[0][-1].instructions
    assert "github [token BELUM dipasang (tgagent secret MCP_GITHUB_TOKEN)]" in first
    fb = script.feedback(1)
    assert "MCP_GITHUB_TOKEN" in fb and "cek sekarang" in fb
    assert "github: https://api.githubcopilot.com/mcp/" in script.tool_results(2)[-1].content
    assert "tgagent secret MCP_GITHUB_TOKEN" in reply and "Catatan" not in reply


async def test_stubborn_wrong_secret_is_corrected_in_the_reply(world, scripted):
    mcp.add("github", "https://api.githubcopilot.com/mcp/", auth=True)
    script = Script(BAD_SECRET, repeat_last=True)
    scripted(script)
    reply = await agent.run_agent("konektor github saya kok nggak jalan?")
    assert len(script.seen) == 1 + agent.MAX_VERIFY_RETRIES
    assert "tgagent secret MCP_GITHUB_TOKEN" in reply
    assert "secret GITHUB " not in reply


# ---- (3) "debug X": invented functions, zero edits, "Kedua bug diperbaiki" -------

INVENTED = ("Kedua bug diperbaiki: showOrder() salah menghitung total, placeOrder() tidak "
            "menunggu pembayaran, dan copy() menyalin dangkal.")


async def test_debug_request_finds_and_really_fixes_the_bug(world, scripted):
    script = Script(
        INVENTED,
        ("glob", {"pattern": "**/*.js"}),
        ("read_file", {"path": "shop/app.js"}),
        ("edit_file", {"path": "shop/app.js", "old": "let i = 1", "new": "let i = 0"}),
        ("read_file", {"path": "shop/app.js", "start": 3, "end": 3}),
        "showOrder/placeOrder tidak ada di workspace; yang ada total() di shop/app.js. "
        "Bug: loop mulai dari indeks 1 sehingga item pertama tidak dihitung. Sudah diperbaiki "
        "(i = 0) dan baris 3 sudah dibaca ulang.",
    )
    scripted(script)
    reply = await agent.run_agent("debug toko saya, total belanja salah", chat_id=CHAT)

    fb = script.feedback(1)
    assert "showOrder" in fb and "placeOrder" in fb and "tidak muncul" in fb
    assert "belum terjadi" in fb  # the fix claim was challenged too
    assert "let i = 0" in (world.root / "shop" / "app.js").read_text()
    audit = [json.loads(ln)["tool"] for ln in policy.AUDIT.read_text().splitlines()]
    assert "edit_file" in audit                   # the audit log now proves the edit
    assert "edit_file shop/app.js" in world.turn.steps
    assert reply.startswith("showOrder/placeOrder tidak ada") and "Catatan" not in reply


async def test_stubborn_invented_fix_is_never_sent_as_done(world, scripted):
    script = Script(INVENTED, repeat_last=True)
    scripted(script)
    reply = await agent.run_agent("debug toko saya", chat_id=CHAT)
    assert len(script.seen) == 1 + agent.MAX_VERIFY_RETRIES
    assert "baru usulan, belum diterapkan" in reply
    assert "tidak ditemukan di file yang dibaca" in reply
    assert APP_JS == (world.root / "shop" / "app.js").read_text()


# ---- (4) token in chat, "repo tidak ada" unchecked, silent timeout ---------------

async def test_never_asks_for_a_token_in_chat(world, scripted):
    script = Script(
        "Kirim token GitHub kamu di sini, nanti saya pasang.",
        "Token tidak lewat chat. Config MCP hanya lewat terminal: simpan token dengan "
        "tgagent secret MCP_GITHUB_TOKEN, edit ~/.tgagent/mcp.json, lalu restart service "
        "(di chat hanya /mcp list dan /mcp test github).",
    )
    scripted(script)
    reply = await agent.run_agent("akses repo private saya dong")
    assert "Jangan pernah meminta token" in script.feedback(1)
    assert reply.startswith("Token tidak lewat chat")


async def test_missing_repo_is_checked_before_concluding(world, scripted):
    script = Script(
        "Repo kasir-app tidak ada.",
        ("list_dir", {"path": "."}),
        "Di workspace tidak ada folder kasir-app (isinya hanya shop/). Kalau repo itu di "
        "GitHub, sebutkan owner-nya.",
    )
    scripted(script)
    reply = await agent.run_agent("debug kasir-app")
    assert "Cek dulu dengan tool" in script.feedback(1)
    assert script.tool_results(2)[-1].content == "shop/"
    assert "Catatan" not in reply


async def test_hang_reports_progress_instead_of_silence(world, scripted, monkeypatch):
    monkeypatch.setattr(agent, "AGENT_TIMEOUT_S", 0.5)
    monkeypatch.setattr(agent, "RETRY_TIMEOUT_S", 0.3)

    calls = {"n": 0}

    async def model(messages, info):
        calls["n"] += 1
        if calls["n"] == 1:
            return ModelResponse(parts=[ToolCallPart("list_dir", {"path": "shop"})])
        await asyncio.sleep(30)

    from pydantic_ai.models.function import FunctionModel
    monkeypatch.setattr(agent, "_agent", None)
    agent.build(model=FunctionModel(model))
    t0 = time.monotonic()
    reply = await agent.run_agent("audit semua file di shop", chat_id=CHAT)
    assert time.monotonic() - t0 < 3
    assert reply.startswith("Belum selesai") and "list_dir shop" in reply and "lanjut" in reply

    # the work done before the deadline is in the transcript, so "lanjut" continues it
    seen = []

    def next_turn(messages, info):
        seen.append(messages)
        return ModelResponse(parts=[TextPart("lanjut dari list_dir")])

    monkeypatch.setattr(agent, "_agent", None)
    agent.build(model=FunctionModel(next_turn))
    await agent.run_agent("lanjut", chat_id=CHAT)
    hist = [p for m in seen[0] for p in m.parts]
    assert any(isinstance(p, ToolCallPart) and p.tool_name == "list_dir" for p in hist)
    assert any(isinstance(p, ToolReturnPart) and p.content == "app.js" for p in hist)


# ---- (5) memory of what was actually done ---------------------------------------

async def test_next_turn_sees_previous_tool_calls_and_results(world, scripted):
    # a chat from before the rebuild: only text history in store.db
    store.add(CHAT, "user", "halo")
    store.add(CHAT, "assistant", "Halo, ada yang bisa dibantu?")
    turn1 = Script(("read_file", {"path": "shop/app.js"}), "Fungsi total() ada di shop/app.js.")
    scripted(turn1)
    await agent.run_agent("ada fungsi apa di shop/app.js?", chat_id=CHAT)
    users = [p.content for m in turn1.seen[0] for p in m.parts if isinstance(p, UserPromptPart)]
    assert users[0] == "halo"  # legacy text history is still used

    seen = []

    def turn2(messages, info):
        seen.append(messages)
        return ModelResponse(parts=[TextPart("Di baris 3, loop mulai dari 1.")])

    scripted(turn2)
    await agent.run_agent("baris berapa loop-nya?", chat_id=CHAT)
    parts = [p for m in seen[0] for p in m.parts]
    calls = [p for p in parts if isinstance(p, ToolCallPart)]
    results = [p for p in parts if isinstance(p, ToolReturnPart)]
    assert [c.tool_name for c in calls] == ["read_file"]
    assert "for (let i = 1" in results[0].content       # the real file content, not a summary
    assert all(m.instructions is None for m in seen[0][:-1] if isinstance(m, ModelRequest))
    assert not any(isinstance(p, RetryPromptPart) for p in parts)

    store.clear(CHAT)  # /reset wipes the transcript too
    assert store.turns(CHAT, 10) == []


async def test_old_database_gains_turns_table(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "old.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL,"
              " role TEXT NOT NULL, content TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP)")
    c.execute("INSERT INTO messages(chat_id, role, content) VALUES(1,'user','lama')")
    c.commit()
    c.close()
    monkeypatch.setattr(store, "DB", str(db))
    assert store.history(1) == [("user", "lama")]
    store.add_turn(1, "[]")
    assert store.turns(1, 5) == ["[]"] and store.history(1) == [("user", "lama")]


# ---- (5) "publish toko-online on GitHub Pages" (14 Dec) ---------------------
# audit.log: http_request GET/POST api.github.com/.../pages without a token ->
# 404 (private repo), then the bot told the owner to do it by hand in the UI.

REPO = "/repos/pmuhammadagus-byte/toko-online"
GH_TOKEN = "ghp_scenarioTOKEN_456"
HANDOFF = ("Tidak bisa dari sini. Silakan buka Settings > Pages di GitHub, pilih branch main, "
           "lalu klik Save secara manual.")
PAGES_URL = "https://pmuhammadagus-byte.github.io/toko-online/"


@pytest.fixture
def github(monkeypatch):
    """A private repo on an account whose plan has no Pages for private repos."""
    import httpx

    monkeypatch.setenv("MCP_GITHUB_TOKEN", f"{GH_TOKEN}")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("TGAGENT_ALLOW_PRIVATE_NET", "1")  # no DNS in tests
    gh = type("GH", (), {"private": True, "pages": False, "seen": []})()

    def handler(req):
        gh.seen.append((req.method, req.url.path, "authorization" in req.headers))
        authed = req.headers.get("authorization") == f"Bearer {GH_TOKEN}"
        if not authed and gh.private:
            return httpx.Response(404, json={"message": "Not Found"})
        if req.url.path == REPO and req.method == "PATCH":
            gh.private = json.loads(req.content).get("private", gh.private)
            return httpx.Response(200, json={"full_name": "pmuhammadagus-byte/toko-online",
                                             "private": gh.private})
        if req.url.path == REPO + "/pages" and req.method == "POST":
            if gh.private:
                return httpx.Response(422, json={
                    "message": "Your current plan does not support GitHub Pages for this "
                               "repository."})
            gh.pages = True
            return httpx.Response(201, json={"html_url": PAGES_URL, "status": None})
        if req.url.path == REPO + "/pages" and req.method == "GET":
            return httpx.Response(200 if gh.pages else 404,
                                  json={"html_url": PAGES_URL} if gh.pages else
                                  {"message": "Not Found"})
        return httpx.Response(404, json={"message": "Not Found"})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return gh


ENABLE = ("github_api", {"method": "POST", "path": REPO + "/pages",
                         "body": {"source": {"branch": "main", "path": "/"}}})


async def test_pages_request_is_done_not_handed_to_the_owner(world, scripted, github):
    script = Script(
        # tonight's two moves: an anonymous call, then manual steps for the owner
        ("http_request", {"url": "https://api.github.com" + REPO + "/pages", "method": "GET"}),
        HANDOFF,
        # pushed back: the authenticated call, GitHub's real answer, the way out
        ENABLE,
        ("github_api", {"method": "PATCH", "path": REPO, "body": {"private": False}}),
        ENABLE,
        f"GitHub Pages aktif: {PAGES_URL}\nGitHub awalnya menjawab 422: paket akun tidak "
        "mendukung Pages untuk repo private. Setelah kamu setujui lewat tombol, repo dijadikan "
        "public, lalu Pages diaktifkan dari branch main.",
    )
    scripted(script)
    reply = await agent.run_agent("publish repo toko-online ke github pages", chat_id=CHAT)

    pushback = script.feedback(2)
    assert "TANPA token" in pushback and "github_api" in pushback and "manual" in pushback
    first = script.tool_results(1)[-1].content
    assert first.startswith("ERROR: HTTP 404") and "github_api" in first
    refusal = script.tool_results(3)[-1].content
    assert "422" in refusal and "does not support GitHub Pages" in refusal
    assert "paket berbayar" in refusal

    assert len(world.asked) == 1 and "visibilitas" in world.asked[0]   # owner's tap
    assert not github.private and github.pages
    assert github.seen[0] == ("GET", REPO + "/pages", False)   # http_request: no token
    assert all(auth for _, _, auth in github.seen[1:])          # github_api: token
    assert reply.startswith("GitHub Pages aktif") and "Catatan" not in reply

    log = policy.AUDIT.read_text()
    rows = [json.loads(x) for x in log.splitlines()]
    assert [(r["tool"], r["outcome"]) for r in rows] == [
        ("http_request", "http 404"), ("github_api", "http 422"),
        ("github_api", "ok"), ("github_api", "ok")]
    everything = log + reply + json.dumps([str(m) for m in script.seen])
    assert GH_TOKEN not in everything


async def test_pages_owner_says_no_to_public(world, scripted, github):
    async def no(question):
        world.asked.append(question)
        return False

    world.turn.confirm = no
    script = Script(
        ENABLE,
        ("github_api", {"method": "PATCH", "path": REPO, "body": {"private": False}}),
        "Pages belum aktif. GitHub menjawab 422: paket akun tidak mendukung Pages untuk repo "
        "private. Kamu menolak menjadikan repo public, jadi tidak ada yang diubah. Pilihan: "
        "upgrade paket GitHub, atau setujui repo dijadikan public.",
    )
    scripted(script)
    reply = await agent.run_agent("publish repo toko-online ke github pages", chat_id=CHAT)
    assert "menolak" in script.tool_results(2)[-1].content
    assert github.private and not github.pages
    assert ("PATCH", REPO, True) not in github.seen
    assert reply.startswith("Pages belum aktif") and "Catatan" not in reply


async def test_stubborn_handoff_is_marked(world, scripted, github):
    script = Script(
        ("http_request", {"url": "https://api.github.com" + REPO + "/pages", "method": "GET"}),
        HANDOFF, repeat_last=True)
    scripted(script)
    reply = await agent.run_agent("publish repo toko-online ke github pages", chat_id=CHAT)
    assert reply.startswith("Tidak bisa dari sini")
    assert "dicek tanpa token GitHub" in reply and "belum dicoba lewat github_api" in reply
