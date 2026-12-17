#!/usr/bin/env bash
# Install telegram-agent-box in one line:
#   curl -fsSL https://raw.githubusercontent.com/pmuhammadagus-byte/telegram-agent-box/main/install.sh | bash
# Re-run to update: the running bot is restarted on the new version. Env: TGAGENT_DIR
# (default ~/.tgagent/app), TGAGENT_REF (default main), TGAGENT_COMMIT (pin ke satu commit
# SHA; diverifikasi setelah checkout), TGAGENT_SHA256 (sidik jari isi kode yang
# diharapkan dari `git archive`; install berhenti kalau tidak cocok),
# TGAGENT_NO_SETUP=1 to skip the questions,
# TGAGENT_SERVICE=1 to install the service without asking, TGAGENT_REPO (git URL).
set -euo pipefail

REPO="${TGAGENT_REPO:-https://github.com/pmuhammadagus-byte/telegram-agent-box.git}"
DIR="${TGAGENT_DIR:-$HOME/.tgagent/app}"
REF="${TGAGENT_REF:-main}"
COMMIT="${TGAGENT_COMMIT:-}"
EXPECT_SHA="${TGAGENT_SHA256:-}"
BIN="$HOME/.local/bin"

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }
# retry N cmd...: networks on fresh servers drop; try again before giving up.
retry() {
  local n="$1" i=1; shift
  until "$@"; do
    [ "$i" -ge "$n" ] && return 1
    warn "gagal (percobaan $i/$n), coba lagi dalam $((i * 5)) detik..."
    sleep $((i * 5)); i=$((i + 1))
  done
}

# Sidik jari SHA-256. Semua jalur install berasal dari "curl | bash" tanpa
# checksum dari GitHub, jadi tanpa ini tidak ada cara memeriksa bahwa isi kode
# yang mendarat di mesin sama dengan yang diterbitkan: cukup dicetak supaya
# pemilik bisa membandingkan, dan TGAGENT_SHA256 membuat install berhenti
# kalau tidak cocok.
digest() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum | cut -d" " -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 | cut -d" " -f1
  else return 1
  fi
}

# Sidik jari pohon kode yang benar-benar ter-checkout (isi berkas, bukan commit
# SHA): dua pohon dengan isi sama selalu menghasilkan hash sama, jadi nilainya
# bisa dibandingkan antar mesin dan antar rilis.
tree_hash() {
  git -C "$1" archive --format=tar "$(git -C "$1" rev-parse HEAD)" 2>/dev/null | digest
}

command -v git >/dev/null || die "git belum ada. Pasang: sudo apt install git"
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "python3 belum ada. Pasang: sudo apt install python3 python3-venv"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' \
  || die "butuh Python 3.10+, ada $("$PY" -V)"
"$PY" -c 'import venv, ensurepip' 2>/dev/null \
  || die "modul venv belum ada. Pasang: sudo apt install python3-venv"

if ! command -v bwrap >/dev/null; then
  warn "bubblewrap belum terpasang: tool bash agent akan MATI (tool lain tetap jalan)."
  warn "Pasang: sudo apt install bubblewrap   (Fedora: sudo dnf install bubblewrap)"
fi

UPDATE=0
# Tool grep dan symbols memanggil ripgrep; tanpa rg keduanya tidak jalan sama
# sekali. Sama seperti bubblewrap: peringatan, bukan alasan membatalkan install.
if ! command -v rg >/dev/null; then
  warn "ripgrep (rg) belum terpasang: tool grep dan symbols tidak akan jalan."
  warn "Pasang: sudo apt install ripgrep   (Fedora: sudo dnf install ripgrep; macOS: brew install ripgrep)"
fi

if [ -d "$DIR/.git" ]; then
  UPDATE=1
  say "update $DIR"
  retry 3 git -C "$DIR" fetch -q origin "$REF" \
    || die "gagal mengambil update dari GitHub (cek internet server), lalu jalankan ulang perintah install"
  # Local edits to the app folder used to stop the update (pull --ff-only).
  # Keep them in a stash, then match the published version exactly.
  if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
    git -C "$DIR" -c user.name=tgagent -c user.email=tgagent@localhost \
      stash push -q -m "tgagent update $(date +%Y-%m-%d_%H%M%S)"
    warn "perubahan lokal di $DIR disimpan: git -C $DIR stash list"
  fi
  git -C "$DIR" checkout -q -B "$REF" FETCH_HEAD
else
  if [ -e "$DIR" ] && [ -n "$(ls -A "$DIR" 2>/dev/null)" ]; then
    BAK="$DIR.bak-$(date +%Y%m%d%H%M%S)"
    warn "$DIR ada tapi bukan instalasi git; dipindah ke $BAK"
    mv "$DIR" "$BAK"
  fi
  say "clone ke $DIR"
  mkdir -p "$(dirname "$DIR")"
  rm -rf "$DIR"
  retry 3 git clone -q --branch "$REF" "$REPO" "$DIR" \
    || die "gagal clone $REPO (cek internet server / nama branch $REF)"
fi

