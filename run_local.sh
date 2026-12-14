#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ ! -f .env ]]; then
  echo "Error: .env not found. Create it with LLM_API_KEY and LLM_MODEL." >&2
  exit 1
fi

set -a
source .env
set +a

: "${LLM_API_KEY:?Set LLM_API_KEY in .env}"
: "${LLM_MODEL:?Set LLM_MODEL in .env}"

PYTHON="${PYTHON:-python3}"
VENV_DIR=".venv"
VENV_PYTHON="$VENV_DIR/bin/python"

if [[ ! -x "$VENV_PYTHON" ]]; then
  echo "Creating virtual environment in $VENV_DIR..."
  [[ ! -e "$VENV_DIR" ]] || rm -rf "$VENV_DIR"
  if ! "$PYTHON" -m venv "$VENV_DIR" 2>/dev/null; then
    rm -rf "$VENV_DIR"
    "$PYTHON" -m venv --without-pip "$VENV_DIR"
  fi
fi

if ! "$VENV_PYTHON" -m pip --version >/dev/null 2>&1; then
  echo "Bootstrapping pip in $VENV_DIR..."
  GET_PIP="$(mktemp)"
  trap 'rm -f "$GET_PIP"' EXIT
  "$VENV_PYTHON" -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
    "https://bootstrap.pypa.io/get-pip.py" "$GET_PIP"
  "$VENV_PYTHON" "$GET_PIP" -q
  rm -f "$GET_PIP"
  trap - EXIT
fi

"$VENV_PYTHON" -m pip install -q --disable-pip-version-check -r requirements.txt

exec "$VENV_PYTHON" habr_digest.py
