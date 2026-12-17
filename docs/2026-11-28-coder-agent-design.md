# Design: Telegram Agent — Agentic Workspace Bot

> **Dokumen historis (2026-11-28), bukan arsitektur sekarang.** Ini catatan
> keputusan saat desain awal. Sejak itu kode berubah dan beberapa keputusan di
> bawah sudah tidak berlaku; yang berlaku adalah README dan kode di `src/tgagent/`.
> Yang sudah berbeda:
>
> - "Tanpa approval": sekarang ada approval pemilik untuk `add_tool`, aksi
>   GitHub yang berisiko (DELETE, visibilitas, collaborator, secret Actions), dan
>   pilihan tool dinamis. Lihat `bot._is_owner` dan `tools._gh_risky`.
> - Python 3.13: paket ini mendukung 3.10+ dan CI menguji 3.10, 3.11, 3.12.
> - "TUI hanya konfigurasi, tanpa chat": TUI sekarang punya tab chat.
> - Todo di `data/`: sekarang di `~/.tgagent/todos/`.
> - "±30 pesan terakhir": sekarang sampai 60 giliran disimpan dan 12 giliran
>   terbaru diputar ulang dengan batas karakter (`transcript.py`).
> - Struktur `main.py` + `src/`: sekarang paket `src/tgagent/` dengan entry
>   `tgagent` (`tui.py:main`).

## Intent and Why

Bot Telegram sebagai antarmuka kerja sehari-hari ke VM ini: dari HP, user
menyuruh agent membaca kode, mengubah file, menjalankan perintah, mencari
informasi di web — dan agent mengerjakan seluruh rangkaian itu sendiri,
multi-langkah, seperti Claude Code dari chat. Dijalankan lewat TUI yang
menampilkan nama agent dan daftar tool, tempat user mengganti model, provider
web search, dan token Telegram sebelum bot dinyalakan.

Kenapa: sesi kerja sering dimulai jauh dari laptop. VM ini (instabox) sudah
berisi repo, secrets, dan tool; bot memberi akses ke semua itu dari Telegram.

## Goals

- Agent loop multi-step: model memilih dan memanggil tool berulang kali dalam
  satu pesan user sampai tugas selesai.
- Tool kaya: filesystem (read/write/edit/list/glob/grep/symbols), bash,
  run_tests, todo list, web search, web fetch.
- System prompt engineering: camkan _baca dulu, reproduksi bug dulu, test
  setelah ubah, jangan klaim tanpa bukti_; agent memilih sendiri tool yang
  perlu, user cukup memberi tujuan.
- Memory percakapan persisten per chat, dengan pemotongan konteks.
- Progress streaming ke Telegram: user melihat langkah yang sedang dikerjakan.
- Tanpa approval: agent menyelesaikan tugas end-to-end tanpa menunggu user.
  Aman oleh sandbox + denylist destruktif + audit log, bukan oleh ketukan.
- Model provider-agnostik: satu baris `MODEL` di `.env`.
- TUI splash sebagai titik masuk: nama agent, tabel tool (model, web search,
  Telegram token, sandbox root), bisa diedit dan disimpan ke `.env`, lalu bot
  dinyalakan.
- Dua provider web search: DuckDuckGo (default, tanpa key) dan Exa (aktif bila
  `EXA_API_KEY` diisi), dipilih dari TUI.

## Non-Goals

- Image, voice, video (ditolak user secara eksplisit).
- Hot reload: perubahan setting dari TUI berlaku setelah restart. TUI menulis
  `.env` lalu memberi tahu user untuk restart.
- Chat lokal di dalam TUI. TUI hanya konfigurasi + status; percakapan tetap di
  Telegram.
- Multi-user / kolaborasi. Satu user: pemilik bot.
- Deployment multi-host, load balancing, HA.
- Web UI.

## Anti-Goals

- Tanpa guardrail filesystem: agent yang bisa menghapus `~` atau `cs-bot-prod`
  adalah kegagalan, walau fiturnya berjalan.
- State global liar: bot harus bisa restart tanpa kehilangan memory konversasi.
- Crash silent: tiap error tool dikembalikan ke model dan terlihat user.

## Constraints

- Python 3.13, di `/data/workspace/agent`, venv lokal `.venv`.
- Dependensi yang sudah ada: aiogram 3.34, pydantic-ai 2.77, ddgs, httpx,
  dotenv, pytest.
- Dependensi baru: `textual` (TUI), `pydantic-ai-slim[exa]` (provider Exa).
- Root sandbox: `/data/workspace` (semua path tool diresolusi ke dalam sini;
  path di luar ditolak).
- Anthropic/OpenAI key belum tersedia; desain tidak boleh bergantung pada
  salah satunya secara hard-code.

## Approaches

