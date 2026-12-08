"""Check everything required by the desktop wallet scan, without reading wallets."""
import importlib
import shutil
from pathlib import Path


def missing(root=None):
    root = Path(root or Path(__file__).resolve().parent)
    absent = []
    for module in ("PySide6", "nacl", "cryptography", "bip_utils", "solders"):
        try:
            importlib.import_module(module)
        except (ImportError, OSError):
            absent.append(module)
    for command in ("gpg", "node"):
        if not shutil.which(command):
            absent.append(command)
    reader = root / "vault-reader"
    if not reader.is_file() or not reader.stat().st_mode & 0o111:
        absent.append("vault-reader")
    if not absent:
        try:
            importlib.import_module("scan_all_wallets")
            importlib.import_module("scan_tokens")
        except (ImportError, OSError) as exc:
            absent.append(f"scan modules: {exc}")
    return absent
