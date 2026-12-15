"""Optional weekly, batched ERC-20 and SPL token balance checks."""
from datetime import datetime, timedelta, timezone
import base64
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from decimal import Decimal

from solders.pubkey import Pubkey

from scan_balances import chunks, request_json, rpc, utc_now


ETH_TOKENS = {
    "USDT": "0xdac17f958d2ee523a2206206994597c13d831ec7",
    "USDC": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
    "LINK": "0x514910771af9ca656af840dff83e8264ecf986ca",
    "WBTC": "0x2260fac5e5542a773aa44fbcfedf7c193bc2c599",
    "DAI": "0x6b175474e89094c44da98b954eedeac495271d0f",
    "SAI": "0x89d24a6b4ccb1b6faa2625fe562bdd9a23260359",
    "UNI": "0x1f9840a85d5af5bf1d1762f925bdaddc4201f984",
    "WETH": "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2",
}
ETH_DECIMALS = {"USDT": 6, "USDC": 6, "LINK": 18, "WBTC": 8, "DAI": 18, "SAI": 18, "UNI": 18, "WETH": 18}
SOL_TOKENS = {
    "USDG": "2u1tszSeqZ3qBWF3uNGPFc8TzMk2tdiwknnRMWGWjGWH",
    "PUMP": "pumpCmXqMfrsAkQ5r49WcJnRayYRqmXz6ae8H7H9Dfn",
    "USDC": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "BBSOL": "Bybit2vBJGhPF52GBdNaQfUJ6ZpThSgHBobjWZpLPb4B",
    "JUP": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
}
TOKEN_PROGRAMS = (
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
)


def setup(db):
    db.execute("CREATE TABLE IF NOT EXISTS token_balances (chain TEXT NOT NULL, token TEXT NOT NULL, contract TEXT NOT NULL, address TEXT NOT NULL, base_units TEXT, status TEXT NOT NULL, checked_utc TEXT NOT NULL, PRIMARY KEY(chain,contract,address))")
    db.execute("CREATE TABLE IF NOT EXISTS token_balance_history (chain TEXT NOT NULL, token TEXT NOT NULL, contract TEXT NOT NULL, address TEXT NOT NULL, base_units TEXT, status TEXT NOT NULL, checked_utc TEXT NOT NULL)")
    db.commit()


def due(db, chain, token, contract, address):
    row = db.execute("SELECT status,checked_utc FROM token_balances WHERE chain=? AND contract=? AND address=?", (chain, contract, address)).fetchone()
    if not row or row[0] != "ok":
        return True
    try:
        checked = datetime.fromisoformat(row[1])
        return checked.tzinfo is None or checked <= datetime.now(timezone.utc) - timedelta(days=7)
    except (ValueError, TypeError):
        return True


def save(db, chain, token, contract, address, amount):
    checked = utc_now()
    status = "ok" if amount is not None else "error"
    value = str(amount) if amount is not None else None
    params = (chain, token, contract, address, value, status, checked)
    db.execute("INSERT OR REPLACE INTO token_balances VALUES (?,?,?,?,?,?,?)", params)
    db.execute("INSERT INTO token_balance_history VALUES (?,?,?,?,?,?,?)", params)
    if amount is not None and amount > 0:
        print(f"NONZERO TOKEN {chain} {token} {address} raw={amount}", flush=True)


def batch_results(url, payload):
    response = request_json(url, payload)
    if not isinstance(response, list) or len(response) != len(payload):
        raise ValueError("incomplete RPC batch")
    indexed = {}
    for item in response:
        if not isinstance(item, dict) or item.get("id") in indexed:
            raise ValueError("duplicate or malformed RPC result")
        indexed[item.get("id")] = item
    if set(indexed) != {item["id"] for item in payload}:
        raise ValueError("mismatched RPC batch IDs")
    return indexed


