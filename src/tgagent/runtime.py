"""Who the agent is working for right now.

The bot sets `current` before each agent run (a chat message or a routine), so
tools such as remember() or send_update() know the chat and user without the
LLM passing ids around. asyncio tasks copy context, so tool calls see it too.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class Turn:
    chat_id: int
    user_id: int
    send: Callable[[str], Awaitable[None]] | None = None
    updates_sent: int = 0
    # send_file(path, caption): photo for images, document for anything else.
    send_file: Callable[[str, str], Awaitable[None]] | None = None
    # send_choices(question, options): message with one button per option; a
    # tap comes back to the bot as if the user had typed that option.
    send_choices: Callable[[str, list[str]], Awaitable[None]] | None = None
    files_sent: int = 0
    depth: int = 0  # >0 inside a delegate() sub-agent
    # confirm(question): yes/no approval from the chat owner via inline buttons.
    # Only wired for live bot chats; TUI/CLI/routines leave it None. Used for
    # actions that execute owner-authored code, e.g. add_tool.
    confirm: Callable[[str], Awaitable[bool]] | None = None
    # The user's message for this turn (set by agent.run_agent); tools use it
    # to check actions against the request (e.g. skill_install needs one).
    request: str = ""
    # Apa yang sedang dikerjakan, sebagai kalimat Indonesia (mis. "membaca
    # file app.js"): dipakai catatan progres dan pesan timeout, dan memang
    # TIDAK boleh memuat nama tool - lihat tgagent.humanize.
    steps: list[str] = field(default_factory=list)
    # Hitungan panggilan tool giliran ini, kunci = nama+argumen (fingerprint):
    # dipakai tgagent.loopguard untuk menghentikan pengulangan yang sama.
    tool_calls: dict[str, int] = field(default_factory=dict)
    # True hanya untuk pemilik bot. Pengguna yang masuk lewat AUTH_CODE (/auth)
    # boleh mengobrol, tetapi tidak mendapat tool: bash, github_api, dan
    # write_file berjalan dengan token dan berkas pemilik, jadi satu kode
    # bersama tidak boleh membukanya. Default True supaya TUI/CLI/routine
    # (yang jalan di mesin pemilik) tidak berubah.
    is_owner: bool = True


current: ContextVar[Turn | None] = ContextVar("tgagent_turn", default=None)


def get() -> Turn:
    turn = current.get()
    if turn is None:
        raise RuntimeError("no active chat (tool called outside a bot turn)")
    return turn
