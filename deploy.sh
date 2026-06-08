#!/bin/sh
set -eu

JAIL_ROOT="/usr/local/bastille/jails/snapgammon/root"
DEST="${JAIL_ROOT}/var/www/snapgammon"

[ "$(id -u)" -eq 0 ] || { echo "Run as root"; exit 1; }
[ -f ./app.py ]       || { echo "Run from repo root"; exit 1; }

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
    ./ "$DEST/"
