#!/usr/bin/env python3
"""Export Phantom and MetaMask secrets from Chrome or Brave profiles to GPG."""
import argparse
import base64
import getpass
import hashlib
import json
import os
import time
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from export_phantom import Mnemonic
from export_phantom import EXT as PHANTOM_EXT
from export_phantom import decrypt as phantom_decrypt
from export_phantom import gpg_bytes, profiles, read_leveldb_snapshot, read_vault as read_phantom
from export_phantom import seed_phrase as phantom_seed_phrase
from export_phantom import wallet_passwords_from_file
from chrome_wallet_adapters import BACKPACK, SOLFLARE, RABBY, DOGE_LABS, PLUG, TON, UNISWAP, DPAL, EXODUS
from chrome_wallet_adapters import extension_records, unlock_backpack, unlock_solflare, unlock_keyring_state, unlock_plug, unlock_ton, unlock_uniswap, unlock_dpal, unlock_exodus, standard_seed_phrases, rabby_imported_evm_keys, rabby_seed_records, uniswap_seeds_and_keys, backpack_imported_keys

METAMASK_EXT = "nkbihfbeogaeaoehlefnkodbefgpgknn"


def read_metamask(profile):
    db = profile / "Local Extension Settings" / METAMASK_EXT
    if not db.is_dir():
        return None
    try:
        return read_leveldb_snapshot(db, "--metamask-json")
    except RuntimeError:
        raise RuntimeError(f"could not read {profile.name} MetaMask storage") from None


def decrypt_metamask(vault, password):
    meta = vault.get("keyMetadata") or {}
    if meta.get("algorithm") != "PBKDF2":
        raise ValueError("unsupported MetaMask key derivation")
    count = (meta.get("params") or {}).get("iterations")
    if not isinstance(count, int) or count < 1:
        raise ValueError("invalid MetaMask iteration count")
    key = hashlib.pbkdf2_hmac("sha256", password, base64.b64decode(vault["salt"], validate=True), count, 32)
    plain = AESGCM(key).decrypt(base64.b64decode(vault["iv"], validate=True), base64.b64decode(vault["data"], validate=True), None)
    result = json.loads(plain)
    if not isinstance(result, list):
        raise ValueError("unexpected MetaMask keyring structure")
    return result


