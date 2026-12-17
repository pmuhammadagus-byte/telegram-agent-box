"""TUI: big gradient banner, status overview, editable settings, tool catalog, MCP.

Everything is Textual + stdlib. Secrets are masked in the display but stored
verbatim on save. Saving preserves every known key so nothing silently resets.
"""

import contextlib
import os
import sys
from pathlib import Path
from typing import ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Footer,
    Input,
    Label,
    ListItem,
    ListView,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)

from tgagent import paths

ENV = paths.ENV

# Keys rendered masked; the real value stays in .env.
SECRET_KEYS = {
    "OPENAI_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "AUTH_CODE",
    "EXA_API_KEY",
    "ANTHROPIC_API_KEY",
}

# (env_key, label) per settings section.
FIELDS = [
    ("Bot Telegram", [("TELEGRAM_BOT_TOKEN", "Bot token (BotFather)")]),
    (
        "Model / LLM",
        [
            ("MODEL", "Model (provider:model)"),
            ("OPENAI_API_KEY", "OpenAI key"),
            ("ANTHROPIC_API_KEY", "Anthropic key"),
            ("OPENAI_BASE_URL", "Base URL (OpenAI-compatible)"),
        ],
    ),
    (
        "Web search",
        [("WEB_SEARCH", "duckduckgo | exa"), ("EXA_API_KEY", "Exa key (bila WEB_SEARCH=exa)")],
    ),
    (
        "Sandbox & akses",
        [
            ("SANDBOX_ROOT", "Folder kerja (sandbox)"),
            ("AUTH_CODE", "Kode akses"),
            ("ALLOWED_USER_IDS", "ID Telegram diizinkan (koma)"),
            ("TIMEZONE", "Zona waktu routine"),
        ],
    ),
]


# (name, blurb) per tool section. GENERATED from the live tool registry so the
# catalog can never drift from what the agent can actually call. Static tools
# come from tools.ALL; user-authored tools come from load_dynamic_tools().
def _build_tools() -> list[tuple[str, list[tuple[str, str]]]]:
    from tgagent import tools

    # Priority order for known tools; anything unlisted lands in "Lainnya".
    groups: list[tuple[str, list[str]]] = [
        (
            "File & shell",
            [
                "read_file",
                "write_file",
                "edit_file",
                "list_dir",
                "glob",
                "grep",
                "symbols",
                "bash",
                "run_target",
            ],
        ),
        ("Git & testing", ["git_diff", "git_commit", "run_pytest"]),
        (
            "Web & data",
            ["web_fetch", "web_search", "http_request", "github_api", "json_query", "code_stats"],
        ),
        (
            "Analisis Python (AST)",
            [
                "python_ast",
                "python_check",
                "python_callgraph",
                "python_complexity",
                "python_imports",
                "python_security",
            ],
        ),
        (
            "Metakognisi & pertumbuhan",
            ["science_research", "add_tool", "todo_read", "todo_write", "regex_replace"],
        ),
        (
            "Asisten: memori, skill, routine",
            [
                "remember",
                "forget",
                "list_memories",
                "skill_list",
                "skill_read",
                "skill_install",
                "routine_add",
                "routine_list",
                "routine_delete",
                "send_update",
            ],
        ),
        (
            "Coworker: file, tombol, sub-agent, MCP",
            [
                "send_file",
                "ask_choice",
                "view_image",
                "read_document",
                "delegate",
                "browser_screenshot",
                "mcp_list",
                "mcp_test",
                "mcp_remove",
            ],
        ),
    ]
    reg: dict[str, str] = {}
    for f in list(tools.ALL) + list(tools.load_dynamic_tools()):
        name = getattr(f, "name", None) or getattr(f, "__name__", None)
        if not name:
            continue
        desc = getattr(f, "description", None) or (f.__doc__ or "").strip().split("\n")[0]
        reg[name] = desc or name
    # web_search comes from tgagent.search (the DuckDuckGo tool), not tools.ALL.
    reg.setdefault("web_search", "pencarian web (duckduckgo/exa)")
    known = {n for _, ns in groups for n in ns}
    extra = sorted(n for n in reg if n not in known)
    if extra:
        groups.append(("Lainnya (tool dinamis)", extra))
    out = []
    for title, names in groups:
        items = [(n, reg[n]) for n in names if n in reg]
        if items:
            out.append((title, items))
    return out


TOOLS = _build_tools()

FLAT_FIELDS = [(k, lbl) for _, items in FIELDS for k, lbl in items]


