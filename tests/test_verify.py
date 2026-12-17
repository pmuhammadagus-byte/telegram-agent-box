"""The answer checker: each rule fires on tonight's failures and stays quiet
on honest replies (false positives cost a model round, so they matter too)."""

from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

from tgagent import verify
from tgagent.verify import Call


def kinds(reply, calls=(), **kw):
    return [p.kind for p in verify.check(reply, list(calls), **kw)]


def ok(name, output="ok", **args):
    return Call(name, args, not output.startswith("ERROR"), output)


def test_ledger_pairs_calls_with_results():
    msgs = [
        ModelResponse(
            parts=[
                ToolCallPart("edit_file", {"path": "a.py"}, tool_call_id="1"),
                ToolCallPart("grep", {"pattern": "x"}, tool_call_id="2"),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart("edit_file", "ERROR: `old` matched 0 times", tool_call_id="1"),
                ToolReturnPart("grep", "a.py:3:x", tool_call_id="2"),
            ]
        ),
    ]
    calls = verify.ledger(msgs)
    assert [(c.name, c.ok) for c in calls] == [("edit_file", False), ("grep", True)]
    assert verify.summary(calls) == "edit_file a.py (gagal), grep x"


def test_fix_claim_without_edit():
    assert kinds("Kedua bug diperbaiki.", [ok("read_file", path="a.js")]) == ["unverified_claim"]
    assert kinds("Sudah saya perbaiki di app.js.") == ["unverified_claim"]


def test_failed_edit_is_not_evidence():
    calls = [ok("edit_file", "ERROR: `old` matched 0 times", path="a.js")]
    p = verify.check("Bug sudah diperbaiki.", calls)
    assert p[0].kind == "unverified_claim" and "edit_file a.js (gagal)" in p[0].retry


def test_real_edit_or_mcp_write_is_evidence():
    assert kinds("Bug sudah diperbaiki.", [ok("edit_file", "edited a.js")]) == []
    assert kinds("Sudah diupdate.", [ok("github_create_or_update_file")]) == []
    assert (
        kinds("Sudah diperbaiki.", [ok("bash", "exit=0\n", command="sed -i 's/a/b/' x.py")]) == []
    )


def test_read_only_bash_is_not_evidence():
    calls = [ok("bash", "exit=0\nok", command="pytest -q 2>&1 | tail -5")]
    assert kinds("Sudah diperbaiki.", calls) == ["unverified_claim"]


def test_negated_claims_and_proposals_pass():
    assert kinds("Bug ini belum diperbaiki; usulan perbaikannya di bawah.") == []
    assert kinds("Tidak diperbaiki karena file tidak bisa ditulis.", [ok("list_dir")]) == []


def test_invented_functions_are_caught():
    reply = "Bug ada di showOrder() dan placeOrder(), juga copy() yang dangkal."
    assert "ungrounded_code" in kinds(reply, [ok("list_dir", "app.js\nindex.html")])


def test_functions_seen_in_files_pass():
    calls = [
        ok("read_file", "1\tfunction showOrder(o) {\n2\tfunction placeOrder() {", path="app.js")
    ]
    assert kinds("showOrder() lupa return, placeOrder() tidak await.", calls) == []
    # tool names and earlier tool output count as seen too
    assert (
        kinds("Saya panggil mcp_list() dan skill_install().", known="mcp_list skill_install") == []
    )


def test_offer_to_check_instead_of_checking():
    assert kinds("Konektor github mungkin belum jalan. Mau saya cek?") == ["offer_to_check"]
    assert kinds("Perlu saya periksa log-nya sekarang?") == ["offer_to_check"]
    assert kinds("Konektor github siap, 46 tool.", [ok("mcp_test")]) == []


def test_token_requests_in_chat():
    assert kinds("Kirim token GitHub kamu di sini ya.") == ["token_in_chat"]
    assert kinds("Tolong berikan PAT kamu supaya saya bisa akses.") == ["token_in_chat"]
    assert kinds("Jangan kirim token lewat chat.") == []
    assert kinds("Masukkan token di mesin: tgagent secret MCP_GITHUB_TOKEN") == []


def test_wrong_secret_name_is_fixed_exactly():
    p = verify.check("Jalankan tgagent secret GITHUB di mesin.", [], connectors=["github"])
    assert [x.kind for x in p] == ["wrong_secret_name"]
    assert "MCP_GITHUB_TOKEN" in p[0].retry
    assert (
        verify.patch("Jalankan tgagent secret GITHUB di mesin.", p)
        == "Jalankan tgagent secret MCP_GITHUB_TOKEN di mesin."
    )
    assert kinds("tgagent secret MCP_GITHUB_TOKEN lalu /mcp test github") == []
    assert kinds("tgagent secret OPENAI_API_KEY") == []


def test_missing_without_checking():
    assert kinds("Repo telegram-bot itu tidak ada.") == ["unchecked_missing"]
    assert (
        kinds(
            "Repo telegram-bot tidak ditemukan (404).",
            [ok("web_fetch", "404", url="https://api.github.com/repos/x/y")],
        )
        == []
    )
    assert kinds("Tidak ada masalah di konfigurasi.") == []


