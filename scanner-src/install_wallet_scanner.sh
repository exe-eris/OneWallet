#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
GUI_PYTHON="$APP_DIR/.venv-gui/bin/python"
bootstrap() {
    echo '# Preparing Wallet Scanner…'
    if [[ ! -x "$GUI_PYTHON" ]]; then
        python3 -m venv "$APP_DIR/.venv-gui" >>"$APP_DIR/.gui-install.log" 2>&1
    fi
    echo '# Installing the interface…'
    if ! "$GUI_PYTHON" -c 'import PySide6' >/dev/null 2>&1; then
        "$GUI_PYTHON" -m pip install --disable-pip-version-check 'PySide6>=6.7,<7' >>"$APP_DIR/.gui-install.log" 2>&1
    fi
    if ! "$GUI_PYTHON" -c 'import solders, cryptography, bip_utils, mnemonic, nacl' >/dev/null 2>&1; then
        "$GUI_PYTHON" -m pip install --disable-pip-version-check 'solders>=0.26,<1' 'cryptography>=43,<47' 'bip-utils>=2.9,<3' 'mnemonic>=0.21,<1' 'PyNaCl>=1.5,<2' >>"$APP_DIR/.gui-install.log" 2>&1
    fi
    echo '100'
}
if command -v zenity >/dev/null 2>&1; then
    if ! bootstrap | zenity --progress --pulsate --auto-close --no-cancel --title='Wallet Scanner Setup' --text='Preparing installer…' --width=360; then
        zenity --error --title='Wallet Scanner Setup' --text='Setup could not start. See .gui-install.log in the app folder.'
        exit 1
    fi
else
    bootstrap
fi
exec env -u LD_LIBRARY_PATH "$GUI_PYTHON" "$APP_DIR/wallet_gui.py" --setup