def load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


FIELD_KEYS = {k for k, _ in FLAT_FIELDS} | {
    "ALLOWED_USER_IDS",
    "TIMEZONE",
    "AUTO_LEARN",
    "SCIENCE_RESEARCH",
    "FAST_MODE",
    "GITHUB_USER",
    "ANTHROPIC_API_KEY",
    # MCP tokens are edited in .env by hand; a TUI/wizard save must keep them.
    "GITHUB_MCP_TOKEN",
    "CLOUDFLARE_MCP_TOKEN",
    "SUPABASE_MCP_TOKEN",
    "SUPABASE_PROJECT_REF",
    "NETLIFY_MCP_TOKEN",
}


def save_env(values: dict[str, str], existing: dict[str, str]) -> None:
    # MCP_<NAME>_TOKEN keys are edited in .env by hand; keep them too.
    filtered = {
        k: v
        for k, v in {**existing, **values}.items()
        if (k in FIELD_KEYS or (k.startswith("MCP_") and k.endswith("_TOKEN"))) and v
    }
    write_private(ENV, "".join(f"{k}={v}\n" for k, v in filtered.items()))


def write_private(path: Path, text: str) -> None:
    """.env holds every secret the bot has: write it owner-only and atomically.

    A plain write_text left it at the umask default (0644), so any other local
    user could read the bot token and API keys, and a crash mid-write could
    truncate the file and lose them.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    with contextlib.suppress(OSError):
        path.chmod(0o600)


def _mask(value: str) -> str:
    if not value:
        return "(belum diisi)"
    return "•" * min(len(value), 12)


# ---- UI ---------------------------------------------------------------------
# Block font for the big header (5 rows). Only the letters the banner needs.
_FONT = {
    "A": ["▄███▄", "█   █", "█████", "█   █", "█   █"],
    "B": ["████▄", "█   █", "████▄", "█   █", "████▀"],
    "E": ["█████", "█    ", "████ ", "█    ", "█████"],
    "G": ["▄███▄", "█    ", "█  ██", "█   █", "▀███▀"],
    "N": ["█   █", "██  █", "█ █ █", "█  ██", "█   █"],
    "O": ["▄███▄", "█   █", "█   █", "█   █", "▀███▀"],
    "T": ["█████", "  █  ", "  █  ", "  █  ", "  █  "],
    "X": ["█   █", "▀▄ ▄▀", "  █  ", "▄▀ ▀▄", "█   █"],
    " ": ["  ", "  ", "  ", "  ", "  "],
}
# Teal -> blue -> violet, one colour per column band.
_GRADIENT = ["#5eead4", "#45d6d8", "#38bdf8", "#4f9cf9", "#6d83f2", "#8b6cf0", "#a78bfa"]
BANNER_TEXT = "TG AGENT"


def big_text(text: str = BANNER_TEXT) -> list[str]:
    """Render `text` in the 5-row block font (unknown letters become blanks)."""
    rows = ["", "", "", "", ""]
    for ch in text.upper():
        glyph = _FONT.get(ch, _FONT[" "])
        for i in range(5):
            rows[i] += glyph[i] + " "
    return [r.rstrip() for r in rows]


def banner_markup(text: str = BANNER_TEXT):
    """Big banner as a Rich Text with a left-to-right colour gradient."""
    from rich.text import Text

    rows = big_text(text)
    width = max(len(r) for r in rows)
    out = Text()
    for n, row in enumerate(rows):
        for x, ch in enumerate(row):
            colour = _GRADIENT[min(x * len(_GRADIENT) // max(width, 1), len(_GRADIENT) - 1)]
            out.append(ch, style=f"bold {colour}")
        if n < len(rows) - 1:
            out.append("\n")
    return out


def _version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("telegram-agent-box")
    except PackageNotFoundError:
        return "dev"


def config_checks(values: dict[str, str]) -> list[tuple[bool, str, str]]:
    """(ok, label, detail) rows for the overview: what blocks the bot from starting."""
    has_llm = bool(values.get("OPENAI_API_KEY") or values.get("ANTHROPIC_API_KEY"))
    access = values.get("ALLOWED_USER_IDS") or values.get("AUTH_CODE")
    search = values.get("WEB_SEARCH", "duckduckgo")
    return [
        (
            bool(values.get("TELEGRAM_BOT_TOKEN")),
            "Bot token",
            "terisi" if values.get("TELEGRAM_BOT_TOKEN") else "isi dari @BotFather",
        ),
        (
            has_llm,
            "API key LLM",
            values.get("MODEL", "openai:gpt-4o") if has_llm else "isi OpenAI atau Anthropic key",
        ),
        (
            bool(access),
            "Akses dibatasi",
            "ID / kode akses terisi" if access else "kosong: pengirim pertama jadi pemilik",
        ),
        (search != "exa" or bool(values.get("EXA_API_KEY")), "Web search", search),
    ]


def _mcp_rows() -> list[tuple[str, str]]:
    try:
        from tgagent import mcp

        out = []
        for name, entry in mcp.servers().items():
            target = mcp._mask_url(str(entry.get("url") or f"command: {entry.get('command')}"))
            out.append(
                (name, target + ("  · token" if entry.get("headers") or entry.get("env") else ""))
            )
        return out
    except Exception as exc:  # noqa: BLE001 - tampilkan, jangan sembunyikan config rusak
        return [("mcp.json", f"ERROR: {str(exc)[:80]}")]


def _skill_count() -> int:
    try:
        return sum(1 for p in paths.SKILLS_DIR.glob("*/SKILL.md"))
    except OSError:
        return 0


class SettingsItem(ListItem):
    def __init__(self, key: str, label: str, value: str) -> None:
        super().__init__(Label(self.render_row(key, label, value)))
        self.key, self.label, self.value = key, label, value

    @staticmethod
    def render_row(key: str, label: str, value: str) -> str:
        shown = _mask(value) if key in SECRET_KEYS else (value or "(belum diisi)")
        return f"{label:<32} {shown}"


class GroupItem(ListItem):
    """Non-editable section header inside a list."""

    def __init__(self, text: str) -> None:
        super().__init__(Static(text.upper(), classes="ghdr"), classes="group", disabled=True)


def _group_header(text: str) -> Static:
    return Static(text.upper(), classes="ghdr")


class AgentApp(App):
    TITLE = "telegram-agent-box"
    # The hidden editor must never take keys typed for the shortcuts.
    AUTO_FOCUS = "Tabs"
    CSS = """
    Screen { background: #0a0e1a; color: #d5dbe6; }
    #header { height: 8; padding: 1 3 1 3; background: #0a0e1a; }
    #banner { width: auto; height: 6; }
    #meta { width: 1fr; height: 6; padding: 0 0 0 4; content-align: left middle; }
    #tagline { color: #8b94ab; padding: 0 3 1 3; height: 2; }
    TabbedContent { height: 1fr; margin: 0 2; }
    Tabs { background: #0a0e1a; }
    Tab { color: #8b94ab; padding: 0 2; }
    Tab.-active { color: #5eead4; text-style: bold; }
    Underline > .underline--bar { color: #5eead4; background: #1e2638; }
    TabPane { padding: 1 1 0 1; }
    .card {
        border: round #26304a; background: #0f1527;
        padding: 0 2; margin: 0 1 1 0; height: auto; width: 1fr;
    }
    .card-title { color: #8b94ab; text-style: bold; }
    .big-num { color: #e8edf7; text-style: bold; }
    #cards { height: auto; }
    #checks { height: auto; }
    .ghdr { color: #5eead4; text-style: bold; padding: 1 0 0 0; }
    ListView { background: #0a0e1a; height: 1fr; scrollbar-size-vertical: 1; }
    ListItem { padding: 0 1; background: #0a0e1a; }
    ListItem.group { padding: 0; }
    ListItem:hover { background: #121a2e; }
    ListView:focus > ListItem.-highlight { background: #1b2b4a; color: #eaf2ff; }
    #editor { display: none; margin: 0 3; border: tall #5eead4; }
    #status { color: #5eead4; padding: 0 3; height: 1; }
    #chat-log { height: 1fr; background: #0f1527; border: round #26304a; padding: 0 1; }
    #chat-input { border: tall #26304a; }
    #chat-input:focus { border: tall #5eead4; }
    Footer { background: #0f1527; }
    """
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("q", "quit", "Keluar"),
        Binding("s", "save", "Simpan"),
        Binding("r", "run_bot", "Jalankan bot"),
        Binding("1", "tab('overview')", "Ringkasan", show=False),
        Binding("2", "tab('settings')", "Pengaturan", show=False),
        Binding("3", "tab('tools')", "Tools", show=False),
        Binding("4", "tab('mcp')", "MCP", show=False),
        Binding("5", "tab('chat')", "Chat", show=False),
        Binding("c", "tab('chat')", "Chat"),
        Binding("x", "stop_bot", "Stop bot", show=False),
        Binding("escape", "cancel_edit", "Batal edit", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.values = load_env()
        self.original = dict(self.values)
        self.run_requested = False
        self._editing = None
        self._chat_busy = False
        self._hello_done = False

    # -- layout --
    def _meta_text(self):
        from rich.text import Text

        checks = config_checks(self.values)
        ready = all(ok for ok, *_ in checks[:2])
        t = Text()
        t.append(f"v{_version()}\n", style="bold #e8edf7")
        t.append(
            "● siap jalan\n" if ready else "● konfigurasi belum lengkap\n",
            style="bold #4ade80" if ready else "bold #fbbf24",
        )
        t.append(f"model    {self.values.get('MODEL', 'openai:gpt-4o')}\n", style="#aeb8cc")
        sandbox = self.values.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace"))
        t.append(f"sandbox  {sandbox}\n", style="#aeb8cc")
        t.append(f"mcp      {len(_mcp_rows())} konektor\n", style="#aeb8cc")
        running, detail = _bot_status()
        t.append(f"bot      {detail}", style="#4ade80" if running else "#fbbf24")
        return t

    def compose(self) -> ComposeResult:
        n_tools = sum(len(v) for _, v in TOOLS)
        with Horizontal(id="header"):
            yield Static(banner_markup(), id="banner")
            yield Static(self._meta_text(), id="meta")
        yield Static(
            "Asisten AI di Telegram: memori, skill, routine, file, dan konektor MCP.", id="tagline"
        )
        with TabbedContent(initial="overview"):
            with TabPane("1 Ringkasan", id="overview"):
                with Horizontal(id="cards"):
                    for title, num, sub in [
                        ("TOOLS", str(n_tools), "bawaan + dinamis"),
                        ("MCP", str(len(_mcp_rows())), "konektor"),
                        ("SKILL", str(_skill_count()), "terpasang"),
                    ]:
                        with Vertical(classes="card"):
                            yield Static(title, classes="card-title")
                            yield Static(num, classes="big-num")
                            yield Static(sub, classes="card-title")
                yield _group_header("Cek konfigurasi")
                yield Static(self._checks_text(), id="checks")
                yield _group_header("Mulai")
                yield Static(
                    "2 buka Pengaturan, Enter untuk edit, s simpan, r jalankan bot di background.\n"
                    "5 (atau c) Chat: ngobrol langsung dengan agent di terminal ini.\n"
                    "Bot diam di Telegram? Keluar (q) lalu jalankan: tgagent doctor",
                    classes="card-title",
                )
            with TabPane("2 Pengaturan", id="settings"):
                items: list[ListItem] = []
                for section, fields in FIELDS:
                    items.append(GroupItem(section))
                    items += [SettingsItem(k, lbl, self.values.get(k, "")) for k, lbl in fields]
                yield ListView(*items, id="settings-list")
            with TabPane(f"3 Tools ({n_tools})", id="tools"):
                titems: list[ListItem] = []
                for title, tools in TOOLS:
                    titems.append(GroupItem(f"{title}  ·  {len(tools)}"))
                    for n, d in tools:
                        titems.append(ListItem(Label(f"{n:<24} {d[:90]}")))
                yield ListView(*titems, id="tools-list")
            with TabPane("4 MCP", id="mcp"):
                rows = _mcp_rows()
                mitems: list[ListItem] = [GroupItem("Konektor terpasang")]
                mitems += [ListItem(Label(f"{n:<16} {t}")) for n, t in rows] or [
                    ListItem(Label("(belum ada konektor)"))
                ]
                mitems.append(GroupItem("Config hanya lewat terminal"))
                for line in [
                    "edit ~/.tgagent/mcp.json (mcpServers)",
                    "tgagent secret MCP_<NAMA>_TOKEN",
                    "restart service · chat: /mcp list, /mcp test <nama>",
                ]:
                    mitems.append(ListItem(Label(line)))
                yield ListView(*mitems, id="mcp-list")
            with TabPane("5 Chat", id="chat"):
                yield RichLog(id="chat-log", wrap=True, markup=False, highlight=False)
                yield Input(
                    placeholder="Ketik pesan untuk agent, Enter kirim (Esc kembali ke menu)",
                    id="chat-input",
                )
        yield Input(placeholder="nilai baru, Enter simpan / Esc batal", id="editor", disabled=True)
        yield Static("", id="status")
        yield Footer()

    def _checks_text(self):
        from rich.text import Text

        t = Text()
        for ok, label, detail in config_checks(self.values):
            t.append(" ✓ " if ok else " ✗ ", style="bold #4ade80" if ok else "bold #f87171")
            t.append(f"{label:<18}", style="#e8edf7")
            t.append(f"{detail}\n", style="#8b94ab")
        return t

    def _refresh_summary(self) -> None:
        self.query_one("#meta", Static).update(self._meta_text())
        self.query_one("#checks", Static).update(self._checks_text())

    # -- actions --
    def _typing(self) -> bool:
        """True while any text box has focus: letters then belong to it, not shortcuts."""
        return isinstance(self.focused, Input)

    def action_tab(self, tab: str) -> None:
        if self._typing():
            return
        self.query_one(TabbedContent).active = tab
        if tab == "chat":
            self._chat_hello()
            self.query_one("#chat-input", Input).focus()

    def _chat_hello(self) -> None:
        if self._hello_done:
            return
        self._hello_done = True
        log = self.query_one("#chat-log", RichLog)
        if True:
            log.write("Agent siap. Sama dengan bot Telegram-mu: memori, skill, tools, MCP.")
            log.write("Esc untuk kembali ke shortcut, /reset untuk hapus riwayat chat ini.")

    def on_tabbed_content_tab_activated(self, event) -> None:
        if getattr(event.pane, "id", "") == "chat":
            self._chat_hello()

    async def _chat_send(self, text: str) -> None:
        log = self.query_one("#chat-log", RichLog)
        if text.strip() == "/reset":
            from tgagent import store

            store.clear(TUI_CHAT_ID) if hasattr(store, "clear") else None
            log.clear()
            log.write("Riwayat chat TUI dihapus.")
            return
        from rich.text import Text

        log.write(Text(f"kamu  {text}", style="bold #5eead4"))
        problem = _chat_config_problem(self.values)
        if problem:
            log.write(f"! {problem}")
            return
        self._chat_busy = True
        self.query_one("#status", Static).update("agent sedang berpikir…")
        try:
            reply = await chat_once(text, log.write)
        finally:
            self._chat_busy = False
            self.query_one("#status", Static).update("")
        log.write(Text(f"agent {reply}", style="#e8edf7"))
        log.write("")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        if not isinstance(item, SettingsItem):
            return
        ed = self.query_one("#editor", Input)
        ed.value = item.value
        ed.password = item.key in SECRET_KEYS
        ed.placeholder = f"{item.label}: Enter simpan / Esc batal"
        ed.disabled = False
        ed.display = True
        ed.focus()
        self._editing = item

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "chat-input":
            text = event.value.strip()
            event.input.value = ""
            if text and not self._chat_busy:
                self.run_worker(self._chat_send(text), exclusive=True)
            return
        item = self._editing
        if item is None:
            return
        self.values[item.key] = event.value
        item.value = event.value
        item.query_one(Label).update(SettingsItem.render_row(item.key, item.label, event.value))
        event.input.display = False
        event.input.disabled = True
        self._editing = None
        self.query_one("#status", Static).update("diubah, tekan s untuk simpan")
        self._refresh_summary()
        self.query_one("#settings-list", ListView).focus()

    def action_cancel_edit(self) -> None:
        if self.focused is not None and self.focused.id == "chat-input":
            self.query_one(TabbedContent).query_one("Tabs").focus()
            return
        ed = self.query_one("#editor", Input)
        if ed.display:
            ed.display = False
            ed.disabled = True
            self._editing = None
            self.query_one("#status", Static).update("")
            self.query_one("#settings-list", ListView).focus()

    def action_save(self) -> None:
        if self._typing():
            return
        save_env(self.values, self.original)
        self.original = dict(self.values)
        self.query_one("#status", Static).update("✓ tersimpan ke .env, restart bot agar berlaku")

    def action_run_bot(self) -> None:
        """Start the Telegram bot in the background; the TUI stays open."""
        if self._typing():
            return
        problem = _chat_config_problem(self.values)
        if problem:
            self.query_one("#status", Static).update(f"belum bisa jalan: {problem}")
            return
        if self.values != self.original:
            save_env(self.values, self.original)
            self.original = dict(self.values)
        from tgagent import doctor

        try:
            msg = doctor.start_background()
        except Exception as e:  # noqa: BLE001 - tergantung mesin; galat apa pun ditampilkan  # pragma: no cover
            msg = f"gagal menjalankan bot: {e}"
        self.query_one("#status", Static).update(msg)
        self.set_timer(2, self._refresh_summary)

    def action_stop_bot(self) -> None:
        if self._typing():
            return
        from tgagent import doctor

        self.query_one("#status", Static).update(doctor.stop_background())
        self.set_timer(1, self._refresh_summary)

    def action_quit(self) -> None:
        if self._typing():
            return
        self.exit()


TUI_CHAT_ID = 0  # Telegram chat ids are never 0, so the TUI keeps its own history.


def _bot_status() -> tuple[bool, str]:
    try:
        from tgagent import doctor

        return doctor.bot_status()
    except Exception:  # noqa: BLE001 - bot_status tidak boleh menjatuhkan TUI
        return False, "status tidak diketahui"


def _chat_config_problem(values: dict[str, str]) -> str:
    """'' when the agent can answer, else what to fill in."""
    if not (values.get("OPENAI_API_KEY") or values.get("ANTHROPIC_API_KEY")):
        return "isi OpenAI/Anthropic key di tab 2 Pengaturan (atau tgagent setup)"
    if not values.get("TELEGRAM_BOT_TOKEN"):
        return "isi bot token di tab 2 Pengaturan (atau tgagent setup)"
    return ""


async def chat_once(text: str, show=print, values: dict[str, str] | None = None) -> str:
    """One agent turn from the terminal, with the same tools and memory as Telegram."""
    import os

    from tgagent import runtime, store
    from tgagent.agent import run_agent

    os.environ.update({k: v for k, v in (values or load_env()).items() if v})

    async def send(msg: str) -> None:
        show(f"agent: {msg}")

    async def send_file(path: str, caption: str = "") -> None:
        show(f"agent [file]: {path} {caption}".rstrip())

    async def send_choices(question: str, options: list[str]) -> None:
        show(f"agent: {question}  pilihan: " + " | ".join(options))

    history = store.history(TUI_CHAT_ID)
    store.add(TUI_CHAT_ID, "user", text)
    token = runtime.current.set(
        runtime.Turn(TUI_CHAT_ID, TUI_CHAT_ID, send, send_file=send_file, send_choices=send_choices)
    )
    try:
        reply = await run_agent(text, history)
    finally:
        runtime.current.reset(token)
    store.add(TUI_CHAT_ID, "assistant", reply)
    return reply


def main_chat() -> None:
    """`tgagent chat`: plain line-by-line chat, for phones and small terminals."""
    import asyncio

    problem = _chat_config_problem(load_env())
    if problem:
        raise SystemExit(problem)
    print("Chat dengan agent. Ketik 'keluar' untuk selesai.")
    while True:
        try:
            text = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if text.lower() in ("keluar", "exit", "quit"):
            return
        if text:
            print("agent:", asyncio.run(chat_once(text)))


def run_bot(values: dict[str, str]) -> None:
    import asyncio
    import os

    from tgagent.config import Settings

    os.environ.update({k: v for k, v in values.items() if v})
    try:
        Settings().check()
    except ValueError as e:
        raise SystemExit(f"konfigurasi belum lengkap: {e}") from None
    from tgagent import doctor
    from tgagent.bot import main

    doctor.write_pid()
    try:
        code = asyncio.run(main())
    except KeyboardInterrupt:
        return
    if code:
        # The poller/webhook died on its own: exit non-zero so systemd
        # (Restart=on-failure) starts the bot again instead of leaving a
        # process that looks alive but answers nothing.
        raise SystemExit(code)


def main() -> None:
    from tgagent import paths

    paths.ensure_home()
    if len(sys.argv) > 1 and sys.argv[1] == "setup":
        from tgagent.setup_wizard import main_setup

        main_setup()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "service":
        from tgagent.setup_wizard import main_service

        main_service()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "doctor":
        from tgagent.doctor import main_doctor

        main_doctor()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "restart":
        from tgagent.doctor import restart_bot

        print(restart_bot())
        return
    if len(sys.argv) > 1 and sys.argv[1] == "skill":
        from tgagent import skills

        sys.exit(skills.cli(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "secret":
        from tgagent.doctor import set_secret

        sys.exit(set_secret(sys.argv[2] if len(sys.argv) > 2 else ""))
    if len(sys.argv) > 1 and sys.argv[1] == "webhook":
        from tgagent.webhook import setup_webhook

        sys.exit(setup_webhook(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == "chat":
        main_chat()
        return
    if "--bot" in sys.argv:
        run_bot(load_env())
        return
    app = AgentApp()
    app.run()
    if app.run_requested:
        run_bot(app.values)
