#!/usr/bin/env python3
"""Read-only bridge from OneWallet to the local scanner's public result cache."""
import json
import os
import subprocess
import struct
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("SNAP_REAL_HOME", Path.home()))
LOCAL_CACHE = HOME / ".local/state/wallet-scanner"
SNAP_CACHE = Path(os.environ["SNAP_USER_COMMON"]) / "OneWallet" if os.environ.get("SNAP_USER_COMMON") else None
CACHE = SNAP_CACHE or LOCAL_CACHE
PRICE_IDS = json.loads(Path(__file__).with_name("price-ids.json").read_text())


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return None


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as output:
        json.dump(data, output)
        output.flush()
        os.fsync(output.fileno())
    os.replace(temp, path)


def snapshot():
    balances = []
    saved_at = None
    try:
        data = read_json(CACHE / "results.json") or {}
        if isinstance(data.get("saved_at"), (int, float)) and isinstance(data.get("rows"), list):
            saved_at = data["saved_at"]
            for row in data["rows"][:100000]:
                if isinstance(row, list) and len(row) == 4 and all(isinstance(value, str) for value in row):
                    balances.append(row)
    except (OSError, ValueError, TypeError):
        pass
    prices = read_json(CACHE / "prices.json")
    if not isinstance(prices, dict) or not isinstance(prices.get("coins"), dict):
        prices = None
    source_data = read_json(CACHE / "sources.json") or {}
    sources = source_data.get("sources") if isinstance(source_data.get("sources"), dict) else {}
    return {"balances": balances, "savedAt": saved_at, "prices": prices, "sources": sources, "now": time.time()}


def handle(message):
    action = message.get("action") if isinstance(message, dict) else None
    if action == "openScanner":
        shared = Path(os.environ["SNAP_USER_COMMON"]) if os.environ.get("SNAP_USER_COMMON") else HOME / "snap/firefox/common"
        trigger = shared / "OneWallet/open-scanner.request"
        if not trigger.is_file():
            if not os.environ.get("SNAP_NAME") and Path("/usr/bin/onewallet-scanner").is_file():
                subprocess.Popen(["/usr/bin/onewallet-scanner"], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                return {"ok": True}
            return {"ok": False, "error": "Desktop launch service is unavailable"}
        fd = os.open(trigger, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        with os.fdopen(fd, "w") as output:
            output.write(f"{time.time_ns()}\n")
        return {"ok": True}
    if action == "snapshot":
        return {"ok": True, **snapshot()}
    if action == "prices":
        prices = read_json(CACHE / "prices.json")
        if not prices or not isinstance(prices.get("saved_at"), (int, float)) or time.time() - prices["saved_at"] >= 7 * 86400:
            ids = ",".join(PRICE_IDS.values())
            request = urllib.request.Request(f"https://coins.llama.fi/prices/current/{ids}", headers={"User-Agent": "OneWallet/1.0"})
            with urllib.request.urlopen(request, timeout=20) as response:
                body = json.load(response)
            coins = {key: {"price": str(value["price"]), "decimals": value.get("decimals")} for key, value in body.get("coins", {}).items() if key in PRICE_IDS.values() and isinstance(value, dict) and isinstance(value.get("price"), (int, float)) and value["price"] > 0}
            if not coins:
                raise ValueError("No prices available")
            write_json(CACHE / "prices.json", {"saved_at": time.time(), "coins": coins})
        return {"ok": True, **snapshot()}
    return {"ok": False, "error": "Unknown action"}


def main():
    source = sys.stdin.buffer
    target = sys.stdout.buffer
    while True:
        size_bytes = source.read(4)
        if len(size_bytes) != 4:
            break
        size = struct.unpack("=I", size_bytes)[0]
        if size > 1024 * 1024:
            break
        body = source.read(size)
        if len(body) != size:
            break
        try:
            response = handle(json.loads(body))
        except Exception as exc:
            response = {"ok": False, "error": str(exc)}
        encoded = json.dumps(response, separators=(",", ":")).encode()
        target.write(struct.pack("=I", len(encoded)))
        target.write(encoded)
        target.flush()


if __name__ == "__main__":
    main()
