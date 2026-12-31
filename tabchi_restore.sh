#!/usr/bin/env bash
# ============================================================================
#  Tabchi bot — single-file restore  (restore.sh)
#
#  Usage on a FRESH server:
#       sudo bash restore.sh tabchi_backup_YYYYmmdd_HHMMSS.tar.gz
#
#  Options:
#       --target DIR     install directory (default /root/tabchi_new)
#       --no-systemd     copy files only, do NOT touch systemd / start the bot
#       --force          allow installing over an existing non-empty install
#                        (the old install is moved aside to DIR.old-<stamp>)
#       --skip-deps      do not install python dependencies
#
#  What it does:
#    1. checks root, python3 >= 3.12, verifies the archive (tar -tzf)
#    2. installs the python dependencies the bot needs
#    3. unpacks code -> DIR, full data/ -> DIR/data (tabchi.db + sessions)
#    4. checks the restored tabchi.db (PRAGMA integrity_check + kv rows)
#    5. installs systemd unit + logrotate, enables and starts the bot
#    6. verifies: service active, exactly one Tapchi.py process,
#       "Application started" in bot.log, and NO new Traceback
#
#  The archive contains the bot token and every account's Telegram session:
#  treat both the archive and DIR as secrets.
# ============================================================================
set -euo pipefail

TARGET="/root/tabchi_new"
NO_SYSTEMD=0
FORCE=0
SKIP_DEPS=0
ARCHIVE=""

die()  { echo "!! $*" >&2; exit 1; }
info() { echo "==> $*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --target)     TARGET="${2:?--target needs a directory}"; shift 2 ;;
    --no-systemd) NO_SYSTEMD=1; shift ;;
    --force)      FORCE=1; shift ;;
    --skip-deps)  SKIP_DEPS=1; shift ;;
    -h|--help)    sed -n '2,30p' "$0"; exit 0 ;;
    -*)           die "unknown option: $1" ;;
    *)            ARCHIVE="$1"; shift ;;
  esac
done

[ -n "$ARCHIVE" ] || die "usage: bash restore.sh <tabchi_backup_*.tar.gz> [--target DIR] [--no-systemd] [--force] [--skip-deps]"
[ -f "$ARCHIVE" ] || die "archive not found: $ARCHIVE"