def test_skill_written_instead_of_installed():
    calls = [ok("write_file", "wrote 40 chars", path="skills/superpower/SKILL.md", content="x")]
    assert "faked_skill" in kinds(
        "Skill superpower siap.", calls, prompt="install skill obra superpower"
    )
    sh = [
        ok(
            "bash",
            "",
            command="mkdir -p ~/.tgagent/skills/superpower && echo x > ~/.tgagent/skills/superpower/SKILL.md",
        )
    ]
    assert "faked_skill" in kinds(
        "Skill superpower siap.", sh, prompt="pasang skill obra superpower"
    )
    # skill_install dari chat selalu ditolak sekarang; tiruan tetap ditandai
    real = calls + [ok("skill_install", "DITOLAK: Pasang/hapus skill hanya lewat terminal")]
    assert "faked_skill" in kinds(
        "Terpasang dari obra/superpowers.", real, prompt="install skill obra superpower"
    )
    # ordinary code edits during an install request are not imitations
    code = [ok("write_file", "wrote", path="shop/app.js", content="x")]
    assert "faked_skill" not in kinds(
        "app.js diubah.", code, prompt="install skill obra superpower"
    )
    assert verify.install_request("pasang skill obra/superpowers")
    assert not verify.install_request("tulis skill untuk deploy kita")


def test_patch_adds_each_note_once():
    p = verify.check("Kedua bug diperbaiki.", []) * 2
    out = verify.patch("Kedua bug diperbaiki.", p)
    assert out.count("belum diterapkan") == 1


def test_assistant_state_claims_accept_their_own_tools():
    assert (
        kinds("Routine sudah ditambahkan: tiap hari 07:00.", [ok("routine_add", "scheduled #3")])
        == []
    )
    assert kinds("Memori #2 sudah saya hapus.", [ok("forget", "deleted")]) == []
    # but a code fix is never proven by remembering something
    assert kinds("Bug sudah diperbaiki.", [ok("remember", "saved")]) == ["unverified_claim"]


def test_new_code_the_user_asked_for_is_not_ungrounded():
    reply = (
        "Contoh scraper: soup = BeautifulSoup(html), lalu soup.find_all('a') "
        "dan simpan dengan writer.writerow(row)."
    )
    assert kinds(reply, prompt="buatkan script scraping link") == []
    labelled = "Usulan: bug di total() bisa ditangani dengan validateItems() dan safeSum()."
    assert kinds(labelled) == []


# ---- doing instead of handing off (14 Dec: GitHub Pages) -------------------

PAGES = "https://api.github.com/repos/o/toko-online/pages"


def test_anonymous_github_404_is_not_the_answer():
    calls = [ok("http_request", "ERROR: HTTP 404 Not Found\nstatus=404\n{}", url=PAGES)]
    k = kinds("Repo toko-online tidak ditemukan.", calls, prompt="aktifkan pages toko-online")
    assert "unauthenticated_github" in k
    done = calls + [
        ok("github_api", "status=200 OK\n{}", method="GET", path="/repos/o/toko-online")
    ]
    assert "unauthenticated_github" not in kinds("Repo ada, private.", done)


def test_manual_steps_for_the_owner_are_pushed_back():
    reply = "Silakan buka Settings > Pages di GitHub lalu klik Save."
    assert "manual_handoff" in kinds(reply, prompt="publish repo toko-online ke github pages")
    # the owner asked HOW: explaining steps is the answer
    assert kinds(reply, prompt="gimana cara aktifkan github pages?") == []
    # tried with github_api and GitHub refused: explaining is honest
    tried = [
        ok(
            "github_api",
            "ERROR: GitHub menjawab 422 Unprocessable Entity.\nstatus=422",
            method="POST",
            path="/repos/o/r/pages",
        )
    ]
    assert "manual_handoff" not in kinds(
        "GitHub menjawab 422; buka Settings > Billing untuk upgrade.",
        tried,
        prompt="publish ke pages",
    )


def test_vague_cant_needs_the_real_status():
    failed = [
        ok(
            "github_api",
            "ERROR: GitHub menjawab 403 Forbidden.\nstatus=403",
            method="GET",
            path="/repos/o/r/hooks",
        )
    ]
    assert "vague_failure" in kinds("Maaf, tidak bisa dari sini.", failed)
    assert "vague_failure" not in kinds(
        "GitHub menjawab 403: token tidak punya izin webhooks=read.", failed
    )
    assert "cant_untried" in kinds("Itu tidak bisa dilakukan dari sini.")


def test_github_api_write_counts_as_a_change():
    calls = [ok("github_api", "status=200 OK\n{}", method="PATCH", path="/repos/o/r")]
    assert kinds("Deskripsi repo sudah diubah.", calls) == []
    reads = [ok("github_api", "status=200 OK\n{}", method="GET", path="/repos/o/r")]
    assert kinds("Deskripsi repo sudah diubah.", reads) == ["unverified_claim"]
