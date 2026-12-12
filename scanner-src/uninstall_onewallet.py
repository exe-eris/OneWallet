"""Remove OneWallet's local scanner and its user data after confirmation."""
import hashlib
import os
import shutil
import subprocess
from pathlib import Path


ARCHIVE_PATTERNS = (
    "all-wallets-v5-*.txt.gpg", "selected-wallets-v1-*.txt.gpg",
    "chrome-wallets-v5-*.txt.gpg", "brave-wallets-v2-*.txt.gpg",
    "brave-system-wallets-v2-*.txt.gpg", "chromium-wallets-v2-*.txt.gpg",
    "chromium-system-wallets-v2-*.txt.gpg", "phantom-seeds-*.txt.gpg",
)


def password_backup_ready():
    home = Path.home()
    source = home / "phantom-vault-passwords.json.gpg"
    fork = home / "Desktop/OneWalletDesktopPKTechnicalDebtPayment"
    if not fork.is_dir() or not source.is_file():
        return True
    backup = fork / ".local-private/phantom-vault-passwords.json.gpg"
    return backup.is_file() and hashlib.sha256(source.read_bytes()).digest() == hashlib.sha256(backup.read_bytes()).digest()


def _installed_package():
    result = subprocess.run(["dpkg-query", "-W", "-f=${Status}", "onewallet-desktop"], capture_output=True, text=True, check=False)
    return result.returncode == 0 and result.stdout.strip() == "install ok installed"


def _remove(path):
    if path.is_symlink() or path.is_file():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path)


def uninstall_user_data():
    home = Path.home()
    failed = 0
    targets = [
        home / "phantom-vault-passwords.json.gpg",
        home / "wallet-balance-scan.sqlite3",
        home / "wallet-balance-scan.sqlite3-wal",
        home / "wallet-balance-scan.sqlite3-shm",
        home / ".local/state/wallet-scanner",
        home / ".local/state/onewallet",
        home / ".local/share/onewallet",
        home / "snap/brave/common/OneWallet",
        home / "snap/chromium/common/OneWallet",
    ]
    for pattern in ARCHIVE_PATTERNS:
        targets.extend(home.glob(pattern))
    for folder in (home / "Desktop", home / ".local/share/applications"):
        for name in ("Wallet Scanner.desktop", "Install Wallet Scanner.desktop", "wallet-scanner.desktop", "onewallet-scanner.desktop"):
            entry = folder / name
            try:
                if entry.is_file() and ("wallet-scanner" in entry.read_text(errors="ignore") or "onewallet-scanner" in entry.read_text(errors="ignore")):
                    targets.append(entry)
            except OSError:
                failed += 1
    targets.append(home / "phantom-vault-tool")
    for path in targets:
        try:
            _remove(path)
        except OSError:
            failed += 1
    return failed


def uninstall():
    if not password_backup_ready():
        raise RuntimeError("The local password backup is missing or differs from the original. Uninstall cancelled.")
    if _installed_package():
        result = subprocess.run(["pkexec", "apt-get", "purge", "-y", "onewallet-desktop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if result.returncode:
            raise RuntimeError("Package removal was cancelled or failed. No user data was deleted.")
    failed = uninstall_user_data()
    if failed:
        raise RuntimeError(f"Uninstall left {failed} items that could not be removed.")
