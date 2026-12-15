"""Import a saved balance cache without discarding newer local checks."""
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path


CACHE = Path.home() / "wallet-balance-scan.sqlite3"
LOCAL_KEY = Path.home() / ".local/state/onewallet-dev-backup/cache-backup-passphrase"
CURRENT = {
    "balances": ("chain", "address"),
    "token_balances": ("chain", "token", "contract", "address"),
}
HISTORY = ("balance_history", "token_balance_history")


class PassphraseRequired(Exception):
    pass


def _open_backup(path, passphrase):
    if not path.name.endswith(".gpg"):
        return path, None
    fd, temp_name = tempfile.mkstemp(suffix=".sqlite3", dir="/dev/shm")
    os.close(fd)
    temp = Path(temp_name)
    try:
        command = ["gpg", "--batch", "--yes", "--pinentry-mode", "loopback"]
        if passphrase is not None:
            command += ["--passphrase-fd", "0"]
            secret = (passphrase + "\n").encode()
        elif LOCAL_KEY.is_file():
            command += ["--passphrase-file", str(LOCAL_KEY)]
            secret = None
        else:
            raise PassphraseRequired()
        command += ["--output", str(temp), "--decrypt", str(path)]
        result = subprocess.run(command, input=secret, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode:
            raise PassphraseRequired()
        return temp, temp
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def import_backup(path, passphrase=None):
    path = Path(path)
    backup_path, temp = _open_backup(path, passphrase)
    try:
        source = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True)
        try:
            if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Invalid balance cache")
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not set(CURRENT).issubset(tables):
                raise ValueError("This is not a OneWallet balance cache")
            if not CACHE.exists():
                CACHE.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(CACHE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                with sqlite3.connect(CACHE) as destination:
                    source.backup(destination)
                return {name: source.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in CURRENT}
            counts = {name: 0 for name in CURRENT}
            with sqlite3.connect(CACHE, timeout=30) as destination:
                destination.execute("BEGIN IMMEDIATE")
                try:
                    for name, keys in CURRENT.items():
                        columns = [row[1] for row in source.execute(f"PRAGMA table_info({name})")]
                        if not all(column in columns for column in (*keys, "status", "checked_utc")):
                            raise ValueError("Invalid balance cache table")
                        where = " AND ".join(f"{key}=?" for key in keys)
                        insert = f"INSERT OR REPLACE INTO {name} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})"
                        for row in source.execute(f"SELECT {','.join(columns)} FROM {name}"):
                            data = dict(zip(columns, row))
                            current = destination.execute(f"SELECT status,checked_utc FROM {name} WHERE {where}", tuple(data[key] for key in keys)).fetchone()
                            if current is None or (data["status"] == "ok" and current[0] != "ok") or (data["status"] == current[0] and data["checked_utc"] > current[1]):
                                destination.execute(insert, row)
                                counts[name] += 1
                    for name in HISTORY:
                        if name in tables:
                            columns = [row[1] for row in source.execute(f"PRAGMA table_info({name})")]
                            statement = f"INSERT OR IGNORE INTO {name} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})"
                            destination.executemany(statement, source.execute(f"SELECT {','.join(columns)} FROM {name}"))
                    destination.commit()
                except Exception:
                    destination.rollback()
                    raise
            return counts
        finally:
            source.close()
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