if [ "$NO_SYSTEMD" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
  die "run as root (sudo bash restore.sh ...) or pass --no-systemd"
fi

command -v python3 >/dev/null || {
  # a truly minimal image may lack python3 entirely: install it (Debian/Ubuntu)
  if command -v apt-get >/dev/null 2>&1; then
    info "python3 missing: installing (apt)"
    apt-get update -qq >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 >/dev/null 2>&1 || true
  fi
  command -v python3 >/dev/null || die "python3 is required (apt install -y python3)"
}
PYVER_OK=$(python3 - <<'EOF'
import sys
print(1 if sys.version_info >= (3, 12) else 0)
EOF
)
[ "$PYVER_OK" = "1" ] || die "python3 >= 3.12 is required (found: $(python3 -V 2>&1))"

info "checking archive"
LIST=$(mktemp /tmp/tabchi_restore_list.XXXXXX)
tar -tzf "$ARCHIVE" > "$LIST" || die "archive is corrupt or not a .tar.gz: $ARCHIVE"
if grep -qx 'tabchi/Tapchi.py' "$LIST"; then HAS_CODE=1; fi
if grep -qx 'data/tabchi.db'  "$LIST"; then HAS_DATA=1; fi
if [ "${HAS_CODE:-0}" != "1" ] && [ "${HAS_DATA:-0}" != "1" ]; then
  die "archive does not contain tabchi/ or data/ — wrong file?"
fi
rm -f "$LIST"

# ---------------------------------------------------------------- 1. deps ----
# pip is often missing on a fresh server (python3-pip not installed), and a
# Debian/Ubuntu python may be "externally managed" (PEP 668). So: locate pip,
# bootstrap it with ensurepip / apt when absent, and always keep a --user-style
# fallback. Never let a missing pip3 abort the restore with "command not found".
PY=python3
PIP_FLAGS=(--no-input --break-system-packages)
ensure_pip() {
  # sets the global array PIPCMD=(...) to the pip invocation, or returns 1.
  # MUST be an array: "python3 -m pip" as a string made bash run `python3 install ...`
  # (and even execute `==` as a command) — that killed the first real restore.
  if python3 -m pip --version >/dev/null 2>&1; then PIPCMD=(python3 -m pip); return 0; fi
  info "pip is missing — bootstrapping it"
  python3 -m ensurepip --upgrade >/dev/null 2>&1 || true
  if python3 -m pip --version >/dev/null 2>&1; then PIPCMD=(python3 -m pip); return 0; fi
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update -qq >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip python3-venv >/dev/null 2>&1 || true
    if python3 -m pip --version >/dev/null 2>&1; then PIPCMD=(python3 -m pip); return 0; fi
  fi
  if command -v pip3 >/dev/null 2>&1; then PIPCMD=(pip3); return 0; fi
  if command -v pip >/dev/null 2>&1; then PIPCMD=(pip); return 0; fi
  return 1
}

if [ "$SKIP_DEPS" -eq 0 ]; then
  info "installing python dependencies"
  PINS=(
    "python-telegram-bot[job-queue]==22.8"
    "Telethon==1.46.0"
    "psutil==7.2.2"
    "pytz==2026.6"
    "jdatetime==6.1.1"
    "SQLAlchemy==2.1.9"
    "requests==2.32.5"
    "Flask==3.1.3"
    "APScheduler==3.11.3"
  )
  PIPCMD=()
  ensure_pip || true
  if [ "${#PIPCMD[@]}" -eq 0 ]; then
    die "no pip available: install it (apt install -y python3-pip) or re-run with --skip-deps"
  fi
  info "pip: ${PIPCMD[*]}"
  DEP_OK=0
  # try: pinned + --break-system-packages
  if "${PIPCMD[@]}" install "${PIP_FLAGS[@]}" "${PINS[@]}" >/tmp/tabchi_restore_pip.log 2>&1; then
    DEP_OK=1
  else
    echo "   pinned install failed, retrying without pins (see /tmp/tabchi_restore_pip.log)"
    # try: unpinned + --break-system-packages
    if "${PIPCMD[@]}" install "${PIP_FLAGS[@]}" \
        "python-telegram-bot[job-queue]>=22.8,<23" \
        "Telethon>=1.40,<2" psutil pytz jdatetime SQLAlchemy requests Flask \
        >/tmp/tabchi_restore_pip.log 2>&1; then
      DEP_OK=1
    else
      echo "   retrying with --user (no system-site write)"
      if "${PIPCMD[@]}" install --no-input --user "${PINS[@]}" >/tmp/tabchi_restore_pip.log 2>&1; then
        DEP_OK=1
        export PYTHONPATH="${HOME}/.local/lib/python3.14/site-packages:${PYTHONPATH:-}"
      fi
    fi
  fi
  if [ "$DEP_OK" -ne 1 ]; then
    cat /tmp/tabchi_restore_pip.log >&2
    die "pip install failed — fix the errors above, or re-run with --skip-deps and install the deps yourself"
  fi
else
  info "skipping dependency install (--skip-deps)"
fi

# ------------------------------------------------------------- 2. extract ----
WORK=$(mktemp -d /tmp/tabchi_restore.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
info "unpacking archive"
tar -xzf "$ARCHIVE" -C "$WORK"

[ -f "$WORK/tabchi/Tapchi.py" ] || die "unpacked archive has no tabchi/Tapchi.py"
[ -f "$WORK/data/tabchi.db" ]  || die "unpacked archive has no data/tabchi.db"

# ------------------------------------------------------------- 3. install ----
if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null || true)" ]; then
  if [ "$FORCE" -ne 1 ]; then
    die "$TARGET already exists and is not empty. Re-run with --force to move it aside and replace it."
  fi
  if [ "$NO_SYSTEMD" -eq 0 ] && command -v systemctl >/dev/null && systemctl list-unit-files 2>/dev/null | grep -q '^tabchi-new.service'; then
    info "stopping running tabchi-new"
    systemctl stop tabchi-new || true
  fi
  OLD="${TARGET}.old-$(date +%Y%m%d_%H%M%S)"
  info "moving existing install aside -> $OLD"
  mv "$TARGET" "$OLD"
fi

info "installing files -> $TARGET"
mkdir -p "$TARGET"
cp -a "$WORK/tabchi/." "$TARGET/"

# keep the per-file history folders the bot writes into
mkdir -p "$TARGET/data" "$TARGET/backups"

if [ "${HAS_DATA:-0}" = "1" ]; then
  info "restoring data/ (db snapshot, sessions, photos, logs)"
  rm -rf "$TARGET/data"
  cp -a "$WORK/data" "$TARGET/data"
  rm -f "$TARGET/data/tabchi.db-wal" "$TARGET/data/tabchi.db-shm"
  chmod 600 "$TARGET/data/tabchi.db" 2>/dev/null || true
  find "$TARGET/data/sessions" -name '*.session' -type f -exec chmod 600 {} + 2>/dev/null || true
else
  info "code-only archive: data/ left untouched"
  mkdir -p "$TARGET/data" "$TARGET/backups"
fi

# the backup/restore tooling itself
[ -f "$WORK/restore.sh" ] && cp -a "$WORK/restore.sh" "$TARGET/tabchi_restore.sh" && chmod 755 "$TARGET/tabchi_restore.sh"
if [ -f "$TARGET/tabchi_backup.py" ]; then
  chmod 755 "$TARGET/tabchi_backup.py" || true
fi

# never leave a symlink to another machine's python in the install
[ -L "$TARGET/python-bot" ] && rm -f "$TARGET/python-bot"
ln -sfn "$(command -v python3)" "$TARGET/python-bot"

# ------------------------------------------------------ 4. verify the data ----
if [ "${HAS_DATA:-0}" = "1" ]; then
  info "verifying restored tabchi.db"
  python3 - "$TARGET/data/tabchi.db" <<'EOF'
import sqlite3, sys
path = sys.argv[1]
conn = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
try:
    ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
    print("   integrity_check:", ok)
    if ok != "ok":
        raise SystemExit("integrity_check failed: %s" % ok)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    print("   tables:", ", ".join(tables))
    try:
        rows = conn.execute("SELECT COUNT(*) FROM kv").fetchone()[0]
        print("   kv rows:", rows)
    except Exception as exc:
        print("   (no kv table: %s)" % exc)
finally:
    conn.close()
EOF

  SESSIONS=$(find "$TARGET/data/sessions" -name '*.session' -type f 2>/dev/null | wc -l)
  echo "   session files: $SESSIONS"
fi

# compile check so a broken copy never reaches systemd
info "syntax-checking python modules"
( cd "$TARGET" && python3 -m py_compile *.py ) || die "python syntax check failed in $TARGET"

# server management menu (tabchi install / backup / import / status) — mirza-style
# (only for the real install dir: a sandbox target must not overwrite the live command)
if [ -f "$WORK/tabchi_cli" ] && [ -d /usr/local/bin ] && { [ "$TARGET" = "/root/tabchi_new" ] || [ "${TABCHI_ALLOW_OTHER_UNIT:-0}" = "1" ]; }; then
  sed "s#TARGET=\"\${TABCHI_HOME:-/root/tabchi_new}\"#TARGET=\"\${TABCHI_HOME:-$TARGET}\"#" "$WORK/tabchi_cli" > /usr/local/bin/tabchi
  chmod 755 /usr/local/bin/tabchi
  info "installed management command: tabchi (menu: Install / Backup / Import / Status)"
fi

# -------------------------------------------------------------- 5. systemd ----
if [ "$NO_SYSTEMD" -eq 1 ]; then
  info "skipping systemd (--no-systemd). Files are in $TARGET"
  echo "   start manually: cd $TARGET && PYTHONPATH=/usr/local/lib/python3.14/dist-packages python3 Tapchi.py"
  exit 0
fi

# A non-default target means a test/sandbox install: never let it rewrite the
# machine's real unit (a scratch-path ExecStart took the live bot down once).
if [ "$TARGET" != "/root/tabchi_new" ] && [ "${TABCHI_ALLOW_OTHER_UNIT:-0}" != "1" ]; then
  info "target is not /root/tabchi_new -> not touching systemd (set TABCHI_ALLOW_OTHER_UNIT=1 to override)"
  echo "   start manually: cd $TARGET && PYTHONPATH=/usr/local/lib/python3.14/dist-packages python3 Tapchi.py"
  exit 0
fi

info "installing systemd unit"
if [ -f "$WORK/etc/tabchi-new.service" ]; then
  cp "$WORK/etc/tabchi-new.service" /etc/systemd/system/tabchi-new.service
else
  cat >/etc/systemd/system/tabchi-new.service <<UNIT
[Unit]
Description=Tabchi New Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
WorkingDirectory=$TARGET
Environment=PYTHONPATH=/usr/local/lib/python3.14/dist-packages
ExecStart=/usr/bin/python3 $TARGET/Tapchi.py
Restart=always
RestartSec=5
StandardOutput=append:$TARGET/bot.log
StandardError=append:$TARGET/bot.log

[Install]
WantedBy=multi-user.target
UNIT
fi
# rewrite paths in case the unit was generated for another directory
if [ "$TARGET" != "/root/tabchi_new" ]; then
  sed -i "s#/root/tabchi_new#$TARGET#g" /etc/systemd/system/tabchi-new.service
fi

if [ -f "$WORK/etc/logrotate-tabchi-new" ] && [ -d /etc/logrotate.d ]; then
  sed "s#/root/tabchi_new#$TARGET#g" "$WORK/etc/logrotate-tabchi-new" > /etc/logrotate.d/tabchi-new
fi

systemctl daemon-reload
systemctl enable tabchi-new >/dev/null 2>&1 || true
systemctl restart tabchi-new

info "waiting for the bot to come up"
for i in $(seq 1 20); do
  sleep 2
  if [ -f "$TARGET/bot.log" ] && grep -q "Application started" "$TARGET/bot.log"; then break; fi
done

# -------------------------------------------------------------- 6. verify ----
echo
echo "================ live verification ================"
ACTIVE=$(systemctl is-active tabchi-new 2>/dev/null || true)
echo "service:        ${ACTIVE:-unknown}"
PIDS=$(pgrep -af "Tapchi.py" | grep -v -e bash -e restore.sh | awk '{print $1}' | tr '\n' ' ')
echo "Tapchi pids:    ${PIDS:-none}"
if [ -f "$TARGET/bot.log" ]; then
  if grep -q "Application started" "$TARGET/bot.log"; then
    echo "bot.log:        'Application started' found"
  else
    echo "bot.log:        NO 'Application started' yet — tail -30 $TARGET/bot.log"
  fi
  START=$(grep -n "Application started" "$TARGET/bot.log" | tail -1 | cut -d: -f1 || true)
  if [ -n "${START:-}" ]; then
    ERRS=$(awk -v s="$START" 'NR>s && /Traceback/' "$TARGET/bot.log" | wc -l)
    echo "tracebacks after start: $ERRS"
  fi
fi
echo "install dir:    $TARGET"
echo "sessions:       $SESSIONS"
echo "==================================================="
[ "$ACTIVE" = "active" ] || { echo "!! service is not active: journalctl -u tabchi-new -n 50" >&2; exit 1; }
echo "DONE."
