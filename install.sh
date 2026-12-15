#!/usr/bin/env bash
# Install telegram-agent-box in one line:
#   curl -fsSL https://raw.githubusercontent.com/pmuhammadagus-byte/telegram-agent-box/main/install.sh | bash
# Re-run to update. Env: TGAGENT_DIR (default ~/.tgagent/app), TGAGENT_REF (default main),
# TGAGENT_COMMIT (pin ke satu commit SHA; diverifikasi setelah checkout),
# TGAGENT_NO_SETUP=1 to skip the questions, TGAGENT_SERVICE=1 to install the service without asking.
set -euo pipefail

REPO="https://github.com/pmuhammadagus-byte/telegram-agent-box.git"
DIR="${TGAGENT_DIR:-$HOME/.tgagent/app}"
REF="${TGAGENT_REF:-main}"
COMMIT="${TGAGENT_COMMIT:-}"
BIN="$HOME/.local/bin"

say()  { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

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

# Tool grep dan symbols memanggil ripgrep; tanpa rg keduanya tidak jalan sama
# sekali. Sama seperti bubblewrap: peringatan, bukan alasan membatalkan install.
if ! command -v rg >/dev/null; then
  warn "ripgrep (rg) belum terpasang: tool grep dan symbols tidak akan jalan."
  warn "Pasang: sudo apt install ripgrep   (Fedora: sudo dnf install ripgrep; macOS: brew install ripgrep)"
fi

if [ -d "$DIR/.git" ]; then
  say "update $DIR"
  git -C "$DIR" fetch -q origin "$REF"
  git -C "$DIR" checkout -q "$REF"
  git -C "$DIR" pull -q --ff-only origin "$REF"
else
  say "clone ke $DIR"
  mkdir -p "$(dirname "$DIR")"
  git clone -q --branch "$REF" "$REPO" "$DIR"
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
say "kode terpasang: $(git -C "$DIR" rev-parse --short HEAD) (ref $REF)"

say "pasang dependensi (venv di $DIR/.venv)"
[ -x "$DIR/.venv/bin/python" ] || "$PY" -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -e "$DIR"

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
# systemd tetap memakai ExecStart lama sampai filenya ditulis ulang. Tulis ulang
# dengan versi baru (ExecStart ter-quote + hardening), lalu restart supaya
# setting barunya benar-benar dipakai.
UNIT="$HOME/.config/systemd/user/tgagent-bot.service"
if [ -f "$UNIT" ]; then
  say "perbarui unit systemd ($UNIT)"
  if tgagent service >/dev/null; then
    if systemctl --user is-active --quiet tgagent-bot.service; then
      systemctl --user restart tgagent-bot.service \
        && say "bot di-restart dengan unit baru" \
        || warn "unit sudah diperbarui; restart manual: systemctl --user restart tgagent-bot"
    fi
  else
    warn "unit tidak diperbarui; jalankan manual: tgagent service"
  fi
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
