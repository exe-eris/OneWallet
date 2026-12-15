#!/usr/bin/env bash
set -euo pipefail
APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
GUI_PYTHON="$APP_DIR/.venv-gui/bin/python"
progress_dir=""
progress_pid=""
if command -v zenity >/dev/null 2>&1; then
    progress_dir=$(mktemp -d)
    mkfifo "$progress_dir/progress"
    zenity --progress --title='OneWallet' --text='Preparing wallet tools…' --pulsate --no-cancel --auto-close <"$progress_dir/progress" >/dev/null 2>&1 &
    progress_pid=$!
    exec 3>"$progress_dir/progress"
fi
progress() {
    if [[ -n "$progress_pid" ]]; then
        printf '# %s\n' "$1" >&3 || true
    fi
}
close_progress() {
    if [[ -n "$progress_pid" ]]; then
        printf '100\n' >&3 || true
        exec 3>&-
        wait "$progress_pid" || true
        rm -rf -- "$progress_dir"
    fi
}
bootstrap() {
    if [[ ! -x "$GUI_PYTHON" ]]; then
        progress 'Creating a private Python environment…'
        python3 -m venv "$APP_DIR/.venv-gui" >>"$APP_DIR/.gui-install.log" 2>&1 || return 1
    fi
    if ! "$GUI_PYTHON" -c 'import PySide6' >/dev/null 2>&1; then
        progress 'Installing the window toolkit…'
        "$GUI_PYTHON" -m pip install --disable-pip-version-check 'PySide6>=6.7,<7' >>"$APP_DIR/.gui-install.log" 2>&1 || return 1
    fi
    if ! "$GUI_PYTHON" -c 'import solders, cryptography, bip_utils, mnemonic, nacl' >/dev/null 2>&1; then
        progress 'Installing wallet libraries…'
        "$GUI_PYTHON" -m pip install --disable-pip-version-check 'solders>=0.26,<1' 'cryptography>=43,<47' 'bip-utils>=2.9,<3' 'mnemonic>=0.21,<1' 'PyNaCl>=1.5,<2' >>"$APP_DIR/.gui-install.log" 2>&1 || return 1
    fi
}
if ! bootstrap; then
    close_progress
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title='OneWallet' --text='Could not install wallet tools. See .gui-install.log in the app folder.'
    fi
    exit 1
fi
close_progress
exec env -u LD_LIBRARY_PATH "$GUI_PYTHON" "$APP_DIR/wallet_gui.py"
