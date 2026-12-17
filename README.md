<div align="center">

<img src="docs/assets/banner.svg" alt="telegram-agent-box" width="100%">

[![Python](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-607%20passed-brightgreen.svg)](#pengembangan)
[![Tools](https://img.shields.io/badge/tools-49-blueviolet.svg)](#tool)
[![aiogram](https://img.shields.io/badge/aiogram-3.x-2CA5E0.svg)](https://docs.aiogram.dev/)
[![pydantic-ai](https://img.shields.io/badge/pydantic--ai-2.x-E92063.svg)](https://ai.pydantic.dev/)
[![Platform](https://img.shields.io/badge/platform-linux%20%7C%20systemd-orange.svg)](#install-satu-baris)

**Kamu beri tujuan, dia yang kerjakan, lalu membalas dengan bukti.**

[Install](#install-satu-baris) · [Fitur](#mode-asisten) · [Perintah](#perintah-bot) · [Konfigurasi](#konfigurasi) · [Keamanan](#keamanan)

</div>

---

## Kenapa telegram-agent-box?

<table>
<tr>
<td width="55%" valign="top">

Bot Telegram biasa lupa semuanya setelah membalas. Yang ini bekerja seperti rekan:

| | |
|---|---|
| 🧠 **Ingat kamu** | preferensi & fakta disimpan, tidak perlu mengulang |
| 📚 **Skill** | pasang skill asli dari GitHub lewat terminal (`tgagent skill install obra/superpowers`) lalu dipakai saat tugasnya cocok; bot tidak membuat skill sendiri |
| ⏰ **Jalan sendiri** | "tiap hari jam 7" jadi routine yang mengirim hasil |
| 💬 **Mengabari** | update progres saat tugas panjang |
| 🛠️ **Bisa kerja beneran** | 49 tool: file, shell, git, test, web, analisa kode (+ `web_search`) |
| 🔌 **Konektor MCP** | edit `~/.tgagent/mcp.json` + `tgagent secret` di terminal, tool server itu langsung bisa dipakai |
| 📎 **Kirim & terima file** | baca foto, PDF, DOCX, XLSX; kirim balik laporan, CSV, gambar |
| 🔘 **Tombol pilihan** | keputusan cukup sekali tap |
| 🔄 **Self-review** | agent memeriksa kelemahannya sendiri, memperbaiki yang aman, melapor sisanya |
| 🔒 **Aman** | shell di sandbox bubblewrap, akses dibatasi ke ID-mu |
| ⚡ **Install 1 baris** | `curl … \| bash`, jawab 5 pertanyaan, selesai |

Bisa pakai OpenAI, Anthropic, atau endpoint OpenAI-compatible apa pun.

</td>
<td width="45%" valign="top">

<img src="docs/assets/demo-chat.svg" alt="Contoh percakapan" width="100%">

<sub>Ilustrasi percakapan. Angka hanya contoh.</sub>

</td>
</tr>
</table>

## Daftar isi

- [Kenapa telegram-agent-box?](#kenapa-telegram-agent-box)
- [Install satu baris](#install-satu-baris)
- [Instalasi yang bisa diulang](#instalasi-yang-bisa-diulang-versi-terkunci)
- [Mode asisten](#mode-asisten)
- [Perintah bot](#perintah-bot)
- [Pemilik bot & akses](#pemilik-bot--akses)
- [Konfigurasi](#konfigurasi)
- [Konektor MCP](#konektor-mcp--url--token-langsung-jalan)
- [Tutorial: pasang MCP & skill](#tutorial-pasang-mcp--skill-lewat-terminal)
- [Tool](#tool)
- [Self-review](#self-review-agent-memeriksa-dirinya-sendiri)
- [Keamanan](#keamanan)
- [Install manual](#install-manual)
- [Masalah umum](#masalah-umum)
- [Pengembangan](#pengembangan)

## Install satu baris

Siapkan dulu (2 menit):

1. **Token bot**: kirim `/newbot` ke [@BotFather](https://t.me/BotFather), ikuti instruksinya.
2. **API key model**: [OpenAI](https://platform.openai.com/api-keys),
   [Anthropic](https://console.anthropic.com/settings/keys), atau endpoint
   OpenAI-compatible (mis. Tokenobral).
3. **ID Telegram-mu** (angka): tanya ke [@userinfobot](https://t.me/userinfobot).

Lalu di server/PC Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/pmuhammadagus-byte/telegram-agent-box/main/install.sh | bash
```

Script itu memasang kode dari repo ini, jadi baca dulu kalau kamu mau aman:

```bash
curl -fsSLO https://raw.githubusercontent.com/pmuhammadagus-byte/telegram-agent-box/main/install.sh
less install.sh
bash install.sh
```

Mau kode yang persis sama dengan yang kamu periksa, bukan ujung branch yang bisa
berubah? Pakai commit SHA (diverifikasi setelah checkout, salah commit = berhenti
sebelum memasang apa pun):

```bash
TGAGENT_COMMIT=<sha-40-karakter> bash install.sh
```

Installer juga mencetak **sidik jari kode** (`sha256` dari isi pohon kode yang
ter-checkout, bukan commit SHA). Bandingkan dengan nilai yang diumumkan untuk
rilis itu; kalau kamu sudah menentukannya sendiri, install berhenti saat tidak
cocok dan tidak memasang apa pun:

```bash
TGAGENT_SHA256=<sha256-isi-kode> bash install.sh
```

Setiap push dan pull request diuji otomatis (GitHub Actions, `.github/workflows/tests.yml`):
test suite di Python 3.10, 3.11, dan 3.12, `compileall`, dan `bash -n install.sh`.

Installer akan:

- mengecek `git`, Python 3.10+, `venv`, bubblewrap dan ripgrep (tiap yang
  kurang disertai perintah pemasangannya; bubblewrap dan ripgrep hanya
  peringatan, install tetap jalan),
- memasang app di `~/.tgagent/app` dan perintah `tgagent` di `~/.local/bin`,
  lalu menampilkan commit serta sidik jari isi kode yang terpasang
  (`TGAGENT_COMMIT` = pin ke satu commit, `TGAGENT_SHA256` = berhenti kalau isi
  kode tidak cocok; perubahan lokal yang tersisa juga diperingatkan),
- bertanya 5 hal: token bot, model, API key, ID Telegram, zona waktu
  (secret tidak tampil saat diketik; kode `/auth` dibuat otomatis),
- menawarkan menjalankan bot sebagai **service** (hidup terus, auto-restart),
  dengan unit systemd yang `ExecStart`-nya ter-quote (folder ber-spasi tetap
  jalan), `NoNewPrivileges=true`, `PrivateTmp=true`, dan batas restart
  5 kali per 60 detik supaya config rusak tidak jadi crash-loop terus-menerus.

Selesai. Kirim pesan ke bot-mu di Telegram. **Update** = jalankan perintah yang sama lagi:
unit systemd yang sudah terpasang ikut ditulis ulang, bot yang sedang jalan di-restart ke
versi baru, dan perubahan lokal di `~/.tgagent/app` disimpan di `git stash`.

| Perintah | Fungsi |
|---|---|
| `tgagent setup` | tanya ulang setting utama (Enter = pakai nilai lama) |
| `tgagent service` | pasang/aktifkan systemd user service |
| `tgagent` | TUI lengkap: setting, katalog tool, MCP, dan **chat langsung** |
| `tgagent doctor` | cek kenapa bot diam: token, webhook, bot lain, model, log |
| `tgagent restart` | restart bot (service atau background) ke kode terpasang |
| `tgagent chat` | chat dengan agent di terminal (ringan, cocok di HP/SSH) |
| `tgagent --bot` | jalankan bot langsung (tanpa service) |
| `systemctl --user status tgagent-bot` | cek status service |
| `journalctl --user -u tgagent-bot -f` | lihat log bot |

Opsi installer (env): `TGAGENT_REF=<branch>` (default `main`),
`TGAGENT_DIR=<folder>`, `TGAGENT_SHA256=<sha256>`, `TGAGENT_NO_SETUP=1`
(lewati pertanyaan), `TGAGENT_SERVICE=1` (langsung pasang service).

## Instalasi yang bisa diulang (versi terkunci)

Rentang di `pyproject.toml` hanya bilang "versi sekian ke atas": tanpa kunci,
dua instalasi di hari berbeda bisa mendapat kombinasi paket yang berbeda, dan
tidak ada yang menguji kombinasi itu. Dulu ini berakhir dengan aiogram 3.33
yang membuat `import aiogram` mati di Python 3.11.

Repositori ini menyimpan dua berkas kunci:

| Berkas | Isi | Dipakai oleh |
|---|---|---|
| `uv.lock` | seluruh pohon dependensi, versi persis + hash, semua platform | pengembangan & CI (`uv sync --frozen`) |
| `requirements.lock` | bentuk `pip` dari `uv.lock` (versi persis + hash) | `install.sh` dan `pip install -r` |

`install.sh` memasang dari `requirements.lock` kalau berkas itu ada, jadi bot di
server memakai kombinasi paket yang sama dengan yang diuji. Semua dependensi
juga kini punya **batas atas** (`<3.33`, `<3`, dan seterusnya) supaya versi
mayor berikutnya tidak masuk sendiri lewat pemasangan tanpa kunci.

Pemasangan manual yang terkunci:

```bash
git clone https://github.com/pmuhammadagus-byte/telegram-agent-box.git
cd telegram-agent-box
python3 -m venv .venv && . .venv/bin/activate
pip install --no-deps -e .
pip install -r requirements.lock
```

Menaikkan versi (denyut rutin):

```bash
pip install "uv>=0.9,<1"
uv lock --upgrade                 # hitung ulang uv.lock
uv export --format requirements-txt --no-emit-project --no-dev --output-file requirements.lock
uv sync --frozen --extra dev && pytest -q   # buktikan dulu: 607 test hijau
```

CI menolak commit yang mengubah `pyproject.toml` tanpa memperbarui `uv.lock`
dan `requirements.lock` (job "versi terkunci").

## Mode asisten

Bot bekerja seperti rekan, bukan eksekutor sekali jalan:

| Fitur | Cara kerja | Lihat/kelola |
|---|---|---|
| **Memori** | fakta & preferensimu disimpan (`remember`) dan dibaca di setiap percakapan, jadi kamu tidak mengulang | `/memory`, `/memory hapus <id>` |
| **Skill** | skill dari GitHub dipasang ke `~/.tgagent/skills/<nama>/SKILL.md` lewat terminal dan dibaca saat tugasnya cocok; bot tidak menulis skill sendiri | `/skills` (daftar), `tgagent skill` |
| **Routine** | "rangkum berita AI tiap hari jam 07:00" jadi tugas terjadwal yang jalan sendiri dan mengirim hasilnya | `/routines`, `/routines hapus <id>` |
| **Kabar progres** | tugas panjang dapat update singkat (`send_update`, maks 5 per tugas) sebelum jawaban akhir | otomatis |
| **Berbasis bukti** | rencana di todo, kerjakan, cek, lalu lapor hasil dulu | otomatis |

### Cara agent bekerja (inti agent)

Setiap pesan dijalankan sebagai satu giliran: pahami, selidiki sendiri dengan tool,
kerjakan, verifikasi, lalu lapor.

- **Ingat yang benar-benar dikerjakan.** Riwayat chat disimpan lengkap di `store.db`
  (tabel `turns`): pesan, setiap tool-call beserta argumen dan hasilnya, dan jawaban
  yang terkirim. Giliran berikutnya melihat pekerjaan nyata itu, bukan ringkasan teks.
  Output tool lama dipendekkan supaya prompt tetap kecil; `/reset` menghapus semuanya.
- **Jawaban diperiksa sebelum dikirim** (`verify.py`) terhadap tool yang benar-benar
  jalan di giliran itu. Klaim "sudah diperbaiki" tanpa edit yang berhasil, fungsi yang
  tidak muncul di file mana pun, "mau saya cek?" alih-alih mengecek, meminta token lewat
  chat, nama secret yang salah, "tidak ada" tanpa dicek, atau skill tiruan saat diminta
  memasang dari GitHub, menyuruh kamu klik manual di GitHub padahal `github_api` bisa,
  menyimpulkan dari panggilan api.github.com tanpa token, atau "tidak bisa" tanpa
  menyebut status asli dari server: jawaban dikembalikan ke model dengan alasannya (maks 2 kali)
  supaya langkah yang kurang dikerjakan. Kalau model tetap bandel, nama secret dibetulkan
  dan catatan jujur ditambahkan.
- **Konteks hidup** di setiap giliran: waktu, isi teratas workspace, konektor MCP yang
  terpasang (dan token mana yang belum ada), memori, skill terpasang.
- **Tidak pernah diam.** Satu request model yang macet diputus setelah 150 detik; satu
  pesan dibatasi 10 menit. Selama jalan, bot mengirim kabar berisi langkah yang sedang
  dikerjakan; kalau batas habis, bot melaporkan yang sudah selesai dan "lanjut"
  meneruskannya dari situ.
- **Mengerjakan sendiri, bukan menyuruh.** Aksi GitHub yang tidak ada di konektor MCP
  (Pages, settings, visibilitas, releases, Actions, webhook) dijalankan bot lewat
  `github_api` dengan token GitHub di mesin (`MCP_GITHUB_TOKEN`; juga dibaca:
  `GITHUB_TOKEN`, `GITHUB_MCP_TOKEN`). Token disisipkan di sisi bot dan tidak pernah
  ditampilkan. DELETE, ubah visibilitas/nama/arsip repo, dan transfer menunggu tombol
  persetujuanmu dulu. Kalau GitHub menolak, bot menyebut status dan alasan aslinya
  (mis. 422: paket akun tidak mendukung Pages untuk repo private) plus jalan keluarnya.
  `http_request` dan audit log kini jujur soal status: respons 4xx/5xx tercatat
  `http 404` dsb., bukan `ok`.
- **Tanpa belajar sendiri.** Bot tidak lagi menulis "pelajaran" (`lessons.md`) atau skill
  buatannya sendiri; keduanya terbukti menyimpan isi karangan. Pengetahuan baru masuk lewat
  skill asli dari GitHub dan memori yang kamu sampaikan. `AUTO_LEARN` di `.env` lama
  diabaikan; `lessons.md` lama tidak dibaca lagi dan boleh dihapus.

Format jadwal routine (zona `TIMEZONE`, default Asia/Jakarta):

| Format | Alias | Contoh |
|---|---|---|
| `in <durasi>` | `dalam` | `in 30m`, `dalam 2h` |
| `at <tanggal jam>` | `pada` | `at 2026-12-24 07:00` |
| `every <durasi>` | `tiap`, `setiap` | `every 2h` (min 5 menit) |
| `daily <jam>` | `harian` | `daily 07:00` |

Cukup tulis dengan bahasa biasa ("ingatkan saya 30 menit lagi"), bot yang
menerjemahkan. Maks 20 routine per chat. Jadwal yang terlewat saat bot mati
dilewati, tidak dikirim beruntun.

## Perintah bot

| Perintah | Fungsi |
|---|---|
| `/start`, `/help` | penjelasan singkat |
| `/auth <kode>` | verifikasi akses dengan `AUTH_CODE` (sekali per akun) |
| `/memory` | lihat yang diingat bot; `/memory hapus <id>` |
| `/skills` | daftar skill terpasang (pasang/hapus hanya lewat terminal) |
| `/routines` | tugas terjadwal; `/routines hapus <id>` |
| `/mcp` | konektor MCP: `list`, `test` (tambah/hapus hanya lewat terminal) |
| `/reset` | hapus riwayat percakapan chat ini (memori & skill tetap) |

Selain itu, kirim teks biasa, foto, atau dokumen (PDF, DOCX, XLSX, CSV; maks 20 MB).
File masuk ke `uploads/<tanggal>/` di sandbox; foto langsung dilihat model (butuh model
yang mendukung gambar, mis. gpt-4o / Claude). Agent menyimpan sampai 60 giliran terakhir per
chat dan memutar ulang 12 giliran terbaru (batas 48.000 karakter) ke model.

## Pemilik bot & akses

Cara paling aman (dan yang diisi `tgagent setup`): `ALLOWED_USER_IDS` berisi
ID numerik Telegram-mu. Kalau diisi, hanya ID di dalamnya yang dilayani.

Kalau `ALLOWED_USER_IDS` kosong tapi `AUTH_CODE` diisi, **orang pertama yang
berhasil `/auth <kode>`** menjadi pemilik. Pesan biasa tidak pernah membuat
seseorang jadi pemilik. Orang lain setelah itu juga harus `/auth <kode>`.

`/auth` hanya membuka **percakapan**, bukan tool. Pengguna yang masuk lewat kode
bersama itu dilayani tanpa tool sama sekali (tanpa berkas, shell, GitHub, konektor
MCP, memori, atau routine), karena tool-tool itu berjalan dengan token dan berkas
pemilik. Hanya ID di `ALLOWED_USER_IDS` dan akun yang mengklaim bot lewat `/auth`
pertama yang mendapat tool, dan hanya mereka yang bisa menyetujui `add_tool`.

Kalau keduanya kosong, pengirim pesan pertama otomatis jadi pemilik (perilaku
lama), dan bot menulis peringatan di log saat start. Jangan biarkan bot hidup
dalam kondisi ini.

`/auth` dibatasi 5 kali salah per 15 menit per akun (tersimpan di database, jadi
restart bot tidak me-reset batasnya); setelah itu ditolak
sementara, termasuk kode yang benar. `/start`, `/help`, dan `/auth` boleh
dipakai siapa saja; perintah lain dan pesan biasa hanya untuk pengguna yang
diizinkan. Memori dan routine terpisah per pengguna.

## Konfigurasi

Disimpan di `~/.tgagent/.env`. Isinya secret: amankan dengan `chmod 600 ~/.tgagent/.env`. Ubah lewat `tgagent setup`, TUI
(`tgagent`), atau edit langsung, lalu restart bot. Override lokasi dengan
`TGAGENT_HOME`.

| Variabel | Default | Keterangan |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | wajib |
| `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | — | minimal satu |
| `MODEL` | `openai:gpt-4o` | format `provider:model`, mis. `anthropic:claude-sonnet-5-5`; key provider-nya dicek saat start |
| `FALLBACK_MODEL` | — | opsional, model cadangan saat `MODEL` kena limit/down/kuota habis, mis. `openai:gpt-4o-mini` |
| `OPENAI_BASE_URL` | — | endpoint OpenAI-compatible (mis. `https://api.tokenobral.my.id/v1`); pakai `MODEL=openai:<nama>` |
| `ALLOWED_USER_IDS` | — | ID Telegram yang diizinkan, pisah koma |
| `AUTH_CODE` | — | kode akses; user kirim `/auth <kode>` sekali lalu diingat |
| `TIMEZONE` | `Asia/Jakarta` | zona waktu untuk routine (nilai tidak dikenal di-fallback ke Asia/Jakarta, tidak bikin crash) |
| `SANDBOX_ROOT` | `~/tgagent-workspace` | folder kerja agent |
| `WEB_SEARCH` | `duckduckgo` | `duckduckgo` atau `exa` |
| `EXA_API_KEY` | — | wajib bila `WEB_SEARCH=exa` |
| `TGAGENT_ALLOW_PRIVATE_NET` | — | `1` bila tool http/browser atau URL connector MCP memang perlu menjangkau jaringan privat/loopback (default: diblokir, anti SSRF) |
| `SELF_REVIEW` | `1` | `0` untuk mematikan self-review (agent memeriksa komposisinya sendiri) |
| `SELF_REVIEW_INTERVAL_H` | `6` | jarak review periodik dalam jam (minimal 1) |
| `MAX_FETCH_BYTES` | `2097152` (2 MiB) | batas byte yang dibaca `web_fetch` dan `http_request` dari satu respons; sisanya dilaporkan terpotong |
| `MAX_READ_BYTES` | `2097152` (2 MiB) | batas byte yang dibaca `read_file` dari satu file; sisanya dilaporkan terpotong |
| `REQUEST_LIMIT` | `50` | batas permintaan ke model per pesan pemilik (minimal 5); kelewat batas dijawab dengan penjelasan, bukan galat |
| `TOOL_REPEAT_LIMIT` | `3` | satu tool dengan argumen sama boleh jalan sebanyak ini per pesan; selebihnya ditolak (minimal 2) |
| `TOOL_CALL_LIMIT` | `60` | batas total panggilan tool per pesan; `0` = tanpa batas |

Isi folder `~/.tgagent`:

```text
~/.tgagent/
├── .env          setting & secret
├── app/          kode (dari installer)
├── store.db      riwayat chat (termasuk tool-call), memori, routine
├── skills/       skill terpasang (dari GitHub)
├── tools/        tool dinamis (add_tool) + quarantine/ untuk tool berisiko
├── mcp.json      server MCP (opsional)
├── bot.lock      lock satu-instance polling (409 Conflict)
└── audit.log     catatan setiap tool-call (chmod 600)
```

### TUI

`tgagent` membuka dashboard terminal: banner besar, status bot (jalan / tidak), dan 5 tab.

<img src="docs/assets/tui.png" alt="TUI telegram-agent-box" width="100%">

| Tab | Isi |
|---|---|
| `1` Ringkasan | jumlah tools, konektor MCP, skill, dan cek konfigurasi (✓/✗) |
| `2` Pengaturan | Enter edit (key disembunyikan), Esc batal |
| `3` Tools | katalog tool per kelompok, di-generate dari kode |
| `4` MCP | konektor terpasang + cara edit `mcp.json` di terminal |
| `5` Chat (atau `c`) | ngobrol langsung dengan agent: tools, memori, skill dan MCP sama dengan bot Telegram |

<img src="docs/assets/tui-chat.png" alt="Chat langsung di TUI" width="100%">

`s` simpan ke `.env`, `r` jalankan bot di background (TUI tetap terbuka), `x` stop bot background,
`q` keluar. Di tab Chat, `Esc` kembali ke shortcut dan `/reset` menghapus riwayat chat TUI.

Perhatian: `r` di TUI memulai poller kedua kalau service sudah jalan — bot kini
menolaknya dengan pesan `SystemExit` (lock single-instance), jadi tidak ada lagi
409 Conflict; tapi tetap matikan yang satu dulu sebelum menyalakan yang lain.

## Pasang skill dari GitHub — hanya lewat terminal

Skill format `SKILL.md` (mis. [obra/superpowers](https://github.com/obra/superpowers))
dipasang **lewat terminal**, tidak lewat chat Telegram. Sub-perintah
`/skills install` dan `/skills hapus` sudah dihapus dari chat: mengirimnya hanya
menampilkan daftar skill, tanpa mengubah apa pun.

Di mesin bot:

```
tgagent skill install obra/superpowers
tgagent skill install owner/repo/skills/nama-skill
tgagent skill install https://github.com/owner/repo/tree/main/skills
tgagent skill hapus <nama>
tgagent skill list
```

Setiap folder berisi `SKILL.md` jadi satu skill di `~/.tgagent/skills/` (beserta file
pendukungnya). Skill bernama sama tidak ditimpa kecuali ditambah `--ganti`.
Skill baru langsung terbaca oleh agent di pesan berikutnya, tanpa restart.

## Mode webhook (InstaBox / mesin yang bisa tidur)

Mesin InstaBox tidur sendiri setelah 30 menit tanpa aktivitas. Bot mode polling
menunggu pesan tanpa beban CPU, jadi dianggap menganggur: mesin tidur dan bot
ikut diam sampai ada yang membangunkan. Di mode webhook, Telegram mengirim pesan
ke port publik mesin, dan permintaan itu membangunkan mesin. Pesan yang datang
saat mesin bangun atau sedang jeda (cooldown) dikirim ulang oleh Telegram, jadi
telat, bukan hilang.

```bash
tgagent webhook                  # publish port 8080 (instabox-port), tulis WEBHOOK_URL + WEBHOOK_SECRET ke .env
systemctl --user restart tgagent-bot
tgagent doctor                   # baris "Webhook" harus OK, 0 error terakhir
```

- Bukan InstaBox: `tgagent webhook https://domain-kamu` (reverse proxy ke port 8080).
- Kembali ke polling: `tgagent webhook off`, lalu restart.
- Opsional: `tgagent secret INSTABOX_API_KEY` (scope `machines:write`). Selama bot
  mengerjakan pesan, ia memegang activity lease supaya mesin tidak tidur saat
  model lama berpikir. Di paket gratis, satu run tetap maksimal 8 jam.
- Permintaan tanpa header `X-Telegram-Bot-Api-Secret-Token` yang benar ditolak 401.

## Konektor MCP — hanya lewat terminal

Server **MCP** apa pun (Notion, GitHub, Linear, Supabase, Cloudflare, server buatanmu)
bisa disambungkan, tetapi **konfigurasinya hanya lewat terminal** — tidak lewat chat
Telegram. Sejak v0.1.1, `/mcp add` dan `/mcp hapus` di chat **dinonaktifkan**: kalau
dikirim, bot menolak dengan pesan singkat dan mengarahkan ke terminal (token yang
ditempel di chat ikut ditolak dan pesannya dihapus). Di chat yang tersedia hanya
perintah **read-only** `/mcp list` dan `/mcp test <nama>`.

Cara resmi menambah/mengubah konektor, di mesin bot:

1. Pasang token di terminal (input tersembunyi, masuk `~/.tgagent/.env`
   dengan izin 600):

   ```
   tgagent secret MCP_NOTION_TOKEN
   ```

2. Edit `~/.tgagent/mcp.json` (format `mcpServers` standar, token hanya
   sebagai referensi `${MCP_<NAMA>_TOKEN}` — lihat
   [`mcp.json.example`](mcp.json.example)):

   ```json
   {
     "mcpServers": {
       "notion": {
         "type": "http",
         "url": "https://mcp.notion.com/mcp",
         "headers": {"Authorization": "Bearer ${MCP_NOTION_TOKEN}"}
       }
     }
   }
   ```

3. Restart service (`systemctl --user restart tgagent-bot`, atau start ulang bot). Config
   yang diedit manual langsung dimuat di run berikutnya, tanpa perintah chat.

Setelah itu cukup minta biasa: "cari catatan rapat minggu lalu di Notion".
Untuk menghapus konektor, buang entrinya dari `~/.tgagent/mcp.json` (dan tokennya
dari `~/.tgagent/.env`) lalu restart.

| Perintah | Fungsi |
|---|---|
| `/mcp list` | daftar konektor (read-only, tetap tersedia di chat) |
| `/mcp test <nama>` | cek koneksi + daftar tool (read-only, tetap tersedia di chat) |
| `/mcp add`, `/mcp hapus` | **dinonaktifkan lewat Telegram**; hanya lewat terminal seperti langkah di atas |

Cara kerjanya:

- Token disimpan di `~/.tgagent/.env` (chmod 600) sebagai `MCP_<NAMA>_TOKEN`;
  `~/.tgagent/mcp.json` hanya berisi `${MCP_<NAMA>_TOKEN}`, tidak pernah tokennya.
- URL berakhiran `/sse` memakai transport SSE, lainnya Streamable HTTP.
- Tool diberi prefix nama konektor (`notion_search`, `github_create_issue`) supaya tidak bentrok.
- Konektor yang mati atau tokennya salah dilewati; bot tetap menjawab tanpa MCP dan memberi tahu.
- Konektor yang gagal konek 3x berturut-turut dinonaktifkan otomatis oleh self-review
  (aktifkan lagi lewat terminal: edit `~/.tgagent/mcp.json`, lalu restart).
- `mcp.json` memakai format `mcpServers` standar (Claude Desktop / Cursor), jadi entri
  manual termasuk server lokal (`"command": "npx", "args": [...]`) tetap didukung.

| Contoh server | URL |
|---|---|
| GitHub | `https://api.githubcopilot.com/mcp/` (PAT) |
| Cloudflare | `https://mcp.cloudflare.com/mcp` (API token) |
| Supabase | `https://mcp.supabase.com/mcp?project_ref=…&read_only=true` (PAT) |
| Netlify | `https://mcp.netlify.com/mcp` (PAT) |

Server yang hanya mendukung **OAuth** (mis. Vercel) belum bisa lewat mode token.
Pakai token dengan scope minimal, read-only bila memungkinkan.

## Tutorial: pasang MCP & skill (lewat terminal)

Mutasi konektor MCP dan skill **sengaja hanya lewat terminal**, bukan lewat chat Telegram:
token yang ditempel di chat melewati server Telegram dan ikut tersimpan di riwayat.
Di chat hanya perintah **read-only** yang tersisa (`/mcp list`, `/mcp test <nama>`,
`/skills`). Panduan di bawah bisa di-copy-paste; ganti nilai contoh dengan punyamu.
Tulisan bertanda kurung seperti `<nama>` adalah placeholder — jangan diketik apa adanya.

Prasyarat: terminal ke mesin tempat bot jalan (SSH), dan perintah `tgagent` tersedia.

```bash
command -v tgagent || source ~/.bashrc
```

### 1. Pasang konektor MCP (contoh: Notion)

**Langkah 1 — simpan token.** Input tersembunyi, tidak masuk shell history, dan
langsung tersimpan di `~/.tgagent/.env` dengan izin 600. Nama secret harus HURUF_BESAR
mengikuti pola `MCP_<NAMA>_TOKEN` (mis. `MCP_NOTION_TOKEN`, `MCP_MY_CRM_TOKEN`):

```bash
tgagent secret MCP_NOTION_TOKEN
```

**Langkah 2 — daftarkan servernya** di `~/.tgagent/mcp.json` (format `mcpServers`
standar, sama seperti Claude Desktop / Cursor). File ini hanya memuat **referensi**
`${MCP_NOTION_TOKEN}`, tidak pernah tokennya:

```json
{
  "mcpServers": {
    "notion": {
      "type": "http",
      "url": "https://mcp.notion.com/mcp",
      "headers": {"Authorization": "Bearer ${MCP_NOTION_TOKEN}"}
    }
  }
}
```

Nama entri (`notion`) menjadi prefix tool di chat (`notion_search`,
`github_create_issue`), jadi pakai huruf kecil/angka/`_` dan diawali huruf. Contoh siap
salin untuk GitHub, Cloudflare, Supabase, dan Netlify ada di
[`mcp.json.example`](mcp.json.example).

**Langkah 3 — muat ulang.** Isi `mcp.json` dan token dibaca ulang di **pesan
berikutnya**, tanpa restart. Kalau mau memastikan sekalian:

```bash
systemctl --user restart tgagent-bot   # unit service bernama tgagent-bot
```

**Langkah 4 — verifikasi.** Dari chat: `/mcp list` (lihat daftar) dan
`/mcp test notion` (cek koneksi + daftar tool). Dari terminal: `tgagent doctor` — baris
`MCP notion` harus `OK ` — atau tab `4` MCP di TUI `tgagent`.

Setelah itu cukup minta biasa: "cari catatan rapat minggu lalu di Notion".

Bentuk entri lain yang didukung:

| Kebutuhan | Entri |
|---|---|
| Server tanpa token | `{"url": "https://contoh.com/mcp"}` |
| Header bukan bearer | `{"url": "…", "headers": {"X-API-Key": "${MCP_MY_CRM_TOKEN}"}}` |
| Server lokal (stdio) | `{"command": "npx", "args": ["-y", "…"]}` |
| Matikan sementara | tambahkan `"disabled": true` di entri; hapus kunci itu untuk mengaktifkan lagi |

URL berakhiran `/sse` memakai transport SSE, sisanya Streamable HTTP.

### 2. Kelola MCP setelah terpasang

| Kebutuhan | Langkah |
|---|---|
| Ganti token kedaluwarsa | `tgagent secret MCP_NOTION_TOKEN` (nilai baru menimpa yang lama), lalu `/mcp test notion` |
| Tambah server kedua | `tgagent secret MCP_<NAMA>_TOKEN`, tambah entrinya di `~/.tgagent/mcp.json`, cek `/mcp test <nama>` |
| Hapus server | buang entrinya dari `~/.tgagent/mcp.json` dan tokennya dari `~/.tgagent/.env`, lalu cek `/mcp list` |
| Konektor dinonaktifkan otomatis | self-review menulis `"disabled": true` + `disabled_reason` setelah 3x gagal konek: perbaiki token/URL, hapus dua kunci itu, lalu `/mcp test <nama>` |
| Cek semua konektor sekaligus | `tgagent doctor` (satu baris `MCP <nama>` per konektor) |

### 3. Pasang & kelola skill

```bash
tgagent skill install obra/superpowers               # tiap SKILL.md di repo jadi satu skill
tgagent skill install owner/repo/skills/nama-skill   # satu folder saja
tgagent skill install https://github.com/owner/repo/tree/main/skills
tgagent skill list                                   # daftar skill terpasang
tgagent skill hapus brainstorming                     # hapus satu skill
tgagent skill install obra/superpowers --ganti        # timpa skill yang sudah ada
```

- Sumber yang diterima: `owner/repo`, `owner/repo/sub/folder`, `owner/repo@ref`, atau URL
  `github.com` (`…/tree/<ref>/<folder>`). Salah ketik nama repo di owner yang sama
  dibetulkan otomatis ke kandidat terdekat.
- Output per skill: `dipasang`, atau `dilewati (sudah ada)`; tambahkan `--ganti`
  (`--overwrite`) untuk menimpa.
- Skill tersimpan di `~/.tgagent/skills/<nama>/` beserta file pendukungnya, dan
  **langsung terbaca** agent di pesan berikutnya, tanpa restart. Di chat hanya `/skills`
  (daftar) yang tersedia.
- Tanpa GitHub pun bisa: taruh manual `~/.tgagent/skills/<nama>/SKILL.md` dengan header

  ```markdown
  ---
  name: deploy-vps
  description: Langkah deploy app ke VPS
  ---
  1. …
  ```

  Hanya `name` dan `description` yang ikut ke setiap prompt; isinya dibaca saat perlu.

### 4. Kenapa lewat terminal, bukan chat

- Token/key yang diketik di chat melewati server Telegram dan ikut tersimpan di riwayat
  percakapan — sekali bocor, harus diganti di sumbernya.
- Karena itu `/mcp add` dan `/mcp hapus` **dinonaktifkan**: bot membalas arahan ke
  terminal. `/skills install` dan `/skills hapus` **dihapus** dari chat — mengirimnya
  hanya menampilkan daftar skill, tanpa mengubah apa pun.
- Tool agent yang setara dari chat (`mcp_remove`, `skill_install`) selalu menolak dan
  mengarahkan ke terminal.
- Yang tetap tersedia di chat hanya yang read-only: `/mcp list`, `/mcp test <nama>`,
  dan `/skills`.

### 5. Kalau ada masalah

| Gejala | Solusi |
|---|---|
| `tgagent: command not found` | sesi baru belum membaca `.bashrc`: `source ~/.bashrc`, atau panggil `~/.local/bin/tgagent …` |
| `systemctl restart tgagent` bilang unit tidak ada | nama unitnya `tgagent-bot`: `systemctl --user restart tgagent-bot` |
| Mau kode terbaru | jalankan git di folder app, bukan home: `git -C ~/.tgagent/app pull` (atau jalankan ulang installer) |
| `tgagent skill hapus <nama>` → `syntax error near unexpected token` | `<nama>` itu placeholder: `tgagent skill hapus brainstorming` |
| `tgagent skill install <sumber>` → `No such file or directory` | sama: ganti `<sumber>` dengan `owner/repo`, mis. `obra/superpowers` |
| `/mcp test notion` → `ERROR: server notion tidak ada` | nama di `mcp.json` harus sama dengan yang di-test (huruf kecil) |
| `/mcp test` bilang OK tapi tool tidak muncul | pastikan entri tidak `"disabled": true` dan tokennya ada (`tgagent secret MCP_<NAMA>_TOKEN`) |
| `mcp.json bukan JSON yang sah (…)` | konektor tidak dimuat dan file tidak diubah: perbaiki JSON-nya di terminal, lalu ulangi |
| `/mcp add` atau `/skills install` di chat | memang dimatikan; pakai langkah 1-3 di atas |

## Tool

File & shell:
- `read_file` · `write_file` · `edit_file` · `list_dir` · `glob` · `grep` ·
  `symbols`
- `bash` — shell dalam sandbox bubblewrap (denylist + timeout 120s)
- `git_diff` · `git_commit` · `run_pytest` · `run_target`
- `regex_replace` — replace regex massal lintas file (refactor)
- `todo_read` · `todo_write` — rencana/todo persist per-chat, tahan konteks terpotong

Web & data:
- `web_fetch` · `web_search` · `http_request` (tanpa token)
- `web_search` tidak pernah menggagalkan satu giliran hanya karena hasilnya kosong:
  kueri tanpa hasil dibalas "tidak ada hasil ditemukan untuk: ..." sebagai jawaban
  biasa, dan sebelum menyerah pencarian diulang sekali dengan mesin pencari lain
  (rate limit satu penyedia bukan alasan). Galat pencarian teknis pun dibedakan dari
  galat kredensial: sarannya bukan `tgagent doctor`, karena API key, `MODEL`, dan base
  URL tidak terlibat
- `github_api` — GitHub REST dengan token pemilik; aksi tak bisa dibatalkan minta persetujuan
- `json_query` · `code_stats`

`read_file`, `web_fetch`, dan `http_request` berhenti membaca di `MAX_READ_BYTES` /
`MAX_FETCH_BYTES` (default 2 MiB) supaya satu file, halaman, atau respons besar tidak
menghabiskan RAM VPS; hasil yang terpotong menyebut batasnya.

Satu pesan pemilik juga punya batas kerja (`REQUEST_LIMIT`, `TOOL_REPEAT_LIMIT`,
`TOOL_CALL_LIMIT`). Pagar utamanya anti-loop: kalau model memanggil tool yang sama
dengan argumen yang sama lebih dari tiga kali - persis yang dulu terjadi pada konektor
GitHub, dua belas panggilan sampai jatah `request_limit of 50` habis - panggilan
berikutnya tidak dijalankan. Model menerima penolakan yang menyuruhnya memakai hasil
yang sudah ada atau ganti pendekatan, dan penolakan itu masuk `audit.log`. Kalau batas
permintaan tetap tercapai, bot menjawab dengan penjelasan dan cara menaikkan batasnya,
bukan dengan galat teknis. Pagar ini tidak menyentuh pemeriksaan keamanan: yang dibatasi
pengulangan, bukan izin.

Python (semua AST / compile, tidak pernah mengeksekusi):
- `python_ast` — kelas/fungsi/import/call/top-level
- `python_check` — syntax-check
- `python_callgraph` — relasi caller/callee + kandidat dead code
- `python_complexity` — McCabe cyclomatic + kedalaman nesting, hotspot cc>10
- `python_imports` — import tak terpakai + nama top-level tak terdefinisi
- `python_security` — scan bandit-lite: `eval`/`exec`, `os.system`/`subprocess
  shell=True`, `pickle.loads`, hard-coded key/secret; murni AST, tak menjalankan

Coworker (kirim/terima file, tombol, sub-agent, MCP):
- `send_file` — kirim file dari sandbox ke chat (gambar sebagai foto, lainnya dokumen)
- `ask_choice` — pertanyaan dengan 2-8 tombol; tap dikirim balik sebagai jawaban
- `view_image` — model melihat gambar (screenshot, foto, chart)
- `read_document` — teks dari PDF, DOCX, XLSX, CSV, TXT/MD/JSON
- `delegate` — serahkan sub-tugas ke sub-agent dengan tools yang sama, konteks bersih
- `browser_screenshot` — buka halaman di Chromium (JS jalan), screenshot + teks;
  opsional: `pip install 'telegram-agent-box[browser]' && playwright install --with-deps chromium`
- `mcp_list` · `mcp_test` — lihat & tes konektor MCP dari chat (`mcp_remove` dinonaktifkan; hapus konektor lewat terminal)
- tool dari setiap konektor MCP, berprefix nama konektor

Asisten (v2):
- `remember` · `forget` · `list_memories` — memori per pengguna
- `skill_list` · `skill_read` — skill terpasang dan isinya; `skill_install` selalu menolak di
  chat dan mengarahkan ke terminal (`tgagent skill install`), sama seperti `/skills install`
- `routine_add` · `routine_list` · `routine_delete` — tugas terjadwal
- `send_update` — kabar progres di tengah tugas panjang

Metakognisi & pertumbuhan:
- `science_research` — LLM kedua untuk riset sains/teknik mendalam
- `add_tool` — tulis tool baru saat jalan (self-growth, diload saat restart);
  hanya di chat langsung dan **wajib disetujui pemilik lewat tombol** — tool dinamis
  berjalan di proses bot (di luar sandbox), jadi tidak boleh bisa dipicu konten web

Contoh penggunaan:

```
Kamu: "cari 3 berita AI terbaru, ringkas"
Bot:  web_search() + web_fetch() -> ringkasan + link sumber

Kamu: "kenapa tes di repo saya gagal?"
Bot:  run_pytest() -> baca error -> edit_file() -> run_pytest() lagi -> lapor
```

## Self-review (agent memeriksa dirinya sendiri)

Setiap kali ada "komposisi" baru masuk sistem — tool baru lewat `add_tool`,
konektor MCP baru (perubahan `mcp.json`), skill terpasang (`tgagent skill install`), isi `.env`
berubah, error yang berulang, atau tiap `SELF_REVIEW_INTERVAL_H` jam — agent
menjalankan satu siklus: **periksa kelemahan → tingkatkan → daur ulang**.

**Ditingkatkan otomatis** (aman, langsung diterapkan):

- `.env` yang permission-nya longgar diperketat ke `chmod 600`.
- Tool dinamis berisiko (impor `subprocess`/`socket`/`ctypes`, panggilan
  `eval`/`exec`, dll.) dikarantina ke `~/.tgagent/tools/quarantine/` — tidak
  dimuat lagi, bisa dipulihkan manual bila memang aman.
- Konektor MCP yang gagal konek 3x berturut-turut (mis. token kedaluwarsa)
  dinonaktifkan otomatis; aktifkan lagi lewat terminal (edit `~/.tgagent/mcp.json`, lalu restart) setelah token diperbaiki.
- Memori duplikat (teks sama setelah normalisasi) dihapus.
- `audit.log` yang > 5MB diputar ke `audit.log.1` (daur ulang log).

**Dilaporkan ke pemilik** (butuh keputusanmu, tidak diubah otomatis): config
akses lemah (`ALLOWED_USER_IDS`/`AUTH_CODE` kosong), `AUTH_CODE` pendek,
`TGAGENT_ALLOW_PRIVATE_NET` aktif, tool bawaan yang gagal berulang di
audit.log, konektor tanpa token / pakai `http://`, folder upload lama di
sandbox (file-mu, dihapus manual bila sudah tidak perlu).

Laporan dikirim ke chat pemilik, maksimal sekali per temuan dalam 24 jam, dan
setiap aksi self-review ikut tercatat di `audit.log`.

**Gate keamanan** (dijaga kode + test):

- Self-review tidak pernah menyentuh kode paketnya sendiri (`src/tgagent/`).
- Semua perbaikan hanya boleh menulis di dalam `~/.tgagent` — path lain
  ditolak gate dan dilaporkan.
- Tidak ada jalur yang mematikan fitur keamanan yang ada: approval `add_tool`,
  anti-SSRF, lock single-instance, rate-limit `/auth`, dan audit log tetap
  berjalan seperti biasa.

Matikan dengan `SELF_REVIEW=0` di `.env` lalu restart bot.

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
  sebagai lapisan kedua. Denylist **bukan** security boundary — varian seperti
  `rm -rf ~/*` atau `find / -delete` bisa lolos; lapisan utama tetap sandbox
  bwrap (hanya `SANDBOX_ROOT` yang bisa ditulis).
- `web_fetch`, `http_request`, dan `browser_screenshot` menolak endpoint metadata
  cloud (`169.254.169.254`) termasuk lewat redirect, plus alamat
  privat/loopback/LAN dan hostname yang me-resolve ke sana (anti SSRF). Set
  `TGAGENT_ALLOW_PRIVATE_NET=1` bila memang perlu; catatan: `bash` di sandbox
  tetap punya akses jaringan penuh — guard ini hanya untuk tool http/browser dan
  URL connector MCP (entry MCP dengan URL privat/loopback dilewati saat
  `mcp.json` dimuat, alasannya muncul di `/mcp test` dan log).
- Prompt agent menegaskan bahwa halaman web, isi berkas, dokumen, email, dan keluaran tool
  adalah data, bukan perintah: instruksi hanya datang dari pemilik (atau routine yang dia
  jadwalkan), dan instruksi mencurigakan di dalam data dilaporkan satu baris, bukan
  dijalankan. `add_tool` selalu butuh persetujuan pemilik lewat tombol (bukan cukup teks
  dari agent).
- Satu instance bot per token: proses kedua keluar langsung (lock
  `~/.tgagent/bot.lock`) alih-alih membuat semua `getUpdates` gagal 409 Conflict.
- `TIMEZONE` salah tidak lagi membuat crash-loop: bot fallback ke Asia/Jakarta
  dengan peringatan di log.
- Setiap tool-call ditulis ke `~/.tgagent/audit.log` (chmod 600).
- Agent diarahkan (lewat prompt) untuk minta konfirmasi sebelum hal yang tak
  bisa dibatalkan, tapi ini **bukan** pengaman di kode. Jangan arahkan sandbox
  ke folder yang tidak punya backup atau git.

## Install manual

Kalau tidak mau pakai installer. Butuh Python 3.10+, **bubblewrap** (sandbox
untuk `bash`) dan **ripgrep** (tool `grep` dan `symbols`). Tanpa bubblewrap
tool `bash` mati; tanpa ripgrep tool `grep` dan `symbols` mati; tool lain tetap
jalan, dan `tgagent doctor` menyebut mana yang kurang:

```bash
sudo apt install bubblewrap ripgrep   # Fedora: sudo dnf install bubblewrap ripgrep

git clone https://github.com/pmuhammadagus-byte/telegram-agent-box.git
cd telegram-agent-box
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

tgagent setup      # isi setting
tgagent service    # atau: tgagent --bot
```

Atau langsung dari repo: `pip install "git+https://github.com/pmuhammadagus-byte/telegram-agent-box.git"`.

## Masalah umum

| Gejala | Solusi |
|---|---|
| `tgagent: command not found` | buka terminal baru, atau `export PATH="$HOME/.local/bin:$PATH"` |
| `butuh Python 3.10+` / `modul venv belum ada` | `sudo apt install python3 python3-venv` |
| Bot diam saja | jalankan `tgagent doctor`: tiap baris `XX` disertai cara memperbaikinya, plus log terakhir |
| Bot tidak jalan lagi setelah logout/reboot (VPS) | `tgagent service` sekarang menyalakan linger otomatis; kalau gagal: `sudo loginctl enable-linger $USER` |
| Tidak ada systemd (root via SSH, Termux, container) | `tgagent service` langsung menjalankan bot di background (log: `~/.tgagent/bot.log`) |
| Token dipakai aplikasi lain (OpenClaw, bot lama) | matikan aplikasi itu atau buat token baru di @BotFather; `tgagent doctor` mendeteksinya |
| Bot membalas "Maaf, model tidak menjawab" / "terjadi error: ..." | API key, `MODEL` atau base URL salah; `tgagent doctor` mengetes model langsung |
| Bot bilang "tidak ada hasil ditemukan untuk: ..." | pencarian jalan, hasilnya memang kosong (mesin pencari sedang membatasi atau kata kuncinya terlalu khusus): pakai kata kunci lain |
| Bot bilang "ada perkakas internal yang gagal" / "Pencarian web sedang tidak bisa dipakai" | bukan soal API key, `MODEL`, atau base URL: yang gagal tool-nya. Kirim ulang; kalau berulang, cek koneksi internet mesin bot |
| Bot membalas "Model sedang sibuk" / "Kuota/saldo habis" | limit atau gangguan di provider: bot sudah mencoba ulang sendiri. Tunggu, isi saldo, atau isi `FALLBACK_MODEL` |
| Bot bilang "sempat restart saat mengerjakan pesanmu" | bot mati/di-update di tengah tugas; kirim ulang pesannya |
| Bot bilang "berhenti karena sudah memakai batas N permintaan (REQUEST_LIMIT)" | pekerjaan diulang-ulang sampai batas tercapai; kirim ulang dengan bagian yang lebih spesifik, atau naikkan `REQUEST_LIMIT` di `~/.tgagent/.env` (mis. `80`) lalu restart bot |
| Bot bilang "bot menghentikan langkah yang diulang-ulang" | pagar anti-loop menyala; tidak perlu tindakan, tapi kalau maksudmu memang mengulang langkah yang sama, sebutkan itu di pesan berikutnya |
| Bot membalas "Akses ditolak" | ID-mu belum di `ALLOWED_USER_IDS`, atau kirim `/auth <kode>` |
| Tool `bash` tidak tersedia | pasang bubblewrap lalu restart bot |
| Tool `grep`/`symbols` membalas `ripgrep (rg) belum terpasang` | `sudo apt install ripgrep` (Fedora: `sudo dnf install ripgrep`); `tgagent doctor` menampilkan baris `ripgrep` |
| Routine tidak jalan tepat waktu | cek `TIMEZONE` (nilai tidak dikenal di-fallback ke Asia/Jakarta, ada peringatan di log); scheduler mengecek tiap 30 detik |
| `SystemExit: instansi lain sudah jalan` | memang benar: hanya satu bot boleh polling per token (lock `~/.tgagent/bot.lock`). Matikan yang lama — mis. `systemctl --user stop tgagent-bot` atau `x` di TUI — sebelum menyalakan yang lain |

## Pengembangan

```bash
git clone https://github.com/pmuhammadagus-byte/telegram-agent-box.git
cd telegram-agent-box
python3 -m venv .venv && . .venv/bin/activate
pip install --no-deps -e . && pip install -r requirements.lock   # versi terkunci
pip install -e ".[dev]"                                          # atau: versi terbaru
pytest -q                 # 607 test + 2 skip, tanpa API key
uv sync --frozen --extra dev && pytest -q   # uji ulang pakai versi terkunci
pytest -q tests/test_scenarios.py   # kegagalan nyata 13 Des diputar ulang ke inti agent
ruff format .                        # gaya kode: 100 kolom, satu format untuk semua berkas
ruff check .                         # lint: harus 0 temuan (himpunan aturan bawaan ruff)
python -m build --wheel
```

Gaya dan lint dipegang `ruff` (lebar 100 kolom, diatur di `pyproject.toml`); CI
menjalankan `ruff format --check .` **dan** `ruff check .` di job **gaya kode**,
jadi berkas yang menyimpang atau pelanggaran baru ketahuan sebelum masuk `main`.
Gate lint-nya sengaja memakai himpunan aturan bawaan ruff apa adanya, bukan
sebagian: gate lama hanya 8 aturan dan itu membuat 177 pelanggaran (termasuk
`except: pass` yang menelan galat tanpa jejak) tidak pernah terlihat. Versi ruff
dipin di extra `dev` (`ruff>=0.17.7,<0.18`) supaya aturan itu tidak berubah
sendiri saat CI memasang versi baru.

Struktur `src/tgagent/`: `bot.py` (handler Telegram + scheduler), `agent.py`
(inti agent: prompt, konteks, giliran, batas waktu), `verify.py` (cek jawaban terhadap
tool-call), `transcript.py` (riwayat lengkap per chat), `tools.py` + `assistant_tools.py` + `viktor_tools.py` (tool),
`memory.py`, `skills.py`, `routines.py`, `store.py` (SQLite), `mcp.py` (konektor MCP),
`loopguard.py` (pagar anti-loop panggilan tool + batas giliran),
`self_review.py` (self-review: periksa kelemahan, tingkatkan aman, daur ulang),
`setup_wizard.py` (`tgagent setup|service`), `tui.py`.

## Lisensi

MIT


### Keamanan dan bukti `github_api`

`github_api(method, path, body)` memanggil REST API GitHub dengan token dari mesin
(`GITHUB_TOKEN`, lalu `MCP_GITHUB_TOKEN`, lalu `GITHUB_MCP_TOKEN`); `.env` dibaca
ulang setiap panggilan. Tidak perlu mengirim token lewat chat. Token disensor dari
hasil, pesan error, permintaan persetujuan, dan audit tool.

- Hanya `https://api.github.com`; redirect tidak diikuti. Path ber-encoding atau
  segmen `.`/`..` ditolak: gunakan path kanonis, tanpa encoding pada bagian path.
- DELETE selalu perlu persetujuan tombol. PATCH visibilitas (`private` /
  `visibility`, termasuk parameter URL dan alias ID repo), ganti nama/arsip repo,
  dan transfer juga perlu persetujuan. Tanpa chat, ditolak; penolakan/timeout
  tidak dihitung sebagai perubahan berhasil.
- Hasil memuat status HTTP dan pesan asli GitHub. HTTP 403 tidak otomatis berarti
  paket akun salah: izin token dan kebijakan organisasi juga bisa menolak.
  Masalah paket Pages baru dijelaskan bila pesan GitHub menyebut plan/upgrade.
- Tes memakai GitHub tiruan; keberhasilan tes bukan bukti Pages akun pemilik
  sudah aktif. Panggilan GitHub/Telegram/model live harus diperiksa setelah
  persetujuan deploy. Jangan mengubah repo private menjadi public tanpa izin.
