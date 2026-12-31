#!/usr/bin/env bash
# ============================================================================
#  Tabchi — one-line installer (mirza-style)
#
#    bash install.sh                 # install the bot (code from GitHub)
#    bash install.sh --db FILE.tar.gz  # install + restore a DB backup file
#
#  What it does:
#    1. installs python3 + pip (if missing)
#    2. installs pinned python deps
#    3. downloads the code tarball from this repo's latest release
#    4. unpacks to /root/tabchi_new, installs systemd unit + `tabchi` CLI
#    5. optionally restores the DB backup (--db FILE or --token/--db-id)
# ============================================================================
set -euo pipefail

REPO="${TABCHI_REPO:-aboliot/tabchi}"
TARGET="/root/tabchi_new"
DB_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --db) DB_FILE="$2"; shift 2 ;;
    -h|--help) sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
done

C_OK=$'\e[92m'; C_BAD=$'\e[91m'; C_KEY=$'\e[96m'; C_DIM=$'\e[90m'; CR=$'\e[0m'
info(){ printf ' %s==>%s %s\n' "$C_KEY" "$CR" "$*"; }
ok(){   printf ' %s ✔%s %s\n' "$C_OK" "$CR" "$*"; }
warn(){ printf ' %s !%s %s\n' "$C_DIM" "$CR" "$*"; }
die(){  printf ' %s ●%s %s\n' "$C_BAD" "$CR" "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "run as root: sudo bash install.sh"

command -v curl >/dev/null || { apt-get update -qq >/dev/null 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl >/dev/null 2>&1 || true; }
command -v curl >/dev/null || die "curl missing"

command -v python3 >/dev/null || {
  info "installing python3"
  apt-get update -qq >/dev/null 2>&1 || true
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 >/dev/null 2>&1 || true
  command -v python3 >/dev/null || die "apt install python3 failed"
}
PYVER=$(python3 -c 'import sys;print(1 if sys.version_info>=(3,12) else 0)')
[ "$PYVER" = "1" ] || die "python3 >= 3.12 required (found: $(python3 -V 2>&1))"

# ---- deps (pinned) ----
info "installing python dependencies"
PIP=""
if python3 -m pip --version >/dev/null 2>&1; then PIP=(python3 -m pip)
else
  python3 -m ensurepip --upgrade >/dev/null 2>&1 || true
  if python3 -m pip --version >/dev/null 2>&1; then PIP=(python3 -m pip)
  else
    apt-get update -qq >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-pip python3-venv >/dev/null 2>&1 || true
    python3 -m pip --version >/dev/null 2>&1 && PIP=(python3 -m pip) || die "no pip; apt install python3-pip"
  fi
fi
"${PIP[@]}" install --no-input --break-system-packages -q \
  "python-telegram-bot[job-queue]==22.8" "Telethon==1.46.0" "psutil==7.2.2" \
  "pytz==2026.6" "jdatetime==6.1.1" "SQLAlchemy==2.1.9" "requests==2.32.5" \
  "Flask==3.1.3" "APScheduler==3.11.3" "psycopg[binary]==3.2.10" || die "pip install failed"
ok "dependencies"

# ---- download code tarball (latest release) ----
info "downloading tabchi code from GitHub"
API="https://api.github.com/repos/$REPO/releases/latest"
URL=$(curl -fsSL "$API" | python3 -c 'import sys,json;d=json.load(sys.stdin);a=[x for x in d.get("assets",[]) if x["name"].startswith("tabchi_code_")];print(a[0]["browser_download_url"] if a else "")')
[ -n "$URL" ] || die "no tabchi_code_* asset found in $REPO latest release"
curl -fsSL -o /tmp/tabchi_code.tar.gz "$URL" || die "download failed"
info "code tarball: $(du -h /tmp/tabchi_code.tar.gz | cut -f1)"

# ---- unpack ----
if [ -e "$TARGET" ] && [ -n "$(ls -A "$TARGET" 2>/dev/null || true)" ]; then
  if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] && systemctl list-unit-files 2>/dev/null | grep -q '^tabchi-new.service'; then
    info "stopping existing tabchi-new"
    systemctl stop tabchi-new 2>/dev/null || true
  fi
  OLD="$TARGET.old-$(date +%Y%m%d_%H%M%S)"
  info "moving existing install aside -> $OLD"
  mv "$TARGET" "$OLD"
