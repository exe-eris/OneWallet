#!/usr/bin/env python3
"""Derive the first N wallet addresses and scan native balances via configured RPCs."""
import argparse
import getpass
import hashlib
import json
import os
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from derive_addresses import derive_seed, imported_metamask_address
from export_phantom import gpg_bytes


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def load_archive(path, password=None):
    if password is None:
        password = getpass.getpass(f"Password for {path.name} (hidden): ")
    try:
        data = json.loads(gpg_bytes(path.read_bytes(), password, decrypt_mode=True))
    except Exception:
        raise SystemExit("Could not decrypt wallet export")
    if data.get("format") not in ("chrome-wallet-export-v1", "browser-wallet-export-v1"):
        raise SystemExit(f"Expected a Chrome or Brave wallet export: {path.name}")
    return data


def load_archives(paths, password=None):
    merged = {"format": "browser-wallet-export-v1", "phantom_seeds": [], "phantom_imported_keys": [], "metamask_seeds": [], "metamask_imported_keys": [], "other_wallets": [], "other_seeds": [], "other_imported_keys": [], "failures": []}
    for path in paths:
        data = load_archive(path.expanduser().resolve(), password=password)
        browser = data.get("browser") or ("brave" if "BraveSoftware" in data.get("chrome_root", "") else "chrome")
        for field in ("phantom_seeds", "phantom_imported_keys", "metamask_seeds", "metamask_imported_keys", "other_wallets", "other_seeds", "other_imported_keys"):
            for record in data.get(field, []):
                tagged = dict(record)
                tagged["profile"] = record["profile"] if browser == "all" else f"{browser}/{record['profile']}"
                merged[field].append(tagged)
        for failure in data.get("failures", []):
            tagged = dict(failure)
            tagged["profile"] = failure.get("profile", "?") if browser == "all" else f"{browser}/{failure.get('profile', '?')}"
            merged["failures"].append(tagged)
        print(f"Loaded {browser} export: {path.name}", flush=True)
    return merged


def build_addresses(data, count):
    addresses = defaultdict(list)
    errors = []
    for wallet, field in (("Phantom", "phantom_seeds"), ("MetaMask", "metamask_seeds")):
        for record_index, record in enumerate(data.get(field, [])):
            profile = record["profile"]
            if wallet == "MetaMask" and record.get("hd_path") not in (None, "m/44'/60'/0'/0"):
                errors.append(f"MetaMask {profile}: unsupported path {record.get('hd_path')}")
                continue
            source = f"{wallet} {profile} seed"
            try:
                for item in derive_seed(record["phrase"], wallet, count):
                    key = (item["network"], item["address"])
                    addresses[key].append({"source": source, "seed_ref": f"{field}:{record_index}", "index": item["index"], "path": item["path"], "path_group": item["path_group"]})
            except Exception as exc:
                errors.append(f"{source}: derivation {type(exc).__name__}")
    for record_index, record in enumerate(data.get("other_seeds", [])):
        wallet, profile = record["wallet"], record["profile"]
        if wallet not in ("Backpack", "Rabby", "Uniswap", "DPal", "Doge Labs"):
            continue
        try:
            for item in derive_seed(record["phrase"], wallet, count, evm_base_path=record.get("hd_path") if wallet == "Rabby" else None):
                addresses[(item["network"], item["address"])].append({"source": f"{wallet} {profile} seed", "seed_ref": f"other_seeds:{record_index}", "index": item["index"], "path": item["path"], "path_group": item["path_group"]})
        except Exception as exc:
            errors.append(f"{wallet} {profile}: derivation {type(exc).__name__}")
    for record_index, record in enumerate(data.get("metamask_imported_keys", [])):
        try:
            address = imported_metamask_address(record["private_key"])
            addresses[("evm", address)].append({"source": f"MetaMask {record['profile']} imported key", "import_ref": record_index, "index": None, "path": None, "path_group": "imported"})
        except Exception as exc:
            errors.append(f"MetaMask {record.get('profile', '?')} imported key: {type(exc).__name__}")
    for record_index, record in enumerate(data.get("other_imported_keys", [])):
        try:
            address = imported_metamask_address(record["private_key"])
            addresses[("evm", address)].append({"source": f"{record['wallet']} {record['profile']} imported key", "import_ref": f"other_imported_keys:{record_index}", "index": None, "path": None, "path_group": "imported"})
        except Exception as exc:
            errors.append(f"{record.get('wallet', '?')} {record.get('profile', '?')} imported key: {type(exc).__name__}")
    return addresses, errors


