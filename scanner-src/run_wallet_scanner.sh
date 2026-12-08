#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec env -u LD_LIBRARY_PATH "$APP_DIR/.venv-gui/bin/python" "$APP_DIR/wallet_gui.py"
