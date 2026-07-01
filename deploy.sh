#!/bin/sh
# Places Snapgammon's files into a FreeBSD bastille jail with the right
# ownership/permissions. Pure file placement — never executes anything
# inside the jail, never starts/restarts the service. Run as root from the
# repo root; safe to re-run any time (only touches what's missing or stale).
#
# After the files are in place, see README.md "FreeBSD / rc.d" for the
# one-time commands to install packages and start the service — that's the
# rc script's job, not this one's.
set -eu

JAIL_NAME="snapgammon"
JAIL_ROOT="/usr/local/bastille/jails/${JAIL_NAME}/root"
APP_DIR="/var/www/snapgammon"
DATA_DIR="${APP_DIR}/data"
ENV_DIR="/usr/local/etc/snapgammon"
SVC_USER="snapgammon"
SVC_GROUP="snapgammon"
SVC_HOME="/var/db/snapgammon"
DEST="${JAIL_ROOT}${APP_DIR}"

[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }
[ -f ./src/app.py ]   || { echo "Run from repo root"; exit 1; }
[ -d "$JAIL_ROOT" ]   || { echo "No such jail root: $JAIL_ROOT"; exit 1; }

echo "==> Syncing application code"
mkdir -p "$DEST"
rsync -av --delete \
    --exclude='.git/' \
    --exclude='.gitignore' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='config.json' \
    --exclude='data/' \
    --exclude='deploy.sh' \
    --exclude='rc.d/' \
    ./ "$DEST/"

echo "==> Installing rc.d script"
install -o root -g wheel -m 555 rc.d/snapgammon "${JAIL_ROOT}/usr/local/etc/rc.d/snapgammon"

# pw(8) -R edits the jail's own passwd/group files directly (no jexec, no
# process spawned inside the jail) — the user needs to exist there because
# daemon(8) inside the jail's rc script looks it up via `-u snapgammon`.
#
# The account gets a REAL home directory (not /nonexistent): daemon(8) sets
# HOME from the passwd entry when it drops privilege, and gnubg reads/writes
# per-user state under $HOME. With /nonexistent as HOME, gnubg analysis
# silently produced no output — this is why. `-s /usr/sbin/nologin` still
# blocks interactive login regardless of having a real home dir.
echo "==> Ensuring service user/group exist in the jail's account database"
pw -R "$JAIL_ROOT" groupshow "$SVC_GROUP" >/dev/null 2>&1 || \
    pw -R "$JAIL_ROOT" groupadd "$SVC_GROUP"
pw -R "$JAIL_ROOT" usershow "$SVC_USER" >/dev/null 2>&1 || \
    pw -R "$JAIL_ROOT" useradd "$SVC_USER" -g "$SVC_GROUP" -c "Snapgammon service" \
        -d "$SVC_HOME" -s /usr/sbin/nologin
# Idempotently correct the home dir for accounts created before this fix.
pw -R "$JAIL_ROOT" usermod "$SVC_USER" -d "$SVC_HOME" >/dev/null

SVC_UID=$(pw -R "$JAIL_ROOT" usershow "$SVC_USER" | awk -F: '{print $3}')
SVC_GID=$(pw -R "$JAIL_ROOT" usershow "$SVC_USER" | awk -F: '{print $4}')

echo "==> Service account home (gnubg's \$HOME — not the position datastore)"
mkdir -p "${JAIL_ROOT}${SVC_HOME}"
chown "${SVC_UID}:${SVC_GID}" "${JAIL_ROOT}${SVC_HOME}"
chmod 750 "${JAIL_ROOT}${SVC_HOME}"

echo "==> Datastore (lives alongside the app — excluded from rsync above,"
echo "    so a redeploy never touches it)"
mkdir -p "${JAIL_ROOT}${DATA_DIR}"
chown -R "${SVC_UID}:${SVC_GID}" "${JAIL_ROOT}${DATA_DIR}"
chmod 750 "${JAIL_ROOT}${DATA_DIR}"

echo "==> config.json"
if [ ! -f "${DEST}/config.json" ]; then
    cp "${DEST}/config.json.sample" "${DEST}/config.json"
    echo "    NOTE: edit ${DEST}/config.json with your API keys"
fi
chown "${SVC_UID}:${SVC_GID}" "${DEST}/config.json"
chmod 640 "${DEST}/config.json"

echo "==> FLASK_SECRET (generated once; never lands in rc.conf or argv)"
mkdir -p "${JAIL_ROOT}${ENV_DIR}"
if [ ! -f "${JAIL_ROOT}${ENV_DIR}/env" ]; then
    ( umask 077; printf 'FLASK_SECRET=%s\n' "$(openssl rand -hex 32)" \
        > "${JAIL_ROOT}${ENV_DIR}/env" )
fi
chown root:wheel "${JAIL_ROOT}${ENV_DIR}/env"
chmod 600 "${JAIL_ROOT}${ENV_DIR}/env"

# daemon(8)'s -o opens the log file AFTER dropping privileges to
# ${SVC_USER}, so the file has to be writable by that user, not root.
echo "==> Log file + newsyslog.conf entry"
[ -f "${JAIL_ROOT}/var/log/snapgammon.log" ] || : > "${JAIL_ROOT}/var/log/snapgammon.log"
chown "${SVC_UID}:${SVC_GID}" "${JAIL_ROOT}/var/log/snapgammon.log"
chmod 640 "${JAIL_ROOT}/var/log/snapgammon.log"

NEWSYSLOG_CONF="${JAIL_ROOT}/etc/newsyslog.conf"
if [ -f "$NEWSYSLOG_CONF" ] && grep -q '^/var/log/snapgammon\.log' "$NEWSYSLOG_CONF"; then
    sed -i '' '/^\/var\/log\/snapgammon\.log/d' "$NEWSYSLOG_CONF"
fi
echo "/var/log/snapgammon.log		${SVC_USER}:${SVC_GROUP}	640  7	   *    @T00  ZC" \
    >> "$NEWSYSLOG_CONF"

echo "==> Done — files are in place. Nothing was started."
echo "    First deploy? See README.md 'FreeBSD / rc.d' for the one-time"
echo "    pkg/service commands."
