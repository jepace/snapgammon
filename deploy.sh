#!/bin/sh
# Deploy Snapgammon into a FreeBSD bastille jail and make sure it's running
# as a proper rc.d service. Idempotent — safe to re-run for every deploy;
# only touches things that are missing or out of date.
set -eu

JAIL_NAME="snapgammon"
JAIL_ROOT="/usr/local/bastille/jails/${JAIL_NAME}/root"
APP_DIR="/var/www/snapgammon"
DATA_DIR="/var/db/snapgammon/data"
ENV_DIR="/usr/local/etc/snapgammon"
SVC_USER="snapgammon"
SVC_GROUP="snapgammon"
DEST="${JAIL_ROOT}${APP_DIR}"

[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }
[ -f ./src/app.py ]   || { echo "Run from repo root"; exit 1; }
[ -d "$JAIL_ROOT" ]   || { echo "No such jail root: $JAIL_ROOT (create/start it with bastille first)"; exit 1; }

jail_exec() {
    jexec "$JAIL_NAME" "$@"
}

jail_exec true 2>/dev/null || { echo "Jail '$JAIL_NAME' isn't running (bastille start $JAIL_NAME)"; exit 1; }

echo "==> Syncing application code"
mkdir -p "$DEST"
rsync -av --delete \
    --exclude='.git/' \
    --exclude='.gitignore' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.venv/' \
    --exclude='config.json' \
    --exclude='data/' \
    --exclude='deploy.sh' \
    --exclude='rc.d/' \
    ./ "$DEST/"

echo "==> Installing rc.d script"
install -o root -g wheel -m 555 rc.d/snapgammon "${JAIL_ROOT}/usr/local/etc/rc.d/snapgammon"

echo "==> Ensuring service user/group"
jail_exec pw groupshow "$SVC_GROUP" >/dev/null 2>&1 || jail_exec pw groupadd "$SVC_GROUP"
jail_exec pw usershow "$SVC_USER" >/dev/null 2>&1 || \
    jail_exec pw useradd "$SVC_USER" -g "$SVC_GROUP" -c "Snapgammon service" \
        -d /nonexistent -s /usr/sbin/nologin

echo "==> Ensuring runtime dependencies (python, gnubg)"
jail_exec sh -c 'pkg info -e python311 >/dev/null 2>&1' || jail_exec pkg install -y python311
jail_exec sh -c 'pkg info -e gnubg >/dev/null 2>&1'     || jail_exec pkg install -y gnubg

echo "==> Datastore"
mkdir -p "${JAIL_ROOT}${DATA_DIR}"
jail_exec chown -R "${SVC_USER}:${SVC_GROUP}" "$DATA_DIR"
jail_exec chmod 750 "$DATA_DIR"

echo "==> Python venv + deps"
[ -x "${DEST}/.venv/bin/python3" ] || jail_exec python3.11 -m venv "${APP_DIR}/.venv"
jail_exec "${APP_DIR}/.venv/bin/pip" install -q --upgrade pip
jail_exec "${APP_DIR}/.venv/bin/pip" install -q -r "${APP_DIR}/requirements.txt"
jail_exec chown -R root:wheel "${APP_DIR}/.venv"

echo "==> config.json"
if [ ! -f "${DEST}/config.json" ]; then
    cp "${DEST}/config.json.sample" "${DEST}/config.json"
    echo "    NOTE: edit ${DEST}/config.json with your API keys, then re-run this script"
fi
jail_exec chown "${SVC_USER}:${SVC_GROUP}" "${APP_DIR}/config.json"
jail_exec chmod 640 "${APP_DIR}/config.json"

echo "==> FLASK_SECRET"
mkdir -p "${JAIL_ROOT}${ENV_DIR}"
if [ ! -f "${JAIL_ROOT}${ENV_DIR}/env" ]; then
    ( umask 077; printf 'FLASK_SECRET=%s\n' "$(openssl rand -hex 32)" \
        > "${JAIL_ROOT}${ENV_DIR}/env" )
fi
jail_exec chown root:wheel "${ENV_DIR}/env"
jail_exec chmod 600 "${ENV_DIR}/env"

echo "==> syslog"
SYSLOG_CONF="${JAIL_ROOT}/etc/syslog.conf"
if ! grep -q '^!snapgammon$' "$SYSLOG_CONF" 2>/dev/null; then
    printf '\n!snapgammon\n*.*\t\t\t\t\t\t/var/log/snapgammon.log\n!*\n' >> "$SYSLOG_CONF"
fi
[ -f "${JAIL_ROOT}/var/log/snapgammon.log" ] || jail_exec touch /var/log/snapgammon.log

NEWSYSLOG_CONF="${JAIL_ROOT}/etc/newsyslog.conf"
if ! grep -q '^/var/log/snapgammon\.log' "$NEWSYSLOG_CONF" 2>/dev/null; then
    echo '/var/log/snapgammon.log		root:wheel	644  7	   *    @T00  ZC' \
        >> "$NEWSYSLOG_CONF"
fi
jail_exec service syslogd restart

echo "==> Enabling + (re)starting service"
jail_exec sysrc snapgammon_enable=YES >/dev/null
jail_exec service snapgammon restart

echo "==> Status"
jail_exec service snapgammon status