def evm(db, url, addresses, batch_size, retry_only=False, failure_streak=0, progress=None):
    print("Ethereum tokens: requesting chain ID", flush=True)
    if int(rpc(url, "eth_chainId", []), 16) != 1:
        raise ValueError("token scan requires Ethereum mainnet RPC")
    chain = "evm:1"
    jobs = [(name, contract, address) for name, contract in ETH_TOKENS.items() for address in addresses if due(db, chain, name, contract, address) and (not retry_only or is_error(db, chain, contract, address))]
    print(f"Ethereum tokens: {len(jobs)} checks due", flush=True)
    failures = failure_streak
    completed = 0
    for batch in chunks(jobs, batch_size):
        payload = [{"jsonrpc": "2.0", "id": i, "method": "eth_call", "params": [{"to": contract, "data": "0x70a08231" + address[2:].lower().zfill(64)}, "latest"]} for i, (_, contract, address) in enumerate(batch)]
        print(f"Ethereum RPC request: {completed + 1}-{completed + len(batch)} of {len(jobs)}", flush=True)
        batch_errors = 0
        try:
            results = batch_results(url, payload)
            for i, (name, contract, address) in enumerate(batch):
                result = results[i].get("result")
                try:
                    if "error" in results[i] or not isinstance(result, str) or len(result) != 66:
                        raise ValueError("invalid token balance")
                    amount = int(result[2:], 16)
                except ValueError:
                    amount = None
                    batch_errors += 1
                save(db, chain, name, contract, address, amount)
        except Exception:
            for name, contract, address in batch:
                save(db, chain, name, contract, address, None)
            batch_errors = len(batch)
        failures = failures + 1 if batch_errors else 0
        db.commit()
        completed += len(batch)
        print(f"Ethereum RPC result: {completed}/{len(jobs)} checked, {batch_errors} errors in this request", flush=True)
        if progress and not retry_only: progress(len(batch))
        if retry_only and failures >= 5:
            print("Ethereum tokens: stopped after five failed retry batches in a row", flush=True)
            break
    return failures


def solana(db, url, addresses, batch_size, retry_only=False, failure_streak=0, progress=None):
    print("Solana tokens: requesting genesis hash", flush=True)
    genesis = rpc(url, "getGenesisHash", [])
    if genesis != "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d":
        raise ValueError("token scan requires Solana mainnet RPC")
    chain = f"solana:{genesis}"
    mint_names = list(SOL_TOKENS)
    mint_addresses = list(SOL_TOKENS.values())
    print("Solana tokens: requesting five mint accounts", flush=True)
    mints = rpc(url, "getMultipleAccounts", [mint_addresses, {"encoding": "base64", "commitment": "finalized", "dataSlice": {"offset": 0, "length": 0}}]).get("value")
    if not isinstance(mints, list) or len(mints) != len(mint_names):
        raise ValueError("could not verify Solana token mints")
    programs = {}
    for name, account in zip(mint_names, mints):
        if not isinstance(account, dict) or account.get("owner") not in TOKEN_PROGRAMS:
            raise ValueError(f"unexpected program for {name} mint")
        programs[name] = account["owner"]
    ata_program = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
    jobs = []
    for address in addresses:
        owner = Pubkey.from_string(address)
        for name, mint in SOL_TOKENS.items():
            if due(db, chain, name, mint, address) and (not retry_only or is_error(db, chain, mint, address)):
                program = Pubkey.from_string(programs[name])
                ata, _ = Pubkey.find_program_address([bytes(owner), bytes(program), bytes(Pubkey.from_string(mint))], ata_program)
                jobs.append((name, mint, address, str(ata), programs[name]))
    print(f"Solana tokens: {len(jobs)} associated accounts due", flush=True)
    failures = failure_streak
    completed = 0
    for batch in chunks(jobs, 100):
        print(f"Solana RPC request: {completed + 1}-{completed + len(batch)} of {len(jobs)}", flush=True)
        batch_errors = 0
        try:
            result = rpc(url, "getMultipleAccounts", [[job[3] for job in batch], {"encoding": "base64", "commitment": "finalized", "dataSlice": {"offset": 64, "length": 8}}])
            values = result.get("value")
            if not isinstance(values, list) or len(values) != len(batch):
                raise ValueError("incomplete Solana account batch")
            for (name, mint, address, _, program), account in zip(batch, values):
                try:
                    if account is None:
                        amount = 0
                    else:
                        if account.get("owner") != program:
                            raise ValueError("unexpected token account program")
                        encoded, encoding = account["data"]
                        raw = base64.b64decode(encoded, validate=True)
                        if encoding != "base64" or len(raw) != 8:
                            raise ValueError("invalid token account data")
                        amount = int.from_bytes(raw, "little")
                    save(db, chain, name, mint, address, amount)
                except (KeyError, TypeError, ValueError):
                    save(db, chain, name, mint, address, None)
                    batch_errors += 1
        except Exception:
            for name, mint, address, _, _ in batch:
                save(db, chain, name, mint, address, None)
            batch_errors = len(batch)
        failures = failures + 1 if batch_errors else 0
        db.commit()
        completed += len(batch)
        print(f"Solana RPC result: {completed}/{len(jobs)} checked, {batch_errors} errors in this request", flush=True)
        if progress and not retry_only: progress(len(batch))
        if retry_only and failures >= 5:
            print("Solana tokens: stopped after five failed retry batches in a row", flush=True)
            break
    return failures


