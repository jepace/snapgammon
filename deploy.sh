#!/bin/sh
# deploy.sh — sync repo to Bastille jail and restart services.
#
# Run from the root of the repo as root:
#   sh deploy.sh

set -eu

JAIL_NAME="${JAIL_NAME:-snapgammon}"
JAIL_ROOT="/usr/local/bastille/jails/${JAIL_NAME}/root"
DEPLOY_PATH="/var/www/snapgammon"
FULL_DEPLOY="${JAIL_ROOT}${DEPLOY_PATH}"
VENV="${DEPLOY_PATH}/.venv"

_g='\033[32m'; _y='\033[33m'; _r='\033[31m'; _b='\033[34m'; _='\033[0m'
info() { printf "\n${_b}==> %s${_}\n" "$*"; }
ok()   { printf "    ${_g}✓${_}  %s\n" "$*"; }
warn() { printf "    ${_y}!${_}  %s\n" "$*"; }
die()  { printf "\n${_r}ERROR: %s${_}\n" "$*" >&2; exit 1; }

jrun() { bastille cmd "$JAIL_NAME" "$@"; }
jsh()  { bastille cmd "$JAIL_NAME" sh -c "$1"; }

# ── Preflight ─────────────────────────────────────────────────────────────────
[ "$(id -u)" -eq 0 ]          || die "Run as root"
command -v bastille >/dev/null || die "bastille not found"
command -v rsync    >/dev/null || die "rsync not found (pkg install rsync)"
[ -d "$JAIL_ROOT" ]            || die "Jail root not found: ${JAIL_ROOT}"
[ -f ./app.py ]                || die "Run from the repo root (app.py not found here)"

# ── Sync files ────────────────────────────────────────────────────────────────
info "Syncing files to jail"
mkdir -p "$FULL_DEPLOY"
rsync -a --delete \
    --exclude='.git/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='.venv/' \
    --exclude='config.json' \
    ./ "${FULL_DEPLOY}/"
ok "Synced to ${FULL_DEPLOY}"

# ── First-time config.json ────────────────────────────────────────────────────
if [ ! -f "${FULL_DEPLOY}/config.json" ]; then
    cp "${FULL_DEPLOY}/config.json.sample" "${FULL_DEPLOY}/config.json"
    warn "config.json created — add your API key: vi ${FULL_DEPLOY}/config.json"
else
    ok "config.json preserved"
fi

# ── Python env ────────────────────────────────────────────────────────────────
info "Python environment"
jrun pkg install -y python311 py311-pip >/dev/null 2>&1 || true
jsh "[ -d ${VENV} ] || python3.11 -m venv ${VENV}"
jrun "${VENV}/bin/pip" install -q --upgrade pip
jrun "${VENV}/bin/pip" install -q -r "${DEPLOY_PATH}/requirements.txt"
ok "Dependencies installed"

# ── Streamlit config ──────────────────────────────────────────────────────────
info "Streamlit config"
mkdir -p "${JAIL_ROOT}/root/.streamlit"
cat > "${JAIL_ROOT}/root/.streamlit/config.toml" << 'TOML'
[server]
headless = true
port = 8501
enableCORS = false
enableXsrfProtection = false

[browser]
gatherUsageStats = false
TOML
ok "~/.streamlit/config.toml written"

# ── Restart services ──────────────────────────────────────────────────────────
info "Restarting services"
jsh "pkill -f 'streamlit run ${DEPLOY_PATH}/app.py' 2>/dev/null || true"
jsh "pkill -f 'analysis/server.py'                  2>/dev/null || true"
sleep 1

jrun daemon -p /var/run/snapgammon-web.pid \
            -o /var/log/snapgammon-web.log \
            "${VENV}/bin/streamlit" run "${DEPLOY_PATH}/app.py"
ok "Streamlit → :8501  (log: /var/log/snapgammon-web.log)"

if jsh "command -v gnubg >/dev/null 2>&1"; then
    jrun daemon -p /var/run/snapgammon-analysis.pid \
                -o /var/log/snapgammon-analysis.log \
                "${VENV}/bin/python" "${DEPLOY_PATH}/analysis/server.py" \
                --gnubg /usr/local/bin/gnubg --port 8502
    ok "Analysis  → :8502  (log: /var/log/snapgammon-analysis.log)"
else
    warn "gnubg not found — skipping analysis server"
    warn "Fix: bastille cmd ${JAIL_NAME} pkg install gnubg  then re-run"
fi

printf "\n${_g}✓ Done${_}\n\n"