fi
mkdir -p "$TARGET"
tar -xzf /tmp/tabchi_code.tar.gz -C "$TARGET"
chmod 755 "$TARGET"/tabchi_restore.sh "$TARGET"/tabchi_backup.py "$TARGET"/tabchi_restore.py 2>/dev/null || true
[ -f "$TARGET/tabchi_cli" ] && { chmod 755 "$TARGET/tabchi_cli"; install -m 755 "$TARGET/tabchi_cli" /usr/local/bin/tabchi; }
ok "code -> $TARGET"

# ---- systemd ----
if [ -f "$TARGET/tabchi-new.service" ]; then
  sed "s#/root/tabchi_new#$TARGET#g" "$TARGET/tabchi-new.service" > /etc/systemd/system/tabchi-new.service
elif [ ! -f /etc/systemd/system/tabchi-new.service ]; then
  cat > /etc/systemd/system/tabchi-new.service <<UNIT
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
sed -i "s#/root/tabchi_new#$TARGET#g" /etc/systemd/system/tabchi-new.service
mkdir -p /etc/logrotate.d
cat > /etc/logrotate.d/tabchi-new <<LOGR
$TARGET/bot.log {
  daily
  rotate 14
  size 50M
  compress
  delaycompress
  copytruncate
  dateext
  missingok
  notifempty
}
LOGR
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  systemctl daemon-reload
  systemctl enable tabchi-new >/dev/null 2>&1 || true
  ok "systemd unit + logrotate"
else
  warn "no systemd here (container?) — install the unit file, start manually:"
  echo "   cd $TARGET && PYTHONPATH=/usr/local/lib/python3.14/dist-packages python3 Tapchi.py"
fi

if [ -n "$DB_FILE" ]; then
  [ -f "$DB_FILE" ] || die "db file not found: $DB_FILE"
  info "restoring DB from $DB_FILE (code stays as installed)"
  (cd "$TARGET" && python3 "$TARGET/tabchi_restore.py" "$DB_FILE" --apply --no-restart) \
    || die "DB restore failed — see the output above"
  chmod 600 "$TARGET/data/tabchi.db" 2>/dev/null || true
  find "$TARGET/data/sessions" -name '*.session' -type f -exec chmod 600 {} + 2>/dev/null || true
  ok "DB restored"
else
  info "no --db given: start with a fresh DB (or restore later: tabchi import FILE)"
fi

# ---- start ----
mkdir -p "$TARGET/backups" "$TARGET/data"
chmod 600 "$TARGET/data/tabchi.db" 2>/dev/null || true
find "$TARGET/data/sessions" -name '*.session' -exec chmod 600 {} \; 2>/dev/null || true
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  info "starting tabchi-new"
  systemctl restart tabchi-new
  sleep 5
  ST=$(systemctl is-active tabchi-new || true)
  [ "$ST" = "active" ] && ok "service active" || die "service not active: journalctl -u tabchi-new -n 30"
else
  warn "not starting (no systemd)"
fi
echo
printf ' %s✔%s Tabchi installed at %s\n' "$C_OK" "$CR" "$TARGET"
printf '   %s%-12s%s tabchi status   (service, last backup)\n' "$C_DIM" "check:" "$CR"
printf '   %s%-12s%s tabchi backup    (full backup -> /root + Telegram)\n' "$C_DIM" "backup:" "$CR"
printf '   %s%-12s%s tabchi import    (restore a backup)\n' "$C_DIM" "restore:" "$CR"
echo
