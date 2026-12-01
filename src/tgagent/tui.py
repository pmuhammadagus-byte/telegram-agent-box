"""Splash TUI: agent name, editable settings, tool list. Saves to .env."""

import sys
from pathlib import Path

from tgagent import paths
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Input, Label, ListItem, ListView, Static

ENV = paths.ENV

FIELDS = [
    ("MODEL", "Model"),
    ("OPENAI_API_KEY", "OpenAI API key"),
    ("OPENAI_BASE_URL", "API base URL"),
    ("WEB_SEARCH", "Web search"),
    ("TELEGRAM_BOT_TOKEN", "Telegram token"),
    ("AUTH_CODE", "Auth code"),
    ("EXA_API_KEY", "Exa API key"),
    ("SANDBOX_ROOT", "Sandbox root"),
]

TOOLS = [
    ("read_file", "baca file (range baris)"),
    ("write_file", "tulis file"),
    ("edit_file", "replace presisi"),
    ("list_dir", "daftar direktori"),
    ("glob", "cari file"),
    ("grep", "cari isi file"),
    ("symbols", "daftar def/class"),
    ("bash", "jalankan perintah (sandbox)"),
    ("git_diff", "git status + diff stat"),
    ("run_pytest", "jalankan pytest"),
    ("web_fetch", "ambil URL"),
    ("web_search", "pencarian web (duckduckgo/exa)"),
    ("http_request", "HTTP GET/POST"),
    ("json_query", "baca JSON + dot-path"),
    ("code_stats", "LOC per file Python"),
    ("python_ast", "analisis AST (kelas/fungsi/import/call)"),
    ("python_check", "cek syntax Python"),
    ("python_callgraph", "relasi caller/callee + dead code"),
    ("python_complexity", "McCabe + nesting, flag hotspot"),
    ("python_imports", "import tak terpakai + nama tak terdefinisi"),
    ("science_research", "riset sains/teknik via LLM kedua"),
    ("learn", "simpan pelajaran"),
    ("recall_lessons", "baca pelajaran tersimpan"),
    ("add_tool", "tulis tool baru (self-growth)"),
    ("todo_read", "baca todo list per-chat"),
    ("todo_write", "simpan todo list per-chat"),
    ("git_commit", "commit lokal (tanpa push)"),
    ("regex_replace", "replace regex massal"),
    ("run_target", "jalankan satu file/target test"),
]


def load_env() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


FIELD_KEYS = {k for k, _ in FIELDS} | {
    "ALLOWED_USER_IDS", "AUTO_LEARN", "SCIENCE_RESEARCH", "FAST_MODE", "GITHUB_USER",
}


def save_env(values: dict[str, str], existing: dict[str, str]) -> None:
    # Preserve every known key — including settings without an editor field.
    # Dropping them on save silently reset FAST_MODE/AUTO_LEARN/etc. to defaults.
    filtered = {k: v for k, v in {**existing, **values}.items() if k in FIELD_KEYS and v}
    ENV.write_text("".join(f"{k}={v}\n" for k, v in filtered.items()))


class SettingsItem(ListItem):
    def __init__(self, key: str, label: str, value: str) -> None:
        super().__init__(Label(f"{label:<16} {value or '(belum diisi)'}"))
        self.key, self.label, self.value = key, label, value


class AgentApp(App):
    CSS = """
    Screen { background: $surface; }
    #title { text-align: center; color: $accent; text-style: bold; padding: 1 0; }
    #sub { text-align: center; color: $text-muted; padding-bottom: 1; }
    .hdr { color: $accent; text-style: bold; padding-top: 1; }
    #status { color: $success; padding-top: 1; }
    #editor { display: none; }
    ListView { height: auto; max-height: 12; }
    """
    BINDINGS = [
        Binding("q", "quit", "keluar"),
        Binding("s", "save", "simpan"),
        Binding("r", "run_bot", "jalankan bot"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.values = load_env()
        self.original = dict(self.values)
        self.run_requested = False

    def compose(self) -> ComposeResult:
        with Vertical():
            yield Static("T E L E G R A M   A G E N T", id="title")
            sandbox = self.values.get("SANDBOX_ROOT", str(Path.home() / "tgagent-workspace"))
            yield Static(f"engineering agent · {sandbox}", id="sub")
            yield Static("─── Settings ───", classes="hdr")
            yield ListView(
                *[SettingsItem(k, lbl, self.values.get(k, "")) for k, lbl in FIELDS],
                id="settings",
            )
            yield Static("─── Tools ───", classes="hdr")
            yield ListView(
                *[ListItem(Label(f"{n:<12} {d}")) for n, d in TOOLS], id="tools"
            )
            yield Input(placeholder="nilai baru, Enter simpan / Esc batal", id="editor")
            yield Static("", id="status")
            yield Footer()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "settings":
            return
        item = event.item
        if isinstance(item, SettingsItem):
            ed = self.query_one("#editor", Input)
            ed.value = item.value
            ed.display = True
            ed.focus()
            self._editing = item

    def on_input_submitted(self, event: Input.Submitted) -> None:
        item = getattr(self, "_editing", None)
        if item is None:
            return
        self.values[item.key] = event.value
        item.value = event.value
        item.query_one(Label).update(f"{item.label:<16} {event.value or '(belum diisi)'}")
        event.input.display = False
        self._editing = None
        self.query_one("#settings", ListView).focus()

    def action_save(self) -> None:
        save_env(self.values, self.original)
        self.original = dict(self.values)
        self.query_one("#status", Static).update("✓ tersimpan ke .env — restart untuk berlaku")

    def action_run_bot(self) -> None:
        self.query_one("#status", Static).update("menjalankan bot… (Ctrl+C untuk keluar)")
        self.run_requested = True
        self.exit()


def run_bot(values: dict[str, str]) -> None:
    """The bot reads os.environ, so push the saved values in before importing it."""
    import asyncio
    import os

    from tgagent.config import Settings

    os.environ.update({k: v for k, v in values.items() if v})
    try:
        Settings().check()
    except ValueError as e:
        raise SystemExit(f"konfigurasi belum lengkap: {e}")
    from tgagent.bot import main

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass


def main() -> None:
    if "--bot" in sys.argv:  # tgagent --bot: run the bot without the splash
        run_bot(load_env())
        return
    app = AgentApp()
    app.run()
    if app.run_requested:  # run bot AFTER Textual's event loop has closed
        run_bot(app.values)
