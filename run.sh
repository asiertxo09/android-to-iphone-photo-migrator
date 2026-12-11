#!/usr/bin/env bash
# Single-command macOS / Linux launcher for Android -> iPhone Photo Metadata Migrator & Cleaner
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

echo "=== Android -> iPhone Photo Metadata Migrator & Smart Cleaner ==="

install_pkg() {
  local bin="$1" brew_pkg="$2" apt_pkg="$3"
  if command -v "$bin" >/dev/null 2>&1; then return 0; fi
  echo "[Setup] '$bin' not found. Attempting automatic install..."
  if command -v brew >/dev/null 2>&1; then
    brew install $brew_pkg
  elif command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y $apt_pkg
  else
    echo "[Error] Please install '$bin' manually and re-run." >&2
    exit 1
  fi
}

install_pkg adb "--cask android-platform-tools" "adb"
install_pkg exiftool "exiftool" "libimage-exiftool-perl"

PY_BIN="${PYTHON:-python3}"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  echo "[Error] python3 (>=3.10) is required." >&2
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[Setup] Creating Python virtual environment (.venv)..."
  "$PY_BIN" -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet -r requirements.txt
fi

exec .venv/bin/python -u migrate.py "$@"
