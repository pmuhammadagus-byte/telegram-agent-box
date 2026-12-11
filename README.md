# telegram-agent-box

[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-161%20passed-brightgreen.svg)](#quick-start-copy-paste)
[![Tools](https://img.shields.io/badge/tools-42-blueviolet.svg)](#tool)
[![aiogram](https://img.shields.io/badge/aiogram-3.x-2CA5E0.svg)](https://docs.aiogram.dev/)
[![pydantic-ai](https://img.shields.io/badge/pydantic--ai-2.x-E92063.svg)](https://ai.pydantic.dev/)
[![Platform](https://img.shields.io/badge/platform-linux%20%7C%20systemd-orange.svg)](#quick-start-copy-paste)
[![Stars](https://img.shields.io/github/stars/pmuhammadagus-byte/telegram-agent-box?style=social)](https://github.com/pmuhammadagus-byte/telegram-agent-box/stargazers)

Agent teknik di chat Telegram. Kamu beri tujuan, dia yang kerjakan: baca dan
ubah file, jalankan perintah dan test, cari di web — lalu balas dengan bukti
output, bukan klaim.

Satu perintah jalan: `tgagent --bot` (baca setting dari `~/.tgagent/.env`).

## Install (satu baris)

```bash
curl -fsSL https://raw.githubusercontent.com/pmuhammadagus-byte/telegram-agent-box/main/install.sh | bash
```

Script ini mengecek Python 3.10+ dan bubblewrap, memasang app di
`~/.tgagent/app`, lalu bertanya 5 hal di terminal: token bot, model, API key,
ID Telegram-mu, zona waktu. Terakhir menawarkan menjalankan bot sebagai
service (hidup terus, auto-restart). Jalankan lagi perintah yang sama untuk
update.

Perintah setelah terpasang:

| Perintah | Fungsi |
|---|---|
| `tgagent setup` | tanya ulang setting utama (Enter = pakai nilai lama) |
| `tgagent service` | pasang/aktifkan systemd user service |
| `tgagent` | TUI lengkap: semua setting + katalog tool |
| `tgagent --bot` | jalankan bot langsung |
| `systemctl --user status tgagent-bot` | cek service |

Verifikasi: kirim pesan ke bot-mu, atau `pytest -q` (161 test) dari checkout.

## Mode asisten (v2)

Bot tidak hanya mengerjakan perintah sekali jalan, tapi bekerja seperti rekan:

- **Memori**: fakta & preferensimu disimpan (`remember`) dan dibaca di setiap
  percakapan, jadi kamu tidak mengulang. Lihat/hapus dengan `/memory`.
- **Skill**: setelah prosedur berhasil, bot menulis langkahnya ke
  `~/.tgagent/skills/<nama>/SKILL.md` dan memakainya lagi lain kali. `/skills`.
- **Routine**: "cek harga emas tiap hari jam 07:00" jadi tugas terjadwal yang
  jalan sendiri dan mengirim hasilnya. Format: `in 30m`, `at 2026-12-24 07:00`,
  `every 2h`, `daily 07:00` (zona `TIMEZONE`, default Asia/Jakarta). `/routines`.
- **Kabar progres**: untuk tugas panjang bot mengirim update singkat
  (`send_update`, maks 5 per tugas) sebelum jawaban akhir.
- **Berbasis bukti**: rencana di todo, kerjakan, cek, lalu lapor hasil dulu.

## Instalasi

Butuh Python 3.10+ dan **bubblewrap** (sandbox untuk `bash`).

```bash
# Linux (Ubuntu/Debian)
sudo apt install bubblewrap

# Fedora
sudo dnf install bubblewrap
```

Selanjutnya, pilih salah satu:

```bash
# 1. dari PyPI (setelah terbit)
pip install telegram-agent-box

# 2. langsung dari repo
pip install "git+https://github.com/pmuhammadagus-byte/telegram-agent-box.git"

# 3. dari checkout lokal
git clone https://github.com/pmuhammadagus-byte/telegram-agent-box.git
cd telegram-agent-box
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
```

## Menjalankan

Dua cara:

```bash
tgagent          # TUI: isi setting, tekan r untuk jalankan bot
tgagent --bot    # langsung jalan tanpa TUI (baca ~/.tgagent/.env)
```

TUI punya dua panel bertumpuk: **Settings** di atas, **Tool catalog** di bawah.
Keduanya bisa di-scroll. Katalog di-generate otomatis dari tool yang terdaftar
(`tools.ALL` + tool dinamis), jadi selalu lengkap dan sinkron dengan kode.

```text
┌ SETTINGS ─────────────────────────────────────────────┐
│ Model · OpenAI key · Base URL · Web search · Exa key   │
│ Market API + key · Sandbox root · Auth code · Bot token│
└────────────────────────────────────────────────────────┘
┌ TOOL CATALOG · 42 tools ──────────────────────────────┐
│ File & shell · Git & testing · Web & data             │
│ Analisis Python (AST) · Metakognisi & pertumbuhan     │
└────────────────────────────────────────────────────────┘
s simpan   r jalankan bot   esc batal   q keluar
```

Navigasi: panah ↑/↓ memilih setting/tool, Enter mengedit nilai, Esc membatalkan.
Deskripsi tool tampil lengkap. Setting:

| Setting | Isi |
|---|---|
| Model | `openai:gpt-4o`, `openai:<nama>` (via `OPENAI_BASE_URL`), atau `anthropic:claude-sonnet-5-5` |
| OpenAI API key | key untuk provider OpenAI-compatible |
| API base URL | endpoint OpenAI-compatible (mis. `https://api.tokenobral.my.id/v1`) |
| Web search | `duckduckgo` (tanpa key) atau `exa` (butuh `EXA_API_KEY`) |
| Telegram token | dari [@BotFather](https://t.me/BotFather) |
| Auth code | kode untuk `/auth` (lihat bawah) |
| Exa API key | opsional |
| Market API + key | `twelvedata` atau `goldio` + key-nya (untuk `market_quote`) |
| Sandbox root | folder yang boleh disentuh agent, default `~/tgagent-workspace` |

Tekan `s` untuk menyimpan, `r` untuk menjalankan bot. Perubahan setting
berlaku setelah restart. (`r` menjalankan bot setelah TUI ditutup — aman dari
`asyncio.run()` di dalam event loop Textual.)

**Ambil token**: kirim `/newbot` ke @BotFather, ikuti instruksinya.
**Ambil API key**: [OpenAI](https://platform.openai.com/api-keys) atau
[Anthropic](https://console.anthropic.com/settings/keys).

### Pemilik bot

Cara paling aman: isi `ALLOWED_USER_IDS` dengan ID numerik Telegram-mu
(misalnya dari [@userinfobot](https://t.me/userinfobot)). Kalau diisi, hanya
ID di dalamnya yang dilayani.

Kalau `ALLOWED_USER_IDS` kosong tapi `AUTH_CODE` diisi, **orang pertama yang
berhasil `/auth <kode>`** menjadi pemilik. Pesan biasa tidak pernah membuat
seseorang jadi pemilik. Orang lain setelah itu juga harus `/auth <kode>`.

Kalau keduanya kosong, pengirim pesan pertama otomatis jadi pemilik (perilaku
lama), dan bot menulis peringatan di log saat start. Jangan biarkan bot hidup
dalam kondisi ini.

`/auth` dibatasi 5 kali salah per 15 menit per akun; setelah itu ditolak
sementara, termasuk kode yang benar.

`/start`, `/help`, dan `/auth` boleh dipakai siapa saja; `/reset` dan pesan
biasa hanya untuk pengguna yang diizinkan.

## Perintah bot

| Perintah | Fungsi |
|---|---|
| `/start`, `/help` | penjelasan singkat |
| `/auth <kode>` | verifikasi akses dengan `AUTH_CODE` (sekali per akun) |
| `/reset` | hapus riwayat percakapan chat ini |
| `/memory` | lihat yang diingat bot; `/memory hapus <id>` |
| `/skills` | daftar skill yang sudah ditulis bot |
| `/routines` | tugas terjadwal; `/routines hapus <id>` |

Selain itu, kirim teks biasa. Agent menyimpan 30 pesan terakhir per chat.

## Keamanan

Bot ini menjalankan perintah shell atas nama kamu. Pahami batasnya:

- **bash** jalan di dalam [bubblewrap](https://github.com/containers/bubblewrap)
  dengan mount namespace: hanya folder sandbox yang bisa ditulis, dan
  `/home`, `/root`, `/etc/shadow` tidak ada di dalamnya. Environment
  dikosongkan, jadi API key tidak bisa dicetak dengan `env`.
- Tanpa bubblewrap terpasang, **bash dimatikan** — bukan dibuka. Tool file dan
  web tetap berjalan.
- Semua path tool di-resolve ke folder sandbox; keluar sandbox ditolak.
- Denylist perintah destruktif (`rm -rf /`, `mkfs`, `git reset --hard`, …)
  sebagai lapisan kedua.
- `web_fetch` menolak endpoint metadata cloud (`169.254.169.254`) termasuk
  lewat redirect. Alamat privat lain diizinkan.
- Setiap tool-call ditulis ke `~/.tgagent/audit.log`.
- Agent **tidak** meminta konfirmasi. Jangan arahkan sandbox ke folder yang
  tidak punya backup atau git.

## Konfigurasi

Disimpan di `~/.tgagent/.env` (ubah lewat TUI). Override lokasi dengan
`TGAGENT_HOME`.

| Variabel | Default | Keterangan |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | wajib |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | — | minimal satu |
| `MODEL` | `openai:gpt-4o` | format `provider:model` |
| `WEB_SEARCH` | `duckduckgo` | `duckduckgo` atau `exa` |
| `OPENAI_BASE_URL` | — | endpoint OpenAI-compatible; `MODEL=openai:<nama>` |
| `EXA_API_KEY` | — | wajib bila `WEB_SEARCH=exa` |
| `MARKET_API` | — | `twelvedata` atau `goldio`; isi key-nya |
| `TWELVEDATA_API_KEY` | — | wajib bila `MARKET_API=twelvedata` |
| `GOLDIO_API_KEY` | — | wajib bila `MARKET_API=goldio` |
| `SANDBOX_ROOT` | `~/tgagent-workspace` | folder kerja agent |
| `ALLOWED_USER_IDS` | — | ID Telegram yang diizinkan, pisah koma |
| `TIMEZONE` | `Asia/Jakarta` | zona waktu untuk routine |
| `AUTH_CODE` | — | kode akses; user kirim `/auth <kode>` sekali lalu diingat |

## MCP — hubungkan GitHub, Cloudflare, Supabase, Netlify, dll.

Agent bisa memakai **MCP server** eksternal. Tool dari server otomatis tersedia
untuk dipanggil dari chat (tidak perlu didaftarkan manual). Token **tidak pernah**
ditulis di config — hanya di `~/.tgagent/.env` (chmod 600).

**Pasang (3 langkah):**

```bash
cp mcp.json.example ~/.tgagent/mcp.json
# isi token di ~/.tgagent/.env, lalu:
systemctl --user restart tgagent-bot.service
```

`mcp.json` memakai format `mcpServers` standar (sama seperti Claude Desktop /
Cursor). Tiap server bisa dihapus untuk menonaktifkannya. `${VAR}` di-expand
dari `.env`. Server yang tokennya kosong/buruk dilewati — tidak membuat bot mati.

| Server | Endpoint | Token di `.env` |
|---|---|---|
| GitHub | `https://api.githubcopilot.com/mcp/` | `GITHUB_MCP_TOKEN` (PAT) |
| Cloudflare | `https://mcp.cloudflare.com/mcp` | `CLOUDFLARE_MCP_TOKEN` (API token) |
| Supabase | `https://mcp.supabase.com/mcp?project_ref=…&read_only=true` | `SUPABASE_MCP_TOKEN` + `SUPABASE_PROJECT_REF` |
| Netlify | `https://mcp.netlify.com/mcp` | `NETLIFY_MCP_TOKEN` (PAT) |

Tambah server lain cukup dengan entri baru di `mcp.json` + var di `.env`.
Vercel (`https://mcp.vercel.com`) memakai **OAuth**, bukan PAT — belum didukung
mode token; pakai OAuth client terpisah bila perlu.

Tool MCP diberi prefix nama server (`github_…`, `cloudflare_…`, dll) supaya
tidak bentrok. Gunakan PAT dengan scope minimal dan read-only bila memungkinkan.

## Tool

File & shell:
- `read_file` · `write_file` · `edit_file` · `list_dir` · `glob` · `grep` ·
  `symbols`
- `bash` — shell dalam sandbox bubblewrap (denylist + timeout 120s)
- `git_diff` · `git_commit` · `run_pytest` · `run_target`
- `regex_replace` — replace regex massal lintas file (refactor)
- `todo_read` · `todo_write` — rencana/todo persist per-chat, tahan konteks terpotong

Web & data:
- `web_fetch` · `web_search` · `http_request`
- `json_query` · `code_stats`
- `market_quote` — harga live (default `XAU/USD` emas); pakai `MARKET_API` +
  `TWELVEDATA_API_KEY`/`GOLDIO_API_KEY`
- `trade_analyze` — **analisa trading PRO** (default `XAU/USD` spot via TwelveData).
  Satu request time_series, semua indikator dihitung Python (stdlib, tanpa TA lib,
  hemat rate limit): EMA 9/21/50, RSI14, MACD, Stochastic, ATR14, Bollinger,
  pivot S/R, ADX + DI, confluence score, dan rencana entry/SL/TP RR 2:1 & 3:1.
  Bisa symbol lain (`BTC/USD`, `EUR/USD`, `GC=F`). Butuh `TWELVEDATA_API_KEY`.

Python (semua AST / compile, tidak pernah mengeksekusi):
- `python_ast` — kelas/fungsi/import/call/top-level
- `python_check` — syntax-check
- `python_callgraph` — relasi caller/callee + kandidat dead code
- `python_complexity` — McCabe cyclomatic + kedalaman nesting, hotspot cc>10
- `python_imports` — import tak terpakai + nama top-level tak terdefinisi
- `python_security` — scan bandit-lite: `eval`/`exec`, `os.system`/`subprocess
  shell=True`, `pickle.loads`, hard-coded key/secret; murni AST, tak menjalankan

Metakognisi & pertumbuhan:
- `science_research` — LLM kedua untuk riset sains/teknik mendalam
- `learn` · `recall_lessons` — memori lintas sesi
- `add_tool` — tulis tool baru saat jalan (self-growth, diload saat restart)

Contoh penggunaan:

```
Kamu: "cek harga emas sekarang"
Bot:  market_quote(symbol="XAU/USD") -> harga live + sumber

Kamu: "analisa entry XAU/USD, kasih TP/SL"
Bot:  trade_analyze() -> EMA/RSI/MACD/ATR/ADX + confluence, support/resisten,
      bias BUY/SELL, entry + SL + TP RR 2:1/3:1, disclaimer risiko.
```

`market_quote` butuh `MARKET_API` + key. Tanpa itu, bot pakai `web_fetch`/
`http_request` ke sumber publik untuk harga.

## Pengembangan

```bash
pip install -e ".[dev]"
pytest -q
python -m build --wheel
```


## Lisensi

MIT