1. **Tool-as-function di satu file (`tools.py`) + agent pydantic-ai** —
   tiap kemampuan adalah fungsi Python yang didaftarkan ke `Agent` dengan
   `@agent.tool_plain`. Loop agent ditangani framework. Tool baru = satu
   fungsi. Konteks: menambah file, tidak menyentuh arsitektur.
2. **Delegate ke Claude Code CLI (`claude -p`)** — bot jadi pembungkus.
   Mendapat semua kemampuan CC, tapi: butuh akun/key CC, outputnya terminal,
   approval UI tidak bisa dipetakan ke Telegram, dan biaya langganan. Ditolak
   karena tidak memberi kontrol dan tidak cocok dengan UI chat.
3. **Loop manual sendiri (tanpa pydantic-ai loop)** — kontrol penuh atas tiap
   iterasi. Ditolak: menulis ulang loop, retry, dan pemrosesan tool-call yang
   sudah dites framework; lebih banyak kode untuk hasil sama.

**Dipilih: 1.** Framework memberi loop, retry, dan streaming; kita hanya
menulis tool dan integrasi Telegram.

## Architecture

```
main.py                 entry: TUI; tombol/tombol "Start bot" menjalankan bot
  ├── src/tui.py        Textual: splash nama agent + tabel tool editable,
  │                     simpan ke .env, tampilkan status/instruksi restart
  └── src/bot.py        Aiogram: command, text handler, tombol approval,
                        progress streaming
       ├── src/agent.py PydanticAI Agent: model dari MODEL, system prompt,
       │                loop tool-call, retry
       │    └── src/tools.py   read_file, write_file, edit_file, list_dir,
       │                       glob, grep, bash, web_search, web_fetch
       ├── src/policy.py  resolusi path ke sandbox, klasifikasi tool
       │                  (safe vs needs-approval)
       ├── src/store.py   SQLite: riwayat pesan per chat, state approval
       └── src/config.py  Settings (env, fail-fast); load/save `.env`
```

## Parts decided

- **Sandbox**: `SANDBOX_ROOT` (default `/data/workspace`). Setiap path tool
  di-`Path.resolve()` lalu dicek `is_relative_to(root)`; di luar → error ke
  model, bukan crash.
- **Tanpa approval** (keputusan user, opsi b): `write_file`, `edit_file`,
  `bash`, semua langsung jalan. Semua repo di bawah `SANDBOX_ROOT` boleh
  ditulis; perubahan bisa di-revert lewat git.
- **Denylist otomatis** (ditolak tanpa tanya user, agent diberi error):
  `rm -rf /`, `rm -rf ~`, `mkfs`, `dd of=/dev/`, `shutdown`, `reboot`,
  `init 0`, fork bomb, `git push --force`, `git reset --hard`,
  `git clean -fdx`, dan path di luar sandbox. Bukan pengaman sempurna —
  pengaman sebenarnya adalah sandbox path + git.
- **Audit log**: setiap tool-call (nama, argumen terpotong, exit code,
  durasi) ditulis ke `audit.log` (JSONL).
- **Memory**: SQLite (`store.db`), tabel `messages(chat_id, role, content,
  ts)`. Saat menjalankan agent, history dimuat dan dipotong ke
  ±30 pesan terakhir + batas karakter.
- **Streaming**: `agent.run_stream_events()`; tiap tool-call menghasilkan
  update pesan progress di Telegram (satu pesan diedit, bukan spam). Jawaban
  final dikirim setelah selesai. Markdown di-sanitasi (fallback ke teks
  polos bila parse gagal).
- **Model**: dari `MODEL` di `.env`, default `openai:gpt-4o`. Bisa diganti
  `anthropic:claude-sonnet-5-5` tanpa ubah kode.
- **TODO di disk**: `todo_write`/`todo_read` menyimpan `todo.md` per chat di
  `data/`, supaya rencana panjang tidak hilang saat konteks dipotong.
- **Batasan bash**: timeout 120 detik, output dipotong (head+tail) sebelum
  masuk konteks, stderr disertakan, exit code dilaporkan.
- **TUI (Textual)**: layar awal menampilkan nama agent besar, lalu tabel:
  `Model`, `Web search (duckduckgo|exa)`, `Telegram token`, `Sandbox root`,
  `Exa API key`. Navigasi panah, Enter edit item, `s` simpan ke `.env`,
  `q` keluar. Setelah simpan, banner "restart untuk berlaku". Tombol/aksi
  `Run bot` menjalankan polling bot di proses yang sama.
- **Web search**: `WEB_SEARCH` = `duckduckgo` (default) atau `exa`.
  `exa` butuh `EXA_API_KEY`; tanpa key, fallback DuckDuckGo + peringatan di TUI.

## Left to the builder

- Nama tool spesifik dan skema argumennya.
- Format pesan progress di Telegram.
- Jumlah pesan history yang disimpan vs dikirim ke model.
