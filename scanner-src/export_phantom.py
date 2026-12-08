#!/usr/bin/env python3
"""Scan Chrome profiles and export Phantom seed phrases to one GPG-encrypted text file."""
import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from nacl.secret import SecretBox

sys.path.insert(0, str(Path(__file__).with_name("py_vendor")))
from mnemonic import Mnemonic

EXT = "bfnaelmomeimhlpmgjnjophhpkkoljpa"
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58(value):
    n = 0
    for c in value:
        n = 58 * n + ALPHABET.index(c)
    return b"\0" * (len(value) - len(value.lstrip("1"))) + n.to_bytes((n.bit_length() + 7) // 8, "big")


def decrypt(part, password):
    if part.get("digest") != "sha256":
        raise ValueError("unsupported Phantom encryption format")
    salt = b58(part["salt"])
    if part.get("kdf") == "pbkdf2":
        count = part.get("iterations")
        if not isinstance(count, int) or count < 1:
            raise ValueError("invalid KDF iteration count")
        key = hashlib.pbkdf2_hmac("sha256", password, salt, count, 32)
    elif part.get("kdf") == "scrypt":
        key = hashlib.scrypt(password, salt=salt, n=4096, r=8, p=1, dklen=32)
    else:
        raise ValueError("unsupported Phantom encryption format")
    return SecretBox(key).decrypt(b58(part["encrypted"]), b58(part["nonce"]))


def profiles(root):
    result = [p for p in root.iterdir() if p.is_dir() and (p.name == "Default" or re.fullmatch(r"Profile \d+", p.name))]
    return sorted(result, key=lambda p: (p.name != "Default", int(p.name.split()[1]) if p.name != "Default" else 0))


def read_leveldb_snapshot(db, mode):
    """Run LevelDB's potentially mutating recovery on a disposable copy only."""
    reader = Path(__file__).with_name("vault-reader")
    for _ in range(3):
        try:
            with tempfile.TemporaryDirectory(prefix="wallet-leveldb-read-") as temp:
                copied = Path(temp) / "db"
                shutil.copytree(db, copied)
                run = subprocess.run([str(reader), str(copied), mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                if run.returncode == 0:
                    return json.loads(run.stdout)
        except (OSError, json.JSONDecodeError):
            pass
    raise RuntimeError("could not read a consistent wallet storage snapshot")


def read_vault(profile):
    db = profile / "Local Extension Settings" / EXT
    if not db.is_dir():
        return None
    try:
        return read_leveldb_snapshot(db, "--json")
    except RuntimeError:
        raise RuntimeError(f"could not read {profile.name} Phantom storage") from None


def inventory(root):
    rows = []
    for profile in profiles(root):
        installed = (profile / "Extensions" / EXT).is_dir()
        db = (profile / "Local Extension Settings" / EXT).is_dir()
        rows.append((profile, installed, db))
    return rows


def seed_phrase(record, master, bip39):
    raw = decrypt(record["content"], master)
    data = json.loads(raw)
    entropy = data.get("entropy")
    if isinstance(entropy, dict):
        indices = sorted(map(int, entropy))
        if indices != list(range(len(indices))):
            raise ValueError("nonconsecutive entropy bytes")
        entropy = bytes(entropy[str(i)] for i in indices)
    elif isinstance(entropy, list):
        entropy = bytes(entropy)
    else:
        raise ValueError("unknown seed format")
    if len(entropy) not in (16, 20, 24, 28, 32):
        raise ValueError("invalid BIP39 entropy length")
    phrase = bip39.to_mnemonic(entropy)
    if not bip39.check(phrase):
        raise ValueError("BIP39 checksum failed")
    return phrase


def gpg_bytes(data, passphrase, decrypt_mode=False):
    rfd, wfd = os.pipe()
    args = ["gpg", "--batch", "--no-tty", "--pinentry-mode", "loopback", "--passphrase-fd", str(rfd)]
    args += (["--decrypt"] if decrypt_mode else ["--symmetric", "--cipher-algo", "AES256", "--s2k-digest-algo", "SHA512"])
    try:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(rfd,))
        os.close(rfd)
        rfd = -1
        os.write(wfd, passphrase.encode() + b"\n")
        os.close(wfd)
        wfd = -1
        out, err = proc.communicate(data)
        if proc.returncode:
            raise RuntimeError("GPG encryption or verification failed")
        return out
    finally:
        if rfd >= 0: os.close(rfd)
        if wfd >= 0: os.close(wfd)


def save_password_file(path, passwords, passphrase):
    payload = json.dumps({"format": "phantom-passwords-v1", "passwords": passwords}).encode()
    cipher = gpg_bytes(payload, passphrase)
    if gpg_bytes(cipher, passphrase, decrypt_mode=True) != payload:
        raise RuntimeError("password file verification failed")
    temp = path.with_name(path.name + f".tmp-{os.getpid()}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(cipher)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists(): temp.unlink()


def wallet_passwords_from_file(path, ask_to_add=True):
    if path.exists():
        passphrase = getpass.getpass("Password-file encryption password (hidden): ")
        try:
            data = json.loads(gpg_bytes(path.read_bytes(), passphrase, decrypt_mode=True))
        except Exception:
            raise SystemExit("Could not unlock password file")
        if data.get("format") != "phantom-passwords-v1" or not isinstance(data.get("passwords"), list):
            raise SystemExit("Password file format is invalid")
        passwords = data["passwords"]
        if not all(isinstance(item, str) and item for item in passwords):
            raise SystemExit("Password file contains invalid entries")
        print(f"Loaded {len(passwords)} saved wallet password(s)")
    else:
        passwords = []
        passphrase = getpass.getpass("Set password-file encryption password (hidden): ")
        confirm = getpass.getpass("Repeat password-file encryption password: ")
        if not passphrase or passphrase != confirm:
            raise SystemExit("Password-file encryption passwords did not match")
        print("No saved wallet passwords. Add the first one now.")
    changed = not path.exists()
    if not passwords or (ask_to_add and input("Add another wallet password? [Y/n]: ").strip().lower() in ("", "y", "yes")):
        while True:
            entry = getpass.getpass("Wallet password to save (hidden; Enter when done): ")
            if not entry:
                if passwords: break
                print("Enter at least one wallet password")
                continue
            if entry not in passwords:
                passwords.append(entry)
                changed = True
            if input("Add another wallet password? [y/N]: ").strip().lower() not in ("y", "yes"):
                break
    if changed:
        save_password_file(path, passwords, passphrase)
        print(f"Encrypted password file saved: {path}")
    return [item.encode() for item in passwords]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome-root", type=Path, default=Path.home() / ".config/google-chrome")
    ap.add_argument("--output", type=Path, default=Path.home() / f"phantom-seeds-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.txt.gpg")
    ap.add_argument("--password-file", type=Path, default=Path.home() / "phantom-vault-passwords.json.gpg")
    ap.add_argument("--inventory", action="store_true")
    ap.add_argument("--preflight", action="store_true")
    args = ap.parse_args()
    root = args.chrome_root.expanduser().resolve()
    if not root.is_dir():
        ap.error(f"Chrome profile root missing: {root}")
    rows = inventory(root)
    scanned = []
    for profile, installed, db in rows:
        records = read_vault(profile) if db else None
        seed_ids = records.get(".phantom-labs.vault.secrets", {}).get("seedIdentifiers", []) if records else []
        valid = bool(records and ".phantom-labs.encryption.encryptionKey" in records and seed_ids)
        if db: scanned.append((profile, records, valid))
        print(f"{profile.name}: {'Phantom wallet' if valid else 'Phantom installed, no seed' if installed or db else 'no Phantom'}")
    print(f"Profiles: {len(rows)}; Phantom wallets: {sum(valid for _, _, valid in scanned)}")
    if args.inventory:
        return
    if not scanned:
        raise SystemExit("No Phantom vaults to export")
    vaults = [(p, v) for p, v, valid in scanned if valid]
    incomplete = [p.name for p, v, valid in scanned if not valid]
    print(f"Usable Phantom vaults: {len(vaults)}; storage without a seed: {', '.join(incomplete) or 'none'}")
    if not vaults:
        raise SystemExit("No usable Phantom vaults to export")
    for profile, records in vaults:
        secrets_index = records.get(".phantom-labs.vault.secrets", {})
        seed_ids = secrets_index.get("seedIdentifiers", [])
        private_ids = secrets_index.get("privateKeyIdentifiers", [])
        if any(f".phantom-labs.vault.seed.{item}" not in records for item in seed_ids):
            raise SystemExit(f"{profile.name}: indexed seed record missing; no password needed")
        if any(f".phantom-labs.vault.privateKey.{item}" not in records for item in private_ids):
            raise SystemExit(f"{profile.name}: indexed private key record missing; no password needed")
        parts = [v["encryptedKey"] for k, v in records.items() if k == ".phantom-labs.encryption.encryptionKey"]
        parts += [records[f".phantom-labs.vault.seed.{item}"]["content"] for item in seed_ids]
        parts += [records[f".phantom-labs.vault.privateKey.{item}"]["content"] for item in private_ids]
        for part in parts:
            if part.get("kdf") not in ("pbkdf2", "scrypt") or part.get("digest") != "sha256":
                raise SystemExit(f"{profile.name}: unsupported encryption format; no password needed")
    if args.preflight:
        print("Preflight passed: all indexed wallet records and encryption formats are present")
        return
    dest = args.output.expanduser().resolve()
    if dest.exists():
        raise SystemExit(f"Output already exists: {dest}; choose another --output path")
    wallet_passwords = wallet_passwords_from_file(args.password_file.expanduser().resolve())
    print(f"Trying {len(wallet_passwords)} password(s) per wallet")
    bip39 = Mnemonic("english")
    exports = []
    imported_exports = []
    failures = []
    for profile, records in vaults:
        try:
            master = None
            for candidate in wallet_passwords:
                try:
                    master = decrypt(records[".phantom-labs.encryption.encryptionKey"]["encryptedKey"], candidate)
                    break
                except Exception:
                    pass
            if master is None:
                raise ValueError("none of the supplied passwords unlocked this wallet")
            seed_ids = records[".phantom-labs.vault.secrets"]["seedIdentifiers"]
            seeds = [(f".phantom-labs.vault.seed.{item}", records[f".phantom-labs.vault.seed.{item}"]) for item in seed_ids]
            if not seeds:
                raise ValueError("no seed records")
            for key, record in sorted(seeds):
                try:
                    exports.append({"profile": profile.name, "seed_id": key.rsplit(".", 1)[-1], "phrase": seed_phrase(record, master, bip39)})
                except Exception as exc:
                    failures.append({"profile": profile.name, "record": "seed", "reason": type(exc).__name__})
            imported_ids = records[".phantom-labs.vault.secrets"].get("privateKeyIdentifiers", [])
            imported = [(f".phantom-labs.vault.privateKey.{item}", records[f".phantom-labs.vault.privateKey.{item}"]) for item in imported_ids]
            for key, record in sorted(imported):
                try:
                    raw = decrypt(record["content"], master)
                    if not raw:
                        raise ValueError("empty imported private key")
                    try:
                        decoded = json.loads(raw)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        decoded = {"hex": raw.hex()}
                    imported_exports.append({"profile": profile.name, "key_id": key.rsplit(".", 1)[-1], "decrypted_record": decoded})
                except Exception as exc:
                    failures.append({"profile": profile.name, "record": "imported private key", "reason": type(exc).__name__})
            print(f"{profile.name}: {sum(e['profile']==profile.name for e in exports)}/{len(seeds)} seed(s), {sum(e['profile']==profile.name for e in imported_exports)}/{len(imported)} imported key(s) decoded")
        except Exception as exc:
            failures.append({"profile": profile.name, "record": "master key", "reason": type(exc).__name__})
            print(f"{profile.name}: master key failed; continuing")
    output_password = getpass.getpass("New export encryption password (hidden): ")
    confirm = getpass.getpass("Repeat export encryption password: ")
    if not output_password or output_password != confirm:
        raise SystemExit("Encryption passwords did not match; no export written")
    payload = json.dumps({"format": "phantom-wallet-export-v1", "created_utc": datetime.now(timezone.utc).isoformat(), "chrome_root": str(root), "profile_count": len(rows), "phantom_profile_count": len(vaults), "storage_without_seed": incomplete, "failures": failures, "seeds": exports, "imported_private_key_records": imported_exports}, indent=2).encode()
    cipher = gpg_bytes(payload, output_password)
    if gpg_bytes(cipher, output_password, decrypt_mode=True) != payload:
        raise SystemExit("Encrypted file verification failed; no export written")
    temp = dest.with_name(dest.name + f".tmp-{os.getpid()}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(cipher)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, dest)
    finally:
        if temp.exists(): temp.unlink()
    print(f"Verified encrypted export: {dest}; {len(exports)} seed(s), {len(imported_exports)} imported key(s), {len(failures)} failed record(s)")
    for failure in failures:
        print(f"UNEXPORTED: {failure['profile']} {failure['record']} ({failure['reason']})")


if __name__ == "__main__":
    main()
