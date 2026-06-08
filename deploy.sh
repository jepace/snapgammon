#!/bin/sh
# deploy.sh — pull latest code and deploy into the snapgammon Bastille jail.
#
# Run from the VPS host as root:
#   sh deploy.sh
#
# First-time setup:
#   1. Edit REPO_URL below (or pass via environment: REPO_URL=... sh deploy.sh)
#   2. Run this script — it installs everything and starts the services
#   3. Edit /var/www/snapgammon/config.json inside the jail to add your API key
#
# Subsequent deploys: just run the script again — config.json is never touched.

set -eu

# ── Edit these if needed ───────────────────────────────────────────────────────
JAIL_NAME="${JAIL_NAME:-snapgammon}"
JAIL_ROOT="${JAIL_ROOT:-/usr/local/bastille/jails/${JAIL_NAME}/root}"
DEPLOY_PATH="/var/www/snapgammon"                  # path *inside* the jail
REPO_URL="${REPO_URL:-git@github.com:jepace/snapgammon.git}"
BRANCH="${BRANCH:-main}"
WORK_DIR="/tmp/snapgammon-deploy"                  # scratch space on the host

# Derived
FULL_DEPLOY="${JAIL_ROOT}${DEPLOY_PATH}"
VENV="${DEPLOY_PATH}/.venv"                        # venv path inside the jail

# ── Terminal helpers ──────────────────────────────────────────────────────────
_bold='\033[1m'; _blue='\033[34m'; _green='\033[32m'
_yellow='\033[33m'; _red='\033[31m'; _reset='\033[0m'

info() { printf "\n${_bold}${_blue}==> %s${_reset}\n" "$*"; }
ok()   { printf "    ${_green}✓${_reset}  %s\n" "$*"; }
warn() { printf "    ${_yellow}!${_reset}  %s\n" "$*"; }
die()  { printf "\n${_red}ERROR: %s${_reset}\n" "$*" >&2; exit 1; }

# ── Run a command inside the jail ─────────────────────────────────────────────
jrun() { bastille cmd "$JAIL_NAME" "$@"; }
jsh()  { bastille cmd "$JAIL_NAME" sh -c "$1"; }

# ── Preflight checks ──────────────────────────────────────────────────────────
info "Preflight checks"

[ "$(id -u)" -eq 0 ]           || die "Must run as root"
command -v bastille >/dev/null  || die "bastille not found in PATH"
command -v git      >/dev/null  || die "git not found on host (pkg install git)"
command -v rsync    >/dev/null  || die "rsync not found on host (pkg install rsync)"
[ -d "$JAIL_ROOT" ]             || die "Jail root not found: ${JAIL_ROOT}"

ok "bastille, git, rsync present"
ok "Jail root exists: ${JAIL_ROOT}"

# ── Fetch source on the host ──────────────────────────────────────────────────
info "Fetching source (branch: ${BRANCH})"

if [ -d "${WORK_DIR}/.git" ]; then
    git -C "$WORK_DIR" fetch origin
    git -C "$WORK_DIR" checkout "$BRANCH"
    git -C "$WORK_DIR" reset --hard "origin/${BRANCH}"
    COMMIT=$(git -C "$WORK_DIR" rev-parse --short HEAD)
    ok "Updated to ${COMMIT}"
else
    rm -rf "$WORK_DIR"
    git clone --branch "$BRANCH" "$REPO_URL" "$WORK_DIR"
    COMMIT=$(git -C "$WORK_DIR" rev-parse --short HEAD)
    ok "Cloned ${COMMIT} from ${REPO_URL}"
fi

# ── Sync files into jail ──────────────────────────────────────────────────────
info "Syncing files into jail"

mkdir -p "$FULL_DEPLOY"

rsync -a --delete \
    --exclude='.git/' \
    --exclude='__pycache__/' \
    --exclude='*.pyc' \
    --exclude='*.pyo' \
    --exclude='.venv/' \
    --exclude='config.json' \
    "${WORK_DIR}/" \
    "${FULL_DEPLOY}/"

ok "Synced to ${FULL_DEPLOY}"

# ── Preserve config.json (never overwrite live keys) ──────────────────────────
if [ ! -f "${FULL_DEPLOY}/config.json" ]; then
    cp "${FULL_DEPLOY}/config.json.sample" "${FULL_DEPLOY}/config.json"
    warn "config.json created from sample"
    warn "Add your API key: vi ${FULL_DEPLOY}/config.json"
else
    ok "config.json preserved (not touched)"
fi

# ── Python environment inside the jail ───────────────────────────────────────
info "Setting up Python environment"

# Install Python if missing
jrun pkg install -y python311 py311-pip >/dev/null 2>&1 || true
ok "python311 present"

# Create venv once
jsh "[ -d ${VENV} ] || python3.11 -m venv ${VENV}"
ok "venv: ${VENV}"

# Install / upgrade deps
jrun "${VENV}/bin/pip" install -q --upgrade pip
jrun "${VENV}/bin/pip" install -q -r "${DEPLOY_PATH}/requirements.txt"
ok "Python dependencies installed"

# ── Streamlit server config ───────────────────────────────────────────────────
info "Writing Streamlit config"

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

# ── Stop running services ─────────────────────────────────────────────────────
info "Stopping existing services"

jsh "pkill -f 'streamlit run ${DEPLOY_PATH}/app.py'     2>/dev/null || true"
jsh "pkill -f 'analysis/server.py'                      2>/dev/null || true"
sleep 1
ok "Stopped (or were not running)"

# ── Start Streamlit ───────────────────────────────────────────────────────────
info "Starting Streamlit (port 8501)"

jrun daemon \
    -p /var/run/snapgammon-web.pid \
    -o /var/log/snapgammon-web.log \
    "${VENV}/bin/streamlit" run "${DEPLOY_PATH}/app.py"

ok "Streamlit started  →  log: /var/log/snapgammon-web.log"

# ── Start analysis server (requires gnubg) ────────────────────────────────────
info "Starting analysis server (port 8502)"

if jsh "command -v gnubg >/dev/null 2>&1"; then
    jrun daemon \
        -p /var/run/snapgammon-analysis.pid \
        -o /var/log/snapgammon-analysis.log \
        "${VENV}/bin/python" "${DEPLOY_PATH}/analysis/server.py" \
            --gnubg /usr/local/bin/gnubg \
            --port 8502
    ok "Analysis server started  →  log: /var/log/snapgammon-analysis.log"
else
    warn "gnubg not installed — analysis server skipped"
    warn "Install with:  bastille cmd ${JAIL_NAME} pkg install gnubg"
    warn "Then re-run this script"
fi

# ── Summary ───────────────────────────────────────────────────────────────────
printf "\n${_bold}${_green}✓ Deploy complete — commit ${COMMIT}${_reset}\n\n"
printf "  App:      http://<jail-ip>:8501\n"
printf "  Analysis: http://<jail-ip>:8502/health\n"
printf "  Logs:\n"
printf "    bastille cmd ${JAIL_NAME} tail -f /var/log/snapgammon-web.log\n"
printf "    bastille cmd ${JAIL_NAME} tail -f /var/log/snapgammon-analysis.log\n\n"