# TGAGENT_COMMIT memaku kode ke satu commit yang sudah kamu tentukan sendiri,
# bukan ke ujung branch yang bisa berubah kapan saja. Setelah checkout, HEAD
# diperiksa: kalau bukan commit itu, install berhenti sebelum memasang apa pun.
if [ -n "$COMMIT" ]; then
  say "pin ke commit $COMMIT"
  git -C "$DIR" fetch -q origin "$COMMIT" \
    || die "commit $COMMIT tidak ada di $REPO"
  git -C "$DIR" checkout -q --detach "$COMMIT"
  HEAD_SHA="$(git -C "$DIR" rev-parse HEAD)"
  [ "$HEAD_SHA" = "$COMMIT" ] \
    || die "checkout tidak sesuai: minta $COMMIT, dapat $HEAD_SHA"
fi
if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
  warn "$DIR masih punya perubahan lokal setelah checkout; isi kode tidak lagi sama dengan rilis"
fi
FINGERPRINT="$(tree_hash "$DIR" || true)"
if [ -n "$FINGERPRINT" ]; then
  say "kode terpasang: $(git -C "$DIR" rev-parse --short HEAD) (ref $REF)"
  say "sidik jari kode (sha256 isi): $FINGERPRINT"
  if [ -n "$EXPECT_SHA" ]; then
    [ "$FINGERPRINT" = "$EXPECT_SHA" ] \
      || die "sidik jari tidak cocok: diharapkan $EXPECT_SHA, dapat $FINGERPRINT"
    say "sidik jari cocok dengan TGAGENT_SHA256"
  fi
else
  warn "tidak bisa menghitung sidik jari (git archive/sha256sum tidak ada); dilewati"
fi

say "pasang dependensi (venv di $DIR/.venv)"
if [ ! -x "$DIR/.venv/bin/python" ] || ! "$DIR/.venv/bin/python" -c 'import sys' 2>/dev/null; then
  # Missing, or broken by a system Python upgrade: rebuild it.
  rm -rf "$DIR/.venv"
  "$PY" -m venv "$DIR/.venv"
fi
retry 3 "$DIR/.venv/bin/pip" install -q --upgrade pip || warn "pip tidak bisa di-upgrade; lanjut"
# Versi terkunci: requirements.lock diturunkan dari uv.lock, jadi mesin yang
# berbeda memasang kombinasi paket yang sama (bukan "versi terbaru saat itu").
# Tanpa berkas itu (checkout lama), kembali ke pemasangan biasa.
if [ -f "$DIR/requirements.lock" ]; then
  retry 3 "$DIR/.venv/bin/pip" install -q --no-deps -e "$DIR" \
    || die "gagal memasang paket telegram-agent-box (cek ruang disk: df -h), lalu jalankan ulang perintah install"
  say "pasang dependensi terkunci (requirements.lock)"
  retry 3 "$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.lock" \
    || die "gagal memasang dependensi terkunci (cek internet / ruang disk: df -h), lalu jalankan ulang perintah install"
else
  warn "requirements.lock tidak ada di $DIR; memasang versi terbaru yang cocok rentang"
  retry 3 "$DIR/.venv/bin/pip" install -q -e "$DIR" \
    || die "gagal memasang dependensi (cek internet / ruang disk: df -h), lalu jalankan ulang perintah install"
fi

mkdir -p "$BIN"
ln -sf "$DIR/.venv/bin/tgagent" "$BIN/tgagent"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) grep -q '.local/bin' "$HOME/.bashrc" 2>/dev/null \
       || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.bashrc"
     export PATH="$BIN:$PATH" ;;
esac
say "terpasang: $(command -v tgagent)"

# Unit systemd yang sudah terpasang tidak ikut berubah saat kode di-update:
# systemd tetap memakai ExecStart lama sampai filenya ditulis ulang. `tgagent
# restart` menulis ulang unit (ExecStart ter-quote + hardening) lebih dulu, lalu
# me-restart service-nya (atau bot background), jadi versi lama tidak jalan terus.
UNIT="$HOME/.config/systemd/user/tgagent-bot.service"
if [ "$UPDATE" = "1" ] || [ -f "$UNIT" ]; then
  say "restart bot ke versi baru"
  "$DIR/.venv/bin/tgagent" restart || warn "restart gagal; jalankan: tgagent restart"
fi

# Questions read the terminal, not the piped script.
if [ "${TGAGENT_NO_SETUP:-0}" != "1" ] && [ -r /dev/tty ]; then
  tgagent setup < /dev/tty
  ans="${TGAGENT_SERVICE:-}"
  if [ -z "$ans" ]; then
    read -r -p "Jalankan bot sebagai service (hidup terus, auto-restart)? [Y/n] " ans < /dev/tty || ans=n
    case "$ans" in n|N|no|tidak) ans=0 ;; *) ans=1 ;; esac
  fi
  if [ "$ans" = "1" ]; then tgagent service; else say "jalankan manual: tgagent --bot"; fi
else
  say "lewati setup. Lanjutkan dengan: tgagent setup"
fi
if [ "${TGAGENT_NO_SETUP:-0}" != "1" ] && [ -r /dev/tty ]; then
  sleep 3
  say "cek bot (tgagent doctor)"
  tgagent doctor || true
fi
say "selesai. Kirim pesan ke bot-mu di Telegram, atau chat langsung: tgagent (tab 5) / tgagent chat"