def mnemonic_from_keyring(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return bytes(value).decode("utf-8")
    if isinstance(value, dict):
        return bytes(value[str(i)] for i in range(len(value))).decode("utf-8")
    raise ValueError("unknown MetaMask mnemonic encoding")


def parse_metamask_keyrings(profile, keyrings):
    phrases, imported, unknown = [], [], []
    for item in keyrings:
        kind = item.get("type")
        data = item.get("data")
        if kind == "HD Key Tree":
            if not isinstance(data, dict) or "mnemonic" not in data:
                raise ValueError("MetaMask HD keyring lacks mnemonic")
            phrase = mnemonic_from_keyring(data["mnemonic"])
            if len(phrase.split()) not in (12, 15, 18, 21, 24):
                raise ValueError("invalid MetaMask mnemonic word count")
            phrases.append({"profile": profile, "phrase": phrase, "hd_path": data.get("hdPath"), "number_of_accounts": data.get("numberOfAccounts")})
        elif kind == "Simple Key Pair":
            if not isinstance(data, list):
                raise ValueError("unknown MetaMask imported key format")
            imported += [{"profile": profile, "private_key": key} for key in data]
        else:
            unknown.append(str(kind))
    return phrases, imported, unknown


def unlock_phantom(profile, records, passwords, bip39):
    master = None
    for candidate in passwords:
        try:
            master = phantom_decrypt(records[".phantom-labs.encryption.encryptionKey"]["encryptedKey"], candidate)
            break
        except Exception:
            pass
    if master is None:
        raise ValueError("no supplied password unlocked Phantom")
    index = records.get(".phantom-labs.vault.secrets", {})
    seeds, imported, failures = [], [], []
    seed_prefix = ".phantom-labs.vault.seed."
    indexed_seeds = set(index.get("seedIdentifiers", []))
    all_seed_ids = sorted(indexed_seeds | {key[len(seed_prefix):] for key in records if key.startswith(seed_prefix)})
    for seed_id in all_seed_ids:
        try:
            record = records[f".phantom-labs.vault.seed.{seed_id}"]
            seeds.append({"profile": profile, "seed_id": seed_id, "indexed": seed_id in indexed_seeds, "phrase": phantom_seed_phrase(record, master, bip39)})
        except Exception as exc:
            failures.append({"wallet": "Phantom", "profile": profile, "record": "seed", "reason": type(exc).__name__})
    key_prefix = ".phantom-labs.vault.privateKey."
    indexed_keys = set(index.get("privateKeyIdentifiers", []))
    all_key_ids = sorted(indexed_keys | {key[len(key_prefix):] for key in records if key.startswith(key_prefix)})
    for key_id in all_key_ids:
        try:
            record = records[f".phantom-labs.vault.privateKey.{key_id}"]
            raw = phantom_decrypt(record["content"], master)
            if not raw: raise ValueError("empty imported key")
            try: value = json.loads(raw)
            except (UnicodeDecodeError, json.JSONDecodeError): value = {"hex": raw.hex()}
            imported.append({"profile": profile, "key_id": key_id, "indexed": key_id in indexed_keys, "decrypted_record": value})
        except Exception as exc:
            failures.append({"wallet": "Phantom", "profile": profile, "record": "imported key", "reason": type(exc).__name__})
    return seeds, imported, failures


def write_encrypted(dest, payload, password):
    text = json.dumps(payload, indent=2).encode()
    cipher = gpg_bytes(text, password)
    if gpg_bytes(cipher, password, decrypt_mode=True) != text:
        raise RuntimeError("encrypted export verification failed")
    temp = dest.with_name(dest.name + f".tmp-{os.getpid()}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(cipher)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, dest)
    finally:
        if temp.exists(): temp.unlink()


def main(argv=None, *, return_password=False):
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", choices=("chrome", "brave", "brave-system", "chromium", "chromium-system", "all"), default="all", help="default: Chrome, Brave, and Chromium profile roots")
    ap.add_argument("--chrome-root", type=Path, help="custom browser profile root (legacy option name)")
    ap.add_argument("--password-file", type=Path, default=Path.home() / "phantom-vault-passwords.json.gpg")
    ap.add_argument("--output", type=Path)
    ap.add_argument("--inventory", action="store_true")
    ap.add_argument("--preflight", action="store_true")
    ap.add_argument("--refresh", action="store_true", help="make a new export even if a recent one exists")
    ap.add_argument("--no-add-password", action="store_true", help="use the saved wallet password list without asking to add another")
    ap.add_argument("--browsers", help="comma-separated selection: chrome,brave,chromium")
    ap.add_argument("--wallets", help="comma-separated wallet names")
    args = ap.parse_args(argv)
    wallet_names = ("Phantom", "MetaMask", "Backpack", "Solflare", "Rabby", "Doge Labs", "Plug", "TON", "Uniswap", "DPal", "Exodus")
    selected_wallets = {name.casefold() for name in wallet_names} if not args.wallets else {name.strip().casefold() for name in args.wallets.split(",")}
    if not selected_wallets or selected_wallets - {name.casefold() for name in wallet_names}:
        ap.error("unknown or empty --wallets selection")
    selected_browsers = {"chrome", "brave", "chromium"} if not args.browsers else {name.strip().lower() for name in args.browsers.split(",")}
    if not selected_browsers or selected_browsers - {"chrome", "brave", "chromium"}:
        ap.error("unknown or empty --browsers selection")
    if args.browsers and (args.browser != "all" or args.chrome_root):
        ap.error("--browsers cannot be combined with --browser or --chrome-root")
    filtered = bool(args.browsers or args.wallets)
    cache_prefix = "selected-wallets-v1" if filtered else "all-wallets-v5" if args.browser == "all" else "chrome-wallets-v5" if args.browser == "chrome" else f"{args.browser}-wallets-v2"
    if not filtered and not args.inventory and not args.preflight and not args.refresh and not args.output:
        candidates = sorted((p for p in Path.home().glob(f"{cache_prefix}-*.txt.gpg") if p.stat().st_size > 0), key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates and time.time() - candidates[0].stat().st_mtime < 7 * 86400:
            print(f"Using cached encrypted export (under 7 days old): {candidates[0]}", flush=True)
            return (candidates[0], None) if return_password else candidates[0]
    default_roots = {"chrome": Path.home() / ".config/google-chrome", "brave": Path.home() / "snap/brave/current/.config/BraveSoftware/Brave-Browser", "brave-system": Path.home() / ".config/BraveSoftware/Brave-Browser", "chromium": Path.home() / "snap/chromium/common/chromium", "chromium-system": Path.home() / ".config/chromium"}
    if args.browser == "all" and args.chrome_root:
        ap.error("--chrome-root cannot be combined with --browser all")
    root_items = ([(name, path) for name, path in default_roots.items() if name.split("-")[0] in selected_browsers] if args.browser == "all" else [(args.browser, args.chrome_root or default_roots[args.browser])])
    roots = [(name, path.expanduser().resolve()) for name, path in root_items]
    rows = []
    warnings = []
    for browser, root in roots:
        if not root.is_dir():
            if args.browser == "all":
                print(f"Missing browser root: {browser} {root}")
                continue
            ap.error(f"Browser profile root missing: {root}")
        for profile in profiles(root):
            try:
                phantom = read_phantom(profile) if "phantom" in selected_wallets else None
            except RuntimeError:
                if browser != "brave":
                    raise
                previous = sorted((p for p in (Path.home() / "snap/brave").iterdir() if p.name.isdecimal() and p.resolve() != root.parents[2].resolve()), key=lambda p: int(p.name), reverse=True)
                phantom = None
                for revision in previous:
                    older = revision / ".config/BraveSoftware/Brave-Browser" / profile.name
                    try:
                        phantom = read_phantom(older)
                        if phantom is None:
                            continue
                        warning = f"{browser}/{profile.name}: current Phantom storage unreadable; using older Snap revision {revision.name}"
                        warnings.append(warning)
                        print("WARNING", warning, flush=True)
                        break
                    except RuntimeError:
                        continue
                if phantom is None:
                    raise RuntimeError(f"{browser}/{profile.name}: current and older Phantom storage unreadable")
            try:
                meta = read_metamask(profile) if "metamask" in selected_wallets else None
            except RuntimeError:
                if browser != "brave":
                    raise
                previous = sorted((p for p in (Path.home() / "snap/brave").iterdir() if p.name.isdecimal() and p.resolve() != root.parents[2].resolve()), key=lambda p: int(p.name), reverse=True)
                meta = None
                for revision in previous:
                    older = revision / ".config/BraveSoftware/Brave-Browser" / profile.name
                    try:
                        meta = read_metamask(older)
                        warning = f"{browser}/{profile.name}: current MetaMask storage unreadable; older Snap revision {revision.name} {'used' if meta else 'has no detected vault'}"
                        warnings.append(warning)
                        print("WARNING", warning, flush=True)
                        break
                    except RuntimeError:
                        continue
                else:
                    warning = f"{browser}/{profile.name}: current and older MetaMask storage unreadable"
                    warnings.append(warning)
                    print("WARNING", warning, flush=True)
            p_index = phantom.get(".phantom-labs.vault.secrets", {}) if phantom else {}
            p_active = bool(phantom and ".phantom-labs.encryption.encryptionKey" in phantom and (p_index.get("seedIdentifiers") or p_index.get("privateKeyIdentifiers") or any(key.startswith((".phantom-labs.vault.seed.", ".phantom-labs.vault.privateKey.")) for key in phantom)))
            m_active = bool(meta and all(meta.get(key) for key in ("data", "iv", "salt")))
            label = f"{browser}/{profile.name}" if args.browser == "all" else profile.name
            rows.append((profile, phantom, meta, p_active, m_active, label))
            print(f"{label}: Phantom={'wallet' if p_active else 'installed/no seed' if phantom else 'no'} MetaMask={'wallet' if m_active else 'installed/no vault' if (profile/'Extensions'/METAMASK_EXT).is_dir() or meta else 'no'}")
    p_total = sum(row[3] for row in rows)
    m_total = sum(row[4] for row in rows)
    print(f"Profiles: {len(rows)}; Phantom wallets: {p_total}; MetaMask wallets: {m_total}")
    if args.inventory: return None
    for profile, phantom, meta, p_active, m_active, label in rows:
        if p_active:
            index = phantom.get(".phantom-labs.vault.secrets", {})
            for name, ids in (("seed", index.get("seedIdentifiers", [])), ("privateKey", index.get("privateKeyIdentifiers", []))):
                for item in ids:
                    key = f".phantom-labs.vault.{name}.{item}"
                    if key not in phantom: raise SystemExit(f"{label}: missing Phantom {name} record")
        if m_active:
            metadata = meta.get("keyMetadata") or {}
            if metadata.get("algorithm") != "PBKDF2" or not isinstance((metadata.get("params") or {}).get("iterations"), int):
                raise SystemExit(f"{label}: unsupported MetaMask vault format")
    print("Preflight passed")
    if args.preflight: return None
    default_output = Path.home() / f"{cache_prefix}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.txt.gpg"
    dest = (args.output or default_output).expanduser().resolve()
    if dest.exists(): raise SystemExit(f"Output already exists: {dest}")
    passwords = wallet_passwords_from_file(args.password_file.expanduser().resolve(), ask_to_add=not args.no_add_password)
    bip39 = Mnemonic("english")
    p_seeds, p_keys, m_seeds, m_keys, m_keyrings, failures, unknown = [], [], [], [], [], [], []
    for profile, phantom, meta, p_active, m_active, label in rows:
        if p_active:
            try:
                seeds, keys, errors = unlock_phantom(label, phantom, passwords, bip39)
                p_seeds += seeds; p_keys += keys; failures += errors
                print(f"{label} Phantom: {len(seeds)} seed(s), {len(keys)} imported key(s)")
            except Exception as exc:
                failures.append({"wallet": "Phantom", "profile": label, "record": "master key", "reason": type(exc).__name__})
                print(f"{label} Phantom: failed")
        if m_active:
            keyrings = None
            for password in passwords:
                try:
                    keyrings = decrypt_metamask(meta, password)
                    break
                except Exception:
                    pass
            if keyrings is None:
                failures.append({"wallet": "MetaMask", "profile": label, "record": "vault", "reason": "no saved password worked"})
                print(f"{label} MetaMask: failed")
            else:
                m_keyrings.append({"profile": label, "keyrings": keyrings})
                try:
                    phrases, keys, other = parse_metamask_keyrings(label, keyrings)
                    m_seeds += phrases; m_keys += keys
                    unknown += [{"profile": label, "type": item} for item in other]
                    print(f"{label} MetaMask: {len(phrases)} seed(s), {len(keys)} imported key(s)")
                except Exception as exc:
                    failures.append({"wallet": "MetaMask", "profile": label, "record": "keyring parsing", "reason": type(exc).__name__})
                    print(f"{label} MetaMask: decrypted, keyring parsing failed; raw keyrings will be encrypted")
    other_wallets = []
    other_seeds = []
    other_imported_keys = []
    for browser, browser_root in roots:
        if not browser_root.is_dir():
            continue
        adapters = (
            ("Backpack", BACKPACK, lambda profile, data: unlock_backpack(data, passwords)),
            ("Solflare", SOLFLARE, lambda profile, data: unlock_solflare(data, passwords)),
            ("Rabby", RABBY, lambda profile, data: unlock_keyring_state(data, passwords)),
            ("Doge Labs", DOGE_LABS, lambda profile, data: unlock_keyring_state(data, passwords, doge_labs=True)),
            ("Plug", PLUG, lambda profile, data: unlock_plug(data, passwords)),
            ("TON", TON, lambda profile, data: unlock_ton(data, passwords)),
            ("Uniswap", UNISWAP, lambda profile, data: unlock_uniswap(data, passwords)),
            ("DPal", DPAL, lambda profile, data: unlock_dpal(profile, data, passwords)),
            ("Exodus", EXODUS, lambda profile, data: unlock_exodus(data, passwords)),
        )
        for profile in profiles(browser_root):
            for name, extension_id, unlock in adapters:
                if name.casefold() not in selected_wallets:
                    continue
                if not (profile / "Extensions" / extension_id).is_dir():
                    continue
                label = f"{browser}/{profile.name}" if args.browser == "all" else profile.name
                try:
                    records = extension_records(profile, extension_id)
                    clear = unlock(profile, records)
                    if clear is None:
                        print(f"{label} {name}: no vault")
                        continue
                    if isinstance(clear, bytes):
                        clear = {"seco_blob_base64": base64.b64encode(clear).decode()}
                    if name in ("Solflare", "Uniswap") and isinstance(clear, dict):
                        for record_name in clear.get("_failed_vault_records", []):
                            record_label = "private key" if ".privateKey." in record_name else "mnemonic" if ".mnemonic." in record_name else record_name
                            failures.append({"wallet": name, "profile": label, "record": record_label, "reason": "no saved password worked"})
                    other_wallets.append({"wallet": name, "profile": label, "decrypted_vault": clear})
                    if name == "Backpack":
                        phrases = standard_seed_phrases(clear)
                        other_seeds += [{"wallet": name, "profile": label, "phrase": phrase} for phrase in phrases]
                        imported_evm = [row for row in backpack_imported_keys(clear) if row["blockchain"].lower() in ("ethereum", "evm")]
                        keys = []
                        for row in imported_evm:
                            try:
                                if len(bytes.fromhex(row["private_key"].removeprefix("0x"))) == 32:
                                    keys.append(row["private_key"])
                            except ValueError:
                                pass
                        if len(keys) != len(imported_evm):
                            failures.append({"wallet": name, "profile": label, "record": "imported EVM key", "reason": "unsupported key format"})
                        other_imported_keys += [{"wallet": name, "profile": label, "private_key": key} for key in keys]
                        print(f"{label} {name}: decrypted; {len(phrases)} seed(s), {len(keys)} imported EVM key(s) for address scan")
                    elif name == "Rabby":
                        seeds = rabby_seed_records(clear)
                        other_seeds += [{"wallet": name, "profile": label, **record} for record in seeds]
                        keys = rabby_imported_evm_keys(clear)
                        other_imported_keys += [{"wallet": name, "profile": label, "private_key": key} for key in keys]
                        print(f"{label} {name}: decrypted; {len(seeds)} seed/path pair(s), {len(keys)} imported key(s) for address scan")
                    elif name == "Uniswap":
                        phrases, keys = uniswap_seeds_and_keys(clear)
                        other_seeds += [{"wallet": name, "profile": label, "phrase": phrase} for phrase in phrases]
                        other_imported_keys += [{"wallet": name, "profile": label, "private_key": key} for key in keys]
                        print(f"{label} {name}: decrypted; {len(phrases)} seed(s), {len(keys)} imported key(s) for address scan")
                    elif name in ("DPal", "Doge Labs"):
                        phrases = standard_seed_phrases(clear)
                        other_seeds += [{"wallet": name, "profile": label, "phrase": phrase} for phrase in phrases]
                        print(f"{label} {name}: decrypted; {len(phrases)} Dogecoin seed(s) for offline address derivation")
                        if name == "DPal" and phrases:
                            from derive_addresses import derive_seed
                            known = {item.get("address") for item in records.get("mainnet", {}).get("accounts", []) if isinstance(item, dict) and item.get("type") == "HDTree"}
                            derived = {row["address"] for phrase in phrases for row in derive_seed(phrase, name, 100)}
                            if known and not known.intersection(derived):
                                failures.append({"wallet": name, "profile": label, "record": "address derivation", "reason": "no stored HD account matched first 100 addresses"})
                    else:
                        print(f"{label} {name}: decrypted vault stored for encrypted export")
                except Exception as exc:
                    failures.append({"wallet": name, "profile": label, "record": "vault", "reason": type(exc).__name__})
                    print(f"{label} {name}: failed ({type(exc).__name__})")
    export_password = getpass.getpass("New export encryption password (hidden): ")
    if not export_password or export_password != getpass.getpass("Repeat export encryption password: "):
        raise SystemExit("Export encryption passwords did not match; no file written")
    payload = {"format": "browser-wallet-export-v1", "browser": args.browser, "created_utc": datetime.now(timezone.utc).isoformat(), "browser_roots": {name: str(path) for name, path in roots}, "profile_count": len(rows), "phantom_wallet_count": p_total, "metamask_wallet_count": m_total, "warnings": warnings, "failures": failures, "unknown_metamask_keyrings": unknown, "phantom_seeds": p_seeds, "phantom_imported_keys": p_keys, "metamask_seeds": m_seeds, "metamask_imported_keys": m_keys, "metamask_raw_keyrings": m_keyrings, "other_wallets": other_wallets, "other_seeds": other_seeds, "other_imported_keys": other_imported_keys}
    write_encrypted(dest, payload, export_password)
    print(f"Verified encrypted export: {dest}")
    print(f"Phantom: {len(p_seeds)} seed(s), {len(p_keys)} imported key(s); MetaMask: {len(m_seeds)} seed(s), {len(m_keys)} imported key(s); other vaults: {len(other_wallets)}; other scan seeds: {len(other_seeds)}; other scan keys: {len(other_imported_keys)}; failures: {len(failures)}")
    for item in failures: print(f"UNEXPORTED: {item['wallet']} {item['profile']} {item['record']} ({item['reason']})")
    log = Path(__file__).with_name("browser-wallet-export-status.log")
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "w") as out:
        out.write(f"{datetime.now(timezone.utc).isoformat()} {dest} Phantom={len(p_seeds)} seeds/{len(p_keys)} keys MetaMask={len(m_seeds)} seeds/{len(m_keys)} keys failures={len(failures)}\n")
        for item in failures: out.write(f"{item['wallet']} {item['profile']} {item['record']} {item['reason']}\n")
    return (dest, export_password) if return_password else dest


if __name__ == "__main__": main()
