"""Weekly public USD price snapshot for the desktop results view."""
import json
import os
import time
import urllib.request
from pathlib import Path

from scan_tokens import ETH_TOKENS, SOL_TOKENS

PRICE_CACHE = Path.home() / ".local/state/wallet-scanner/prices.json"
PRICE_MAX_AGE = 7 * 86400
PRICE_IDS = {("Ethereum", "ETH"): "coingecko:ethereum", ("Solana", "SOL"): "coingecko:solana"}
PRICE_IDS.update({("Ethereum", name): f"ethereum:{contract}" for name, contract in ETH_TOKENS.items()})
PRICE_IDS.update({("Solana", name): f"solana:{mint}" for name, mint in SOL_TOKENS.items()})


def read_prices(path=PRICE_CACHE):
    try:
        data = json.loads(path.read_text())
        if not isinstance(data.get("saved_at"), (int, float)) or not isinstance(data.get("coins"), dict):
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None


def get_prices(path=PRICE_CACHE):
    cached = read_prices(path)
    if cached and 0 <= time.time() - cached["saved_at"] < PRICE_MAX_AGE:
        return cached
    ids = ",".join(dict.fromkeys(PRICE_IDS.values()))
    request = urllib.request.Request(f"https://coins.llama.fi/prices/current/{ids}", headers={"User-Agent": "WalletScanner/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = json.load(response)
        coins = {}
        for key, item in body.get("coins", {}).items():
            if key in PRICE_IDS.values() and isinstance(item, dict) and isinstance(item.get("price"), (int, float)) and item["price"] > 0:
                coins[key] = {"price": str(item["price"]), "decimals": item.get("decimals")}
        if not coins:
            raise ValueError("price response contained no usable prices")
        data = {"saved_at": time.time(), "coins": coins}
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as output:
            json.dump(data, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
        if path == PRICE_CACHE:
            from mirror_public_cache import mirror
            mirror(path)
        return data
    except (OSError, ValueError, TypeError):
        if cached:
            return cached
        return None