def open_db(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA busy_timeout=30000")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS balances (chain TEXT NOT NULL, address TEXT NOT NULL, base_units TEXT, unit TEXT NOT NULL, status TEXT NOT NULL, checked_utc TEXT NOT NULL, PRIMARY KEY(chain,address))")
    db.execute("CREATE TABLE IF NOT EXISTS balance_history (chain TEXT NOT NULL, address TEXT NOT NULL, checked_utc TEXT NOT NULL, base_units TEXT, unit TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY(chain,address,checked_utc))")
    db.execute("INSERT OR IGNORE INTO balance_history SELECT chain,address,checked_utc,base_units,unit,status FROM balances")
    db.commit()
    return db


def save_result(db, chain, address, amount, unit, status):
    checked = utc_now()
    value = str(amount) if amount is not None else None
    db.execute("INSERT OR REPLACE INTO balances VALUES (?,?,?,?,?,?)", (chain, address, value, unit, status, checked))
    db.execute("INSERT OR REPLACE INTO balance_history VALUES (?,?,?,?,?,?)", (chain, address, checked, value, unit, status))


def pending(db, chain, addresses, refresh=False, max_age_days=7):
    if refresh: return list(addresses)
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    result = []
    for address in addresses:
        row = db.execute("SELECT status,checked_utc FROM balances WHERE chain=? AND address=?", (chain, address)).fetchone()
        if not row or row[0] != "ok":
            result.append(address)
            continue
        try:
            if datetime.fromisoformat(row[1]) <= cutoff: result.append(address)
        except (TypeError, ValueError):
            result.append(address)
    return result