def is_error(db, chain, contract, address):
    row = db.execute("SELECT status FROM token_balances WHERE chain=? AND contract=? AND address=?", (chain, contract, address)).fetchone()
    return bool(row and row[0] == "error")


def report(db, evm_addresses, solana_addresses):
    expected = {
        ("evm:1", contract, address)
        for contract in ETH_TOKENS.values() for address in evm_addresses
    }
    expected.update({
        ("solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", mint, address)
        for mint in SOL_TOKENS.values() for address in solana_addresses
    })
    checked = nonzero = errors = 0
    positive = []
    for chain, token, contract, address, amount, status in db.execute("SELECT chain,token,contract,address,base_units,status FROM token_balances"):
        if (chain, contract, address) not in expected:
            continue
        checked += 1
        if status != "ok":
            errors += 1
            continue
        if amount is not None and int(amount) > 0:
            nonzero += 1
            if chain == "evm:1":
                value = Decimal(int(amount)) / (Decimal(10) ** ETH_DECIMALS[token])
                positive.append((token, address, value))
            else:
                print(f"NONZERO {chain} {token} {address} {amount} base units", flush=True)
    print("Ethereum mainnet positive token balances (including cached results):", flush=True)
    for token, address, value in sorted(positive):
        print(f"NONZERO evm:1 {token} {address} {value:f}", flush=True)
    if not positive:
        print("None among the selected Ethereum tokens", flush=True)
    print(f"Selected token cache: checked={checked}/{len(expected)} nonzero={nonzero} errors={errors}", flush=True)
    return errors + (len(expected) - checked)


def scan_parallel(db_path, evm_url, evm_addresses, solana_url, solana_addresses, batch_size, progress=None):
    """Run the two independent RPC scans with one SQLite connection per thread."""
    def run(scanner, url, addresses, size, chain):
        connection = sqlite3.connect(db_path, timeout=30)
        try:
            connection.execute("PRAGMA busy_timeout=30000")
            try:
                streak = scanner(connection, url, addresses, size, progress=progress)
                first_error = False
            except Exception as exc:
                print(f"{chain}: initial request failed ({type(exc).__name__}); retrying after the other chain finishes", flush=True)
                first_error = True
                streak = 1
            return first_error, streak
        finally:
            connection.close()

    print("Starting Ethereum and Solana token scans in parallel", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ethereum = pool.submit(run, evm, evm_url, evm_addresses, batch_size, "Ethereum tokens")
        solana_scan = pool.submit(run, solana, solana_url, solana_addresses, batch_size, "Solana tokens")
        first_errors = (ethereum.result(), solana_scan.result())

    def retry(scanner, url, addresses, size, chain, initial_error, initial_streak):
        connection = sqlite3.connect(db_path, timeout=30)
        try:
            connection.execute("PRAGMA busy_timeout=30000")
            streak = initial_streak
            address_set = set(addresses)
            contract_set = set(ETH_TOKENS.values() if chain == "evm:1" else SOL_TOKENS.values())
            while streak < 5:
                remaining = sum(address in address_set and contract in contract_set for contract, address in connection.execute("SELECT contract,address FROM token_balances WHERE chain=? AND status='error'", (chain,)))
                if not remaining and not initial_error:
                    return
                print(f"{chain}: retrying {remaining} failed token checks", flush=True)
                time.sleep(min(2 ** streak, 16))
                try:
                    streak = scanner(connection, url, addresses, size, retry_only=not initial_error, failure_streak=streak)
                    initial_error = False
                except Exception as exc:
                    streak += 1
                    print(f"{chain}: retry request failed ({type(exc).__name__}); consecutive failures={streak}", flush=True)
            print(f"{chain}: five consecutive retry failures; remaining errors stay retryable", flush=True)
        finally:
            connection.close()

    print("Main passes finished; retrying any failed token checks", flush=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        ethereum = pool.submit(retry, evm, evm_url, evm_addresses, batch_size, "evm:1", *first_errors[0])
        solana_scan = pool.submit(retry, solana, solana_url, solana_addresses, batch_size, "solana:5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", *first_errors[1])
        ethereum.result()
        solana_scan.result()
