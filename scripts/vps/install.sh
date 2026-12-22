#!/usr/bin/env bash
# Installs or updates WaBotEve and its web panel as systemd services on Debian (run as root).
#   bash install.sh wabot-export.wabot.zip   first install: imports settings, token and database
#   bash install.sh                          update: new code only, data stays as it is
#   bash install.sh --public [DOMAIN]        also open the panel to the internet over HTTPS
#   bash install.sh --tailscale-only         close the public panel again (Tailscale only)
# The public/Tailscale choice is remembered for later updates.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
PKG=""
MODE=""
DOMAIN=""
while [ $# -gt 0 ]; do
  case "$1" in
    --public)
      MODE=public
      if [ $# -gt 1 ] && [ "${2#-}" = "$2" ] && [ "${2%.zip}" = "$2" ]; then DOMAIN="$2"; shift; fi
      ;;
    --tailscale-only) MODE=tailscale ;;
    *) PKG="$1" ;;
  esac
  shift
done
APP=/opt/wabot
DATA=/var/lib/wabot
ETC=/etc/wabot
SETTINGS=/etc/wabot/bot
PANEL_PORT=8787
# Audit 6 (6D-5): the domain goes into the Caddyfile and the HTTPS check, so it must be a
# plain public host name (letters, digits, hyphens, at least one dot), nothing Caddy could
# read as more configuration.
valid_domain() {
  # [[ =~ ]] and not grep: grep would pass a value with a newline if one line matches.
  local re='^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$'
  [ "${#1}" -le 253 ] && [[ $1 =~ $re ]]
}
# The build backend for `pip install` of the bot itself, pinned like requirements.txt (6D-4).
SETUPTOOLS="setuptools==80.9.0"

[ "$(id -u)" = 0 ] || { echo "Run this as root."; exit 1; }
if [ -n "$DOMAIN" ] && ! valid_domain "$DOMAIN"; then
  echo "Not a valid domain name: $DOMAIN"; exit 1
fi
[ -f WaBotEve-src.zip ] || { echo "WaBotEve-src.zip is missing next to install.sh."; exit 1; }
if [ -n "$PKG" ]; then
  PKG="$(readlink -f "$PKG")"
  [ -f "$PKG" ] || { echo "Package not found: $PKG"; exit 1; }
fi

echo "== System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv unzip curl ufw unattended-upgrades >/dev/null
# Security updates from Debian install themselves every day (audit 2026-12-16).
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT
id wabot >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin wabot