def chunks(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


def request_json(url, payload=None, tries=4):
    data = json.dumps(payload).encode() if payload is not None else None
    for attempt in range(tries):
        try:
            request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", "User-Agent": "chrome-wallet-balance-scan/1"})
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == tries - 1: raise
            time.sleep(min(2 ** attempt, 8))


def rpc(url, method, params):
    response = request_json(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if "error" in response: raise RuntimeError("RPC returned an error")
    if "result" not in response: raise RuntimeError("RPC response lacks result")
    return response["result"]


def scan_evm(db, chain_id, url, addresses, batch_size, refresh, max_age_days=7, progress=None):
    observed = int(rpc(url, "eth_chainId", []), 16)
    if observed != chain_id: raise RuntimeError(f"EVM endpoint chain ID {observed} does not match requested {chain_id}")
    chain = f"evm:{chain_id}"
    remaining = pending(db, chain, addresses, refresh, max_age_days)
    print(f"{chain}: {len(remaining)} addresses to check")
    consecutive_errors = 0
    checked = 0
    for batch in chunks(remaining, batch_size):
        payload = [{"jsonrpc": "2.0", "id": i, "method": "eth_getBalance", "params": [address, "latest"]} for i, address in enumerate(batch)]
        try:
            responses = request_json(url, payload)
            if not isinstance(responses, list) or len(responses) != len(batch):
                raise RuntimeError("EVM batch response incomplete")
            by_id = {item.get("id"): item for item in responses}
            for i, address in enumerate(batch):
                item = by_id.get(i)
                if not item or "error" in item or not isinstance(item.get("result"), str):
                    save_result(db, chain, address, None, "wei", "error")
                    continue
                save_result(db, chain, address, int(item["result"], 16), "wei", "ok")
            consecutive_errors = 0
        except Exception:
            for address in batch: save_result(db, chain, address, None, "wei", "error")
            consecutive_errors += 1
        db.commit()
        checked += len(batch)
        if progress: progress(len(batch))
        print(f"{chain}: checked {checked}/{len(remaining)} addresses", flush=True)
        if consecutive_errors >= 3:
            print(f"{chain}: stopped after repeated RPC errors; run again to retry")
            break
        time.sleep(0.4)
    print(f"{chain}: batch pass ended; errors remain retryable")


def scan_solana(db, url, addresses, refresh, max_age_days=7, progress=None):
    genesis = rpc(url, "getGenesisHash", [])
    chain = f"solana:{genesis}"
    remaining = pending(db, chain, addresses, refresh, max_age_days)
    print(f"{chain}: {len(remaining)} addresses to check")
    consecutive_errors = 0
    for batch in chunks(remaining, 100):
        try:
            result = rpc(url, "getMultipleAccounts", [batch, {"encoding": "base64", "commitment": "finalized", "dataSlice": {"offset": 0, "length": 0}}])
            values = result.get("value")
            if not isinstance(values, list) or len(values) != len(batch):
                raise RuntimeError("Solana batch response incomplete")
            for address, account in zip(batch, values):
                amount = 0 if account is None else account.get("lamports")
                if not isinstance(amount, int) or amount < 0:
                    save_result(db, chain, address, None, "lamports", "error")
                else:
                    save_result(db, chain, address, amount, "lamports", "ok")
            consecutive_errors = 0
        except Exception:
            for address in batch: save_result(db, chain, address, None, "lamports", "error")
            consecutive_errors += 1
        db.commit()
        if progress: progress(len(batch))
        if consecutive_errors >= 3:
            print(f"{chain}: stopped after repeated RPC errors; run again to retry")
            break
        time.sleep(0.4)
    print(f"{chain}: batch pass ended; errors remain retryable")


def scan_bitcoin(db, base_url, addresses, refresh, delay, max_age_days=7, progress=None):
    chain = "bitcoin:mainnet"
    remaining = pending(db, chain, addresses, refresh, max_age_days)
    print(f"{chain}: {len(remaining)} addresses to check")
    consecutive_errors = 0
    for index, address in enumerate(remaining, 1):
        try:
            result = request_json(base_url.rstrip("/") + "/address/" + address)
            stats = result["chain_stats"]
            amount = stats["funded_txo_sum"] - stats["spent_txo_sum"]
            if not isinstance(amount, int) or amount < 0: raise ValueError("invalid Bitcoin balance")
            save_result(db, chain, address, amount, "sats", "ok")
            consecutive_errors = 0
        except Exception:
            save_result(db, chain, address, None, "sats", "error")
            consecutive_errors += 1
        if index % 20 == 0: db.commit()
        if progress: progress(1)
        if consecutive_errors >= 3:
            print(f"{chain}: stopped after repeated API errors; run again to retry")
            break
        time.sleep(delay)
    db.commit()
    print(f"{chain}: address pass ended; errors remain retryable")


def report(db, addresses):
    rows = db.execute("SELECT chain,address,base_units,unit,status FROM balances ORDER BY chain,address").fetchall()
    checked = nonzero = errors = changes = 0
    for chain, address, amount, unit, status in rows:
        network = "evm" if chain.startswith("evm:") else "solana" if chain.startswith("solana:") else "bitcoin"
        if (network, address) not in addresses: continue
        if status != "ok": errors += 1; continue
        checked += 1
        previous = db.execute("SELECT h.base_units FROM balance_history h JOIN balances b ON b.chain=h.chain AND b.address=h.address WHERE h.chain=? AND h.address=? AND h.status='ok' AND h.checked_utc < b.checked_utc ORDER BY h.checked_utc DESC LIMIT 1", (chain, address)).fetchone()
        if previous and previous[0] != amount:
            changes += 1
            decimals = 18 if unit == "wei" else 9 if unit == "lamports" else 8
            delta = (Decimal(int(amount)) - Decimal(int(previous[0]))) / (Decimal(10) ** decimals)
            print(f"CHANGED {chain} {address} delta={delta}")
        if int(amount) <= 0: continue
        nonzero += 1
        decimals = 18 if unit == "wei" else 9 if unit == "lamports" else 8
        value = Decimal(int(amount)) / (Decimal(10) ** decimals)
        source_count = len(addresses.get((network, address), []))
        print(f"NONZERO {chain} {address} {value:f} ({source_count} source(s))")
    print(f"Cached={checked} nonzero={nonzero} changed={changes} errors={errors}; zero means native balance only")


def main(argv=None, *, archive_password=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("archive", type=Path, nargs="+", help="one or more encrypted Chrome/Brave wallet exports")
    ap.add_argument("--count", type=int, default=100)
    ap.add_argument("--evm-rpc", action="append", default=[], metavar="CHAIN_ID=URL")
    ap.add_argument("--solana-rpc")
    ap.add_argument("--bitcoin-esplora")
    ap.add_argument("--rpc-config", type=Path, help="JSON file containing EVM, Solana, and Bitcoin endpoint URLs")
    ap.add_argument("--bitcoin-delay", type=float, default=0.3)
    ap.add_argument("--batch-size", type=int, default=20)
    ap.add_argument("--db", type=Path, default=Path.home() / "wallet-balance-scan.sqlite3")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--tokens", action="store_true", help="check selected Ethereum and Solana tokens; successful results stay cached for seven days")
    ap.add_argument("--max-age-days", type=float, default=7, help="recheck successful balances older than this (default: 7)")
    args = ap.parse_args(argv)
    if not 1 <= args.count <= 1000: ap.error("--count must be 1..1000")
    if not 1 <= args.batch_size <= 100: ap.error("--batch-size must be 1..100")
    if args.bitcoin_delay < 0: ap.error("--bitcoin-delay must be nonnegative")
    if args.max_age_days <= 0: ap.error("--max-age-days must be positive")
    if args.rpc_config:
        config_path = args.rpc_config.expanduser().resolve()
        if not config_path.is_file(): ap.error(f"RPC config missing: {config_path}")
        if config_path.stat().st_mode & 0o077:
            ap.error("RPC config must be readable only by its owner (chmod 600)")
        config = json.loads(config_path.read_text())
        args.evm_rpc += [f"{chain_id}={url}" for chain_id, url in config.get("evm", {}).items()]
        args.solana_rpc = args.solana_rpc or config.get("solana")
        args.bitcoin_esplora = args.bitcoin_esplora or config.get("bitcoin_esplora")
    archive = load_archives(args.archive, password=archive_password)
    for failure in archive["failures"]:
        print(f"UNEXPORTED {failure.get('wallet', '?')} {failure['profile']}: {failure.get('reason', '?')}", flush=True)
    addresses, errors = build_addresses(archive, args.count)
    by_network = defaultdict(list)
    for (network, address) in addresses: by_network[network].append(address)
    print("Derived public addresses: " + ", ".join(f"{name}={len(items)}" for name, items in sorted(by_network.items())))
    if by_network["dogecoin"]:
        print("Dogecoin addresses are derived offline; no Dogecoin balance endpoint is configured.", flush=True)
    for error in errors: print("DERIVATION ERROR", error)
    if not (args.evm_rpc or args.solana_rpc or args.bitcoin_esplora):
        if args.tokens: ap.error("--tokens requires Ethereum mainnet and Solana RPC endpoints")
        print("No RPC endpoints supplied; offline derivation only. No balances checked.")
        return
    db = open_db(args.db.expanduser().resolve())
    if args.tokens:
        import scan_tokens
        scan_tokens.setup(db)
    evm_mainnet_url = None
    evm_specs = []
    for spec in args.evm_rpc:
        try:
            number, url = spec.split("=", 1)
            chain_id = int(number, 0)
            if not url.startswith(("http://", "https://")): raise ValueError
        except ValueError:
            ap.error("--evm-rpc must be CHAIN_ID=URL")
        evm_specs.append((chain_id, url))
    total_checks = sum(len(pending(db, f"evm:{chain_id}", by_network["evm"], args.refresh, args.max_age_days)) for chain_id, _ in evm_specs)
    if args.solana_rpc:
        total_checks += len(pending(db, "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", by_network["solana"], args.refresh, args.max_age_days))
    if args.bitcoin_esplora:
        total_checks += len(pending(db, "bitcoin:mainnet", by_network["bitcoin"], args.refresh, args.max_age_days))
    if args.tokens:
        total_checks += sum(scan_tokens.due(db, "evm:1", name, contract, address) for name, contract in scan_tokens.ETH_TOKENS.items() for address in by_network["evm"])
        total_checks += sum(scan_tokens.due(db, "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", name, mint, address) for name, mint in scan_tokens.SOL_TOKENS.items() for address in by_network["solana"])
    progress_lock = threading.Lock()
    completed_checks = 0
    print(f"Balance progress: 0/{total_checks}", flush=True)
    def advance(count):
        nonlocal completed_checks
        with progress_lock:
            completed_checks += count
            print(f"Balance progress: {min(completed_checks, total_checks)}/{total_checks}", flush=True)
    for chain_id, url in evm_specs:
        scan_evm(db, chain_id, url, by_network["evm"], args.batch_size, args.refresh, args.max_age_days, progress=advance)
        if chain_id == 1: evm_mainnet_url = url
    if args.solana_rpc: scan_solana(db, args.solana_rpc, by_network["solana"], args.refresh, args.max_age_days, progress=advance)
    if args.bitcoin_esplora: scan_bitcoin(db, args.bitcoin_esplora, by_network["bitcoin"], args.refresh, args.bitcoin_delay, args.max_age_days, progress=advance)
    if args.tokens:
        if not evm_mainnet_url or not args.solana_rpc:
            ap.error("--tokens requires Ethereum mainnet and Solana RPC endpoints")
        scan_tokens.scan_parallel(args.db.expanduser().resolve(), evm_mainnet_url, by_network["evm"], args.solana_rpc, by_network["solana"], args.batch_size, progress=advance)
        token_errors = scan_tokens.report(db, by_network["evm"], by_network["solana"])
    report(db, addresses)
    positive = set()
    for chain, address, amount, status in db.execute("SELECT chain,address,base_units,status FROM balances"):
        if status == "ok" and amount is not None and int(amount) > 0:
            positive.add(("evm" if chain.startswith("evm:") else "solana" if chain.startswith("solana:") else "bitcoin", address))
    if args.tokens:
        for chain, address, amount, status in db.execute("SELECT chain,address,base_units,status FROM token_balances"):
            if status == "ok" and amount is not None and int(amount) > 0:
                positive.add(("evm" if chain.startswith("evm:") else "solana", address))
    wallets = ("Doge Labs", "MetaMask", "Phantom", "Backpack", "Solflare", "Rabby", "Plug", "TON", "Uniswap", "DPal", "Exodus")
    sources = {}
    for network, address in positive:
        found = []
        for record in addresses.get((network, address), []):
            source = record["source"]
            wallet = next((name for name in wallets if source.startswith(name + " ")), None)
            if wallet is None:
                continue
            profile = source[len(wallet) + 1:].removesuffix(" imported key").removesuffix(" seed")
            browser, _, name = profile.partition("/")
            item = {"wallet": wallet, "browser": browser, "profile": name or profile}
            if item not in found:
                found.append(item)
        if found:
            sources[f"{network}|{address}"] = found
    source_path = Path.home() / ".local/state/wallet-scanner/sources.json"
    source_path.parent.mkdir(parents=True, exist_ok=True)
    temp_source = source_path.with_suffix(".tmp")
    fd = os.open(temp_source, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump({"saved_at": utc_now(), "sources": sources}, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temp_source, source_path)
    from mirror_public_cache import mirror
    mirror(source_path)
    db.close()
    if args.tokens and token_errors:
        raise SystemExit("Token checks remain incomplete; rerun to retry errors")


if __name__ == "__main__": main()
