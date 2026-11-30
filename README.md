# telegram-agent-box

Agent teknik di chat Telegram. Kamu beri tujuan, dia yang kerjakan: baca dan
ubah file, jalankan perintah dan test, cari di web — lalu balas dengan bukti
output, bukan klaim.

```
Kamu:  "repo di cs-bot rusak setelah upgrade, cari penyebabnya dan perbaiki"
Bot:   1. list_dir cs-bot-prod
       2. grep "import" ...
       3. bash: pytest -q          (exit=1, 3 failed)
       4. edit_file ...
       5. bash: pytest -q          (exit=0, 42 passed)
       "Penyebab: ... Diperbaiki di ... 42 test lulus."
```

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

```bash
tgagent
```

TUI terbuka. Isi:

| Kolom | Isi |
|---|---|
| Model | `openai:gpt-4o` atau `anthropic:claude-sonnet-5-5` |
| Web search | `duckduckgo` (tanpa key) atau `exa` (butuh `EXA_API_KEY`) |
| Telegram token | dari [@BotFather](https://t.me/BotFather) |
| Exa API key | opsional |
| Sandbox root | folder yang boleh disentuh agent, default `~/tgagent-workspace` |

Tekan `s` untuk menyimpan, `r` untuk menjalankan bot. Perubahan setting
berlaku setelah restart.

**Ambil token**: kirim `/newbot` ke @BotFather, ikuti instruksinya.
**Ambil API key**: [OpenAI](https://platform.openai.com/api-keys) atau
[Anthropic](https://console.anthropic.com/settings/keys).

### Pemilik bot

Setelah bot jalan, **kirim pesan pertama dari akunmu**. Pengirim pertama
menjadi pemilik dan dicatat di log; pesan dari orang lain setelah itu ditolak.
Untuk menetapkan pemilik lebih dulu, isi `ALLOWED_USER_IDS` (ID numerik
Telegram-mu, misalnya dari [@userinfobot](https://t.me/userinfobot)).

## Perintah bot

| Perintah | Fungsi |
|---|---|
| `/start`, `/help` | penjelasan singkat |
| `/auth <kode>` | verifikasi akses dengan `AUTH_CODE` (sekali per akun) |
| `/reset` | hapus riwayat percakapan chat ini |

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
| `SANDBOX_ROOT` | `~/tgagent-workspace` | folder kerja agent |
| `ALLOWED_USER_IDS` | — | ID Telegram yang diizinkan, pisah koma |
| `AUTH_CODE` | — | kode akses; user kirim `/auth <kode>` sekali lalu diingat |

## Tool

`read_file` · `write_file` · `edit_file` · `list_dir` · `glob` · `grep` ·
`symbols` · `bash` · `web_fetch` · `web_search`

## Pengembangan

```bash
pip install -e ".[dev]"
pytest -q
python -m build --wheel
```


## Lisensi

MIT