# Audit 4 (D-4): the new code and its own venv are prepared next to the old ones while the
# bot still runs; the services stop only for the swap. Audit 5 (5D-2): the previous code
# stays in app.old/venv.old until the update has gone through (COMMITTED=1, after the bot was
# started). If anything fails before that, finish() puts the previous code back, whatever
# step failed, and starts again what was running.
TMP=""
RUNNING=""
BOT_WAS_RUNNING=0
SWAPPED=0
COMMITTED=0
# finish() may run after the SSH connection dropped: a failed echo must not stop it (5D-1).
say() { echo "$@" 2>/dev/null || true; }
# The panel database as it was before the new code: a newer version of it stays closed to the
# previous code. SQLite keeps the version (user_version) in bytes 60-63 of the file.
PANEL_DB="$DATA/panel/panel.sqlite3"
db_version() { od -An -tx1 -j60 -N4 "$1" 2>/dev/null; }
finish() {
  status=$?
  set +e
  trap - EXIT
  # Nothing interrupts putting things back: not a second Ctrl+C, not a dead terminal.
  trap '' HUP INT TERM PIPE
  [ -n "$TMP" ] && rm -rf "$TMP"
  if [ "$status" != 0 ] && [ "$COMMITTED" != 1 ]; then
    if [ -e "$APP/app.old" ] || [ -e "$APP/venv.old" ]; then
      say "== The update failed: putting the previous version back" >&2
      # The new code may already run (the panel is started before the bot): stop it first.
      if [ "$SWAPPED" = 1 ]; then
        for unit in wabot-panel wabot; do systemctl stop "$unit" >/dev/null 2>&1; done
      fi
      for part in app venv; do
        if [ -e "$APP/$part.old" ]; then
          rm -rf "$APP/$part.failed"
          [ -e "$APP/$part" ] && mv "$APP/$part" "$APP/$part.failed"
          # Never mv into an existing folder: app.old would land inside app.
          [ -e "$APP/$part" ] || mv "$APP/$part.old" "$APP/$part"
          rm -rf "$APP/$part.failed"
        fi
      done
      # Only when the new code changed its version: else what was written since then stays.
      if [ "$SWAPPED" = 1 ] && [ -e "$APP/db.old/panel.sqlite3" ] \
        && [ "$(db_version "$PANEL_DB")" != "$(db_version "$APP/db.old/panel.sqlite3")" ]; then
        rm -f "$PANEL_DB" "$PANEL_DB-wal" "$PANEL_DB-shm"
        cp -p "$APP/db.old"/* "$DATA/panel/"
      fi
    fi
    rm -rf "$APP/db.old"
    if [ -n "$RUNNING" ]; then
      say "== Starting again what was running ($RUNNING)" >&2
      for unit in $RUNNING; do systemctl start "$unit" >/dev/null 2>&1; done
    fi
  fi
  exit "$status"
}
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

echo "== Bot code"
install -d -m 755 "$APP"
# A run cut off in the middle of the swap may have left only app.old: that is the code that
# worked, so it comes back first, and app.old is never removed while it is the only copy.
for part in app venv; do
  if [ -e "$APP/$part.old" ] && [ ! -e "$APP/$part" ]; then mv "$APP/$part.old" "$APP/$part"; fi
done
rm -rf "$APP/unpack" "$APP/app.new" "$APP/venv.new" "$APP/app.old" "$APP/venv.old" \
  "$APP/app.failed" "$APP/venv.failed" "$APP/db.old"
unzip -q WaBotEve-src.zip -d "$APP/unpack"
mv "$APP/unpack"/* "$APP/app.new"
rm -rf "$APP/unpack"
python3 -m venv "$APP/venv.new"
# -P below needs Python 3.11 (so does the bot): refuse before anything is stopped.
"$APP/venv.new/bin/python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11 or newer is needed (python3 is older)."; exit 1; }
# python -m pip, not bin/pip: the venv is renamed below and bin/pip keeps the old path.
"$APP/venv.new/bin/python" -m pip install -q --disable-pip-version-check -r "$APP/app.new/requirements.txt"
# Audit 6 (6D-4): no build isolation, which would fetch the newest setuptools from PyPI and
# run it as root on every update; the pinned one is installed into the new venv instead.
"$APP/venv.new/bin/python" -m pip install -q --disable-pip-version-check "$SETUPTOOLS"
"$APP/venv.new/bin/python" -m pip install -q --disable-pip-version-check --no-deps "$APP/app.new" \
  --no-build-isolation

# An update leaves a bot the admin stopped on purpose stopped (5D-5).
UPDATE=0
[ -e /etc/systemd/system/wabot.service ] && UPDATE=1
# Stop to swap: a dropped SSH connection must not cut this short (5D-1). Every unit is
# stopped, whatever its state: a bot waiting to restart after a crash is "activating", not
# "active", and would otherwise start on half-swapped code (5D-4). The path unit goes too, so
# no panel request starts the bot in between.
trap '' HUP
for unit in wabot-panel wabot-control.path wabot; do
  state="$(systemctl show -p ActiveState --value "$unit" 2>/dev/null || true)"
  case "$state" in
    active | activating | reloading)
      say "== Stopping $unit"
      RUNNING="$RUNNING $unit"
      [ "$unit" = wabot ] && BOT_WAS_RUNNING=1
      systemctl stop "$unit"
      ;;
    *) systemctl stop "$unit" >/dev/null 2>&1 || true ;;
  esac
done
if [ -e "$PANEL_DB" ]; then
  (umask 077 && mkdir -p "$APP/db.old")
  for part in "$PANEL_DB" "$PANEL_DB-wal"; do
    if [ -e "$part" ]; then cp -p "$part" "$APP/db.old/"; fi
  done
fi
if [ -e "$APP/app" ]; then mv "$APP/app" "$APP/app.old"; fi
mv "$APP/app.new" "$APP/app"
if [ -e "$APP/venv" ]; then mv "$APP/venv" "$APP/venv.old"; fi
mv "$APP/venv.new" "$APP/venv"
SWAPPED=1
trap 'exit 129' HUP

# The token stays root-only in $ETC; settings the panel may edit live in $SETTINGS.
install -d -m 750 -o root -g wabot "$ETC"
install -d -m 770 -o root -g wabot "$SETTINGS"
if [ -f "$ETC/config.json" ] && [ ! -f "$SETTINGS/config.json" ]; then
  mv "$ETC/config.json" "$SETTINGS/config.json"
fi
# install -d follows a symlink and would chown its target: the wabot user owns $DATA (audit 3).
[ -L "$DATA/panel" ] && rm -f -- "$DATA/panel"
install -d -m 750 -o wabot -g wabot "$DATA" "$DATA/panel"

# Panel mode: public (HTTPS through Caddy) or Tailscale only, remembered in $ETC/panel-domain.
if [ "$MODE" = tailscale ]; then
  rm -f "$ETC/panel-domain"
elif [ "$MODE" = public ]; then
  [ -n "$DOMAIN" ] || DOMAIN="$(cat "$ETC/panel-domain" 2>/dev/null || hostname -f)"
  valid_domain "$DOMAIN" || {
    echo "Not a valid public domain name: $DOMAIN. Run: bash install.sh --public panel.example.com"
    exit 1
  }
  echo "$DOMAIN" > "$ETC/panel-domain"
fi
DOMAIN="$(cat "$ETC/panel-domain" 2>/dev/null || true)"
if [ -n "$DOMAIN" ] && ! valid_domain "$DOMAIN"; then
  echo "$ETC/panel-domain holds no valid domain name. Run install.sh with --public DOMAIN."
  exit 1
fi

cat > /usr/local/bin/wabot-cli <<'CLI'
#!/usr/bin/env bash
# Bot commands as the wabot user: check, sync, backup, restore FILE,
# panel-user NAME [--admin], panel-users, panel-password (the admin account).
set -euo pipefail
export CONFIG_PATH=/etc/wabot/bot/config.json DATABASE_PATH=/var/lib/wabot/bot.sqlite3
export PANEL_AUTH_PATH=/etc/wabot/bot/panel-auth.json
cd /var/lib/wabot
# Audit 4: -P keeps the wabot-writable working folder off sys.path (D-1), and the command
# never gets root's terminal as its own (TIOCSTI, D-2): a new pty when typing at a terminal,
# otherwise a new session without a controlling terminal.
as_wabot() {
  if [ -t 0 ]; then
    case "$(runuser --help 2>&1)" in
      *--pty*) exec runuser --pty -u wabot -- "$@" ;;
    esac
  fi
  if [ -t 0 ] || [ -t 1 ] || [ -t 2 ]; then
    exec setsid --wait runuser -u wabot -- "$@"
  fi
  exec runuser -u wabot -- "$@"
}
case "${1:-}" in
  panel-user) shift; as_wabot /opt/wabot/venv/bin/python -P -m wabot.panel user "$@" ;;
  panel-users) as_wabot /opt/wabot/venv/bin/python -P -m wabot.panel users ;;
  panel-password) as_wabot /opt/wabot/venv/bin/python -P -m wabot.panel user admin --admin ;;
esac
# Audit 5 (5D-6): wabot.env is read as data, never run as a script by root. Only the
# variables the bot knows are taken over, each value as written (one pair of quotes removed,
# as systemd does for the service).
cr="$(printf '\r')" q="'"
if [ -f /etc/wabot/wabot.env ]; then
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%"$cr"}"
    case "$line" in
      DISCORD_TOKEN=* | LOG_LEVEL=* | BACKUP_DIR=* | OFFSITE_BACKUP_DIR=*)
        value="${line#*=}"
        case "$value" in
          \"*\") value="${value#\"}"; value="${value%\"}" ;;
          "$q"*"$q") value="${value#"$q"}"; value="${value%"$q"}" ;;
        esac
        export "${line%%=*}=$value"
        ;;
    esac
  done < /etc/wabot/wabot.env
fi
as_wabot /opt/wabot/venv/bin/python -P -m wabot "$@"
CLI
chmod 755 /usr/local/bin/wabot-cli

if [ -n "$PKG" ]; then
  echo "== Importing settings, token and database from the package"
  TMP="$(mktemp -d)"  # removed by finish()
  unzip -q "$PKG" -d "$TMP"
  [ -f "$TMP/config.json" ] || { echo "This is not a Wabot export package."; exit 1; }
  install -m 640 -o wabot -g wabot "$TMP/config.json" "$SETTINGS/config.json"
  if [ -f "$TMP/credentials.json" ]; then
    (
      umask 077
      python3 - "$TMP/credentials.json" "$ETC/wabot.env" <<'PY'
import json, re, sys
token = json.load(open(sys.argv[1], encoding="utf-8")).get("discord_token") or ""
if not isinstance(token, str):
    token = ""
token = token.strip()
if not token:
    sys.exit("The package has no bot token.")
# Audit 5 (5D-6): one line of token characters only, nothing a shell or systemd could read
# as more than the value.
if not re.fullmatch(r"[A-Za-z0-9._-]+", token):
    sys.exit("The bot token in the package is not valid: export the package again.")
with open(sys.argv[2], "w", encoding="utf-8") as env:
    env.write(f"DISCORD_TOKEN={token}\n")
PY
    )
    chmod 600 "$ETC/wabot.env"
    rm -f "$TMP/credentials.json"
  fi
  if [ -f "$TMP/bot.sqlite3" ]; then
    if [ -f "$DATA/bot.sqlite3" ]; then
      cp -p --remove-destination "$DATA/bot.sqlite3" "$DATA/bot.sqlite3.before-import-$(date +%Y%m%d-%H%M%S)"
    fi
    chgrp -R wabot "$TMP"
    chmod 750 "$TMP"
    chmod 640 "$TMP/bot.sqlite3"
    rm -f "$DATA/bot.sqlite3.running"
    # Same as the launcher import: past-due reminders are skipped, statistics stay.
    wabot-cli restore "$TMP/bot.sqlite3"
  fi
fi

[ -f "$SETTINGS/config.json" ] || { echo "No settings yet: run install.sh with your export package."; exit 1; }
[ -f "$ETC/wabot.env" ] || { echo "No bot token yet: run install.sh with your export package."; exit 1; }
# -h: the wabot user can write in $SETTINGS, so never follow a symlink as root (audit 3).
chown -h wabot:wabot "$SETTINGS/config.json"

# The key of the EVE logins in the panel database (panel_esi.py), made once and kept. The
# nightly backup leaves it out: without it the stored logins are of no use to anyone.
if [ ! -s "$ETC/esi.key" ]; then
  (umask 077; head -c 32 /dev/urandom | base64 > "$ETC/esi.key")
  echo "Made a new key for the EVE logins. Characters connected with another key have to log in again."
fi
chown root:wabot "$ETC/esi.key"
chmod 640 "$ETC/esi.key"

echo "== Checking settings and database"
wabot-cli check

cat > /etc/systemd/system/wabot.service <<'UNIT'
[Unit]
Description=WaBotEve Discord bot
After=network-online.target
Wants=network-online.target
# Audit 5 (5D-3): no start limit. A start backs up the database only when the newest backup
# is a day old (audit 4, E-4), and a restart once a minute rides out a Discord or DNS outage
# of any length instead of giving up after a few minutes.
StartLimitIntervalSec=0

[Service]
Type=simple
User=wabot
Group=wabot
WorkingDirectory=/var/lib/wabot
EnvironmentFile=/etc/wabot/wabot.env
Environment=CONFIG_PATH=/etc/wabot/bot/config.json
Environment=DATABASE_PATH=/var/lib/wabot/bot.sqlite3
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONSAFEPATH=1
ExecStart=/opt/wabot/venv/bin/python -P -m wabot run
Restart=always
RestartSec=60
TimeoutStopSec=60
KillSignal=SIGTERM
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths=/var/lib/wabot
CapabilityBoundingSet=
RestrictSUIDSGID=yes
LockPersonality=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT

if [ -n "$DOMAIN" ]; then
  PANEL_LISTEN="--host 127.0.0.1 --port $PANEL_PORT"
  PANEL_PUBLIC=1
  # Audit 7 (6A-6): the panel's own address from the settings, not from request headers
  # (VAPID `sub` of web push). DOMAIN passed valid_domain above. Empty in Tailscale mode.
  PANEL_ORIGIN="https://$DOMAIN"
else
  # Tailscale only: listen on the Tailscale address alone (audit 4, D-5); the address
  # filter in the panel stays as a second check. Until tailscaled has brought the address
  # up after a reboot, the panel fails to start and systemd retries every 5 s.
  address="$(tailscale ip -4 2>/dev/null | head -1 || true)"
  case "$address" in
    "" | *[!0-9.]*)
      # Never on every address (audit 2026-12-16): without Tailscale the panel is only
      # reachable on this server itself until install.sh runs again.
      echo "Warning: no Tailscale address found; the panel listens on this server only."
      echo "         Run install.sh again once Tailscale is up."
      address=""
      PANEL_LISTEN="--host 127.0.0.1 --port $PANEL_PORT"
      ;;
    *) PANEL_LISTEN="--host $address --port $PANEL_PORT" ;;
  esac
  PANEL_PUBLIC=0
  PANEL_ORIGIN=""
fi
cat > /etc/systemd/system/wabot-panel.service <<UNIT
[Unit]
Description=WaBotEve web panel
After=network-online.target tailscaled.service
Wants=network-online.target

[Service]
Type=simple
User=wabot
Group=wabot
WorkingDirectory=/var/lib/wabot
Environment=CONFIG_PATH=/etc/wabot/bot/config.json
Environment=DATABASE_PATH=/var/lib/wabot/bot.sqlite3
Environment=PANEL_AUTH_PATH=/etc/wabot/bot/panel-auth.json
Environment=PANEL_PUBLIC=$PANEL_PUBLIC
Environment=PANEL_ORIGIN=$PANEL_ORIGIN
Environment=PANEL_ESI_KEY_PATH=/etc/wabot/esi.key
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONSAFEPATH=1
ExecStart=/opt/wabot/venv/bin/python -P -m wabot.panel serve $PANEL_LISTEN
Restart=always
RestartSec=5
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ReadWritePaths=/etc/wabot/bot /var/lib/wabot
CapabilityBoundingSet=
RestrictSUIDSGID=yes
LockPersonality=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
RestrictNamespaces=yes
RestrictRealtime=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallErrorNumber=EPERM
UMask=0077

[Install]
WantedBy=multi-user.target
UNIT

# The panel asks for start/stop/restart by writing a file; only this root helper acts on it.
# Audit 3 (H1): the panel folder belongs to the wabot user, so nothing in it is trusted. The
# old helper's `mv -f request request.taking` followed a planted symlink (a way to root).
# Audit 4 (D-6): moving the request out to a root folder crosses the service's bind mounts
# (EXDEV), so mv copied it, a whole planted folder too, as root. Now the request is read in
# place: only a plain file, opened without following a symlink and without waiting on a FIFO
# (dd nofollow,nonblock, so a swap after the test changes nothing), and at most 64 bytes.
cat > /usr/local/sbin/wabot-control <<'CTL'
#!/usr/bin/env bash
panel=/var/lib/wabot/panel
cd -- "$panel" 2>/dev/null || exit 0
# A symlinked panel folder (to /etc, say) is refused: we must be in the real one.
[ "$(pwd -P)" = "$panel" ] || exit 0
request=request
[ -e "$request" ] || [ -L "$request" ] || exit 0
action=""
if [ -f "$request" ] && [ ! -L "$request" ]; then
  action="$(timeout 5 dd if="$request" iflag=nofollow,nonblock bs=64 count=1 2>/dev/null | tr -cd 'a-z')"
fi
# GNU rm -r never follows a symlink and stays on this file system.
rm -rf --one-file-system -- "$request"
case "$action" in
  # A start from the panel also clears a crash-loop stop (StartLimitBurst of wabot.service).
  start|restart) systemctl reset-failed wabot.service >/dev/null 2>&1; exec systemctl "$action" wabot.service ;;
  stop) exec systemctl stop wabot.service ;;
esac
CTL
chmod 755 /usr/local/sbin/wabot-control
rm -rf --one-file-system -- /var/lib/wabot/panel/request.taking  # left by the old helper
cat > /etc/systemd/system/wabot-control.service <<'UNIT'
[Unit]
Description=Start, stop or restart the bot on a web panel request

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/wabot-control
TimeoutStartSec=120
StateDirectory=wabot-control
StateDirectoryMode=0700
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=-/var/lib/wabot/panel
UNIT
cat > /etc/systemd/system/wabot-control.path <<'UNIT'
[Unit]
Description=Watch for web panel requests

[Path]
PathExists=/var/lib/wabot/panel/request

[Install]
WantedBy=multi-user.target
UNIT

# A full copy every night (audit 2026-12-16): the bot's own backups hold only the database,
# so panel accounts, chat, map notes, push keys, settings and the token were never copied.
# Root only, in /var/backups/wabot, the newest 14 kept. KOPIA_SERWERA.bat on the PC makes
# a fresh one and downloads it.
cat > /usr/local/sbin/wabot-fullbackup <<'FULL'
#!/usr/bin/env bash
# Prints the path of the new archive as its last line.
set -euo pipefail
umask 077
dest=/var/backups/wabot
install -d -m 700 "$dest"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' 0
db=()
if [ -f /var/lib/wabot/bot.sqlite3 ]; then
  # A consistent copy of the live database (SQLite backup API), not the open file.
  python3 -c 'import sqlite3, sys
source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()' /var/lib/wabot/bot.sqlite3 "$tmp/bot.sqlite3"
  db=(-C "$tmp" bot.sqlite3)
fi
if [ -f /var/lib/wabot/panel/panel.sqlite3 ]; then
  # The panel's own database (2.0.0): accounts, logins, chats and the panel's small
  # settings and lists, copied the same way.
  python3 -c 'import sqlite3, sys
source = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
target = sqlite3.connect(sys.argv[2])
source.backup(target)
target.close()
source.close()' /var/lib/wabot/panel/panel.sqlite3 "$tmp/panel.sqlite3"
  db+=(-C "$tmp" panel.sqlite3)
fi
name="$dest/wabot-full-$(date -u +%Y%m%d-%H%M%S).tar.gz"
# Chat photos are left out: up to 2 GB, and they are removed after 30 days anyway.
tar -czf "$name.part" --exclude=var/lib/wabot/panel/chat-images \
  --exclude=var/lib/wabot/panel/map-chat-images --exclude='var/lib/wabot/panel/panel.sqlite3*' \
  --exclude=etc/wabot/esi.key \
  -C / etc/wabot var/lib/wabot/panel "${db[@]}"
mv "$name.part" "$name"
ls -1t "$dest"/wabot-full-*.tar.gz | tail -n +15 | xargs -r rm -f --
echo "$name"
FULL
chmod 700 /usr/local/sbin/wabot-fullbackup
cat > /etc/systemd/system/wabot-fullbackup.service <<'UNIT'
[Unit]
Description=Full WaBotEve backup (database, panel files, settings)

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/wabot-fullbackup
Nice=10
UNIT
cat > /etc/systemd/system/wabot-fullbackup.timer <<'UNIT'
[Unit]
Description=Full WaBotEve backup every night

[Timer]
OnCalendar=*-*-* 03:30:00
RandomizedDelaySec=20min
Persistent=true

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable wabot wabot-panel wabot-control.path >/dev/null 2>&1
systemctl enable --now wabot-fullbackup.timer >/dev/null 2>&1 || true
systemctl restart wabot-control.path

echo "== Firewall"
# The firewall is switched on, not only given rules (audit 2026-12-16). SSH is allowed
# first, so the connection running this script is never cut.
ufw allow OpenSSH >/dev/null
# The panel port itself is only open on the Tailscale network.
ufw allow in on tailscale0 to any port "$PANEL_PORT" proto tcp >/dev/null
ufw default deny incoming >/dev/null
ufw default allow outgoing >/dev/null
ufw --force enable >/dev/null

# SSH with keys only, once root has a key (audit 2026-12-16): password guessing at root
# stops. Without a key nothing changes, so nobody is locked out; netcup's own console
# keeps working either way.
if [ -s /root/.ssh/authorized_keys ] && [ -d /etc/ssh/sshd_config.d ]; then
  cat > /etc/ssh/sshd_config.d/10-wabot-keys-only.conf <<'SSHD'
# Written by the WaBotEve installer: log in with an SSH key, never a password.
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
SSHD
  if sshd -t 2>/dev/null; then
    systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
  else
    rm -f /etc/ssh/sshd_config.d/10-wabot-keys-only.conf
    echo "Warning: the SSH settings check failed, SSH was left as it was."
  fi
fi

# An export package holds the bot token in plain text: none is left lying in /root.
for old in /root/*.wabot.zip; do
  if [ -f "$old" ] && [ "$(readlink -f "$old")" != "$PKG" ]; then
    rm -f -- "$old"
    echo "Removed the old export package $old (it held the bot token)."
  fi
done

if [ -n "$DOMAIN" ]; then
  echo "== Public panel over HTTPS: $DOMAIN"
  # Caddy from its own repository (audit 2026-12-16): Debian's 2.6.2 has open security
  # problems. Not fatal: without the repository the Caddy already installed keeps running.
  if [ ! -f /etc/apt/sources.list.d/caddy-stable.list ]; then
    apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https gnupg >/dev/null
    if curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
      | gpg --batch --yes --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
      && curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
        > /etc/apt/sources.list.d/caddy-stable.list; then
      chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
        /etc/apt/sources.list.d/caddy-stable.list
      apt-get update -qq || true
    else
      rm -f /etc/apt/sources.list.d/caddy-stable.list
      echo "Warning: the Caddy repository could not be added; Caddy stays as it is."
    fi
  fi
  apt-get install -y -qq -o Dpkg::Options::=--force-confold caddy >/dev/null \
    || echo "Warning: Caddy could not be installed or updated."
  cat > /etc/caddy/Caddyfile <<CADDY
# Written by the WaBotEve installer. HTTPS certificates are fetched automatically.
$DOMAIN {
	encode gzip
	# Other apps on this site (e.g. JobScout under /jobs/) keep their own files here,
	# so an update of WaBotEve does not remove them.
	import /etc/caddy/wabot-site.d/*.caddy
	reverse_proxy 127.0.0.1:$PANEL_PORT
}
CADDY
  mkdir -p /etc/caddy/wabot-site.d
  if command -v ufw >/dev/null; then
    ufw allow 80/tcp >/dev/null
    ufw allow 443/tcp >/dev/null
  fi
  systemctl enable caddy >/dev/null 2>&1
  # Audit 6 (6D-6): not fatal. A failed start (port 80/443 taken, say) used to put the old
  # code back under the new units (panel on 127.0.0.1 only); now the update goes through
  # and the admin is told what to check.
  systemctl restart caddy \
    || echo "Warning: Caddy did not start. See: journalctl -u caddy -n 30 (is port 80/443 in use?)"
elif systemctl is-active --quiet caddy 2>/dev/null \
  || grep -qs '^# Written by the WaBotEve installer' /etc/caddy/Caddyfile; then
  # Audit 6 (6D-3): also a Caddy with our site that is not running right now (failed, or
  # stopped by hand) would come back after a reboot and pass the internet on to a panel
  # that trusts loopback in Tailscale mode. It is disabled, and our site is taken out.
  echo "== Closing the public panel"
  systemctl disable --now caddy >/dev/null 2>&1 || true
  if grep -qs '^# Written by the WaBotEve installer' /etc/caddy/Caddyfile; then
    printf '%s\n' "# WaBotEve installer: public panel closed (--tailscale-only)." > /etc/caddy/Caddyfile
  fi
  if command -v ufw >/dev/null; then
    ufw delete allow 80/tcp >/dev/null 2>&1 || true
    ufw delete allow 443/tcp >/dev/null 2>&1 || true
  fi
fi

# Panel accounts are in the panel database since 2.0.0. Listing them also reads an older
# panel-auth.json in first (once; the file stays), so an update never asks for the admin
# password again. A panel database the new code cannot open, or an accounts file that could
# not be read, stops the update before the new panel starts or a new admin is made (an
# `admin` in the database would keep the file's accounts out for good). exit 1 puts the
# previous version back (finish), which works with its files as before.
if ! panel_users="$(wabot-cli panel-users </dev/null)"; then
  echo
  echo "== Stopped: the new panel cannot read its accounts (the reason is above)."
  echo "   No data was changed; the previous version, if any, is put back."
  exit 1
elif [ -z "$panel_users" ] && [ -f "$SETTINGS/panel-auth.json" ]; then
  echo
  echo "== Stopped: $SETTINGS/panel-auth.json holds the panel accounts, but none could be read"
  echo "   from it (the reason is above). No data was changed; the previous version is put back."
  echo "   Repair the file, or put it back from a full backup (/var/backups/wabot), and run"
  echo "   install.sh again. If those accounts are not needed any more, move the file away"
  echo "   (mv $SETTINGS/panel-auth.json /root/) and run install.sh again for a new admin."
  exit 1
elif [ -z "$panel_users" ]; then
  echo
  if [ -t 0 ]; then
    echo "== Web panel: your admin account. Login: admin"
    echo "   Password: at least 10 characters; nothing is shown while typing."
    until wabot-cli panel-password; do echo "Try again."; done
  else
    # Audit 6 (6D-7): without a terminal the question can never be answered (endless loop).
    echo "== Web panel: no admin account yet. Set its password later: wabot-cli panel-password"
  fi
fi
systemctl restart wabot-panel

answer=y
if [ -n "$PKG" ]; then
  # First install from the Windows launcher: the same token must never run in two places.
  echo
  echo "The same bot token must never run in two places at once."
  # No terminal (6D-7): the answer is no, instead of `set -e` stopping here and putting the
  # previous code back over the database that was just imported.
  read -r -p "Is the bot on your Windows PC stopped (launcher closed)? [y/N] " answer || answer=n
elif [ "$UPDATE" = 1 ] && [ "$BOT_WAS_RUNNING" != 1 ]; then
  # Audit 5 (5D-5): an update keeps a bot the admin had stopped stopped.
  answer=keep
fi
case "$answer" in
  y|Y|t|T|yes|tak)
    echo "== Registering slash commands"
    # Not fatal: the bot works without fresh commands, and sync can be run again.
    wabot-cli sync || echo "Warning: slash commands not registered; run later: wabot-cli sync"
    systemctl reset-failed wabot >/dev/null 2>&1 || true
    systemctl start wabot
    COMMITTED=1
    sleep 8
    systemctl --no-pager --lines=0 status wabot || true
    echo
    echo "Done. The bot runs 24/7 and starts again after a reboot or crash."
    ;;
  keep)
    echo "The bot was stopped before the update and stays stopped."
    echo "Start it with: wabot-cli sync && systemctl start wabot"
    ;;
  *)
    echo "Bot not started. Stop the Windows bot, then run: wabot-cli sync && systemctl start wabot"
    ;;
esac
# The update went through (5D-2): only now is the previous code removed.
COMMITTED=1
rm -rf "$APP/app.old" "$APP/venv.old" "$APP/db.old"
# The export package held the bot token in plain text; the PC keeps its own copy.
if [ -n "$PKG" ] && [ -f "$PKG" ]; then
  shred -u -- "$PKG" 2>/dev/null || rm -f -- "$PKG"
  echo "The export package was deleted from the server (it held the bot token)."
fi
address="$(tailscale ip -4 2>/dev/null | head -1 || true)"
if [ -n "$DOMAIN" ]; then
  echo "Web panel: https://$DOMAIN  (log in as admin; add accounts under Accounts)"
  sleep 5
  if curl -fsS -o /dev/null --max-time 30 "https://$DOMAIN/"; then
    echo "HTTPS works."
  else
    echo "HTTPS is not ready yet. If it stays like this, send: journalctl -u caddy -n 30"
  fi
elif [ -n "$address" ]; then
  echo "Web panel: http://$address:$PANEL_PORT  (only from devices in your Tailscale network)"
else
  echo "Web panel: install Tailscale on this server first, then open http://<tailscale-ip>:$PANEL_PORT"
fi
echo "Live log: journalctl -u wabot -f      Stop: systemctl stop wabot"
