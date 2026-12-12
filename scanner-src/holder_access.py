"""Local Solana key storage and the OneWallet pre-scan access check."""
import base64
import json
import os
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from solders.keypair import Keypair
from solders.pubkey import Pubkey

RPC_URL = "https://solana-rpc.publicnode.com"
MINT = Pubkey.from_string("AZNqExbfcX62v3Hf5XBJiMKSyVPoyZdiFF4ceKaXpump")
ASSOCIATED_TOKEN_PROGRAM = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
TOKEN_PROGRAMS = (
    Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"),
    Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"),
)
ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
AAD = b"OneWallet desktop holder key v1"


def vault_path():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_STATE_HOME")
    return Path(base) / "onewallet" / "holder-key.json" if base else Path.home() / ".local/state/onewallet/holder-key.json"


def _secret_bytes(value):
    value = value.strip()
    if value.startswith("["):
        numbers = json.loads(value)
        if not isinstance(numbers, list) or len(numbers) != 64 or any(type(n) is not int or n < 0 or n > 255 for n in numbers):
            raise ValueError("Enter a 64-byte Solana private key.")
        raw = bytes(numbers)
    else:
        number = 0
        for char in value:
            if char not in ALPHABET:
                raise ValueError("Invalid Solana private key format.")
            number = number * 58 + ALPHABET.index(char)
        raw = b"\0" * (len(value) - len(value.lstrip("1"))) + number.to_bytes((number.bit_length() + 7) // 8, "big")
    if len(raw) != 64:
        raise ValueError("Enter a 64-byte Solana private key.")
    keypair = Keypair.from_seed(raw[:32])
    if bytes(keypair.pubkey()) != raw[32:]:
        raise ValueError("Solana private key does not match its public address.")
    return raw, keypair.pubkey()


def _derive_key(password, salt):
    return PBKDF2HMAC(algorithm=SHA256(), length=32, salt=salt, iterations=350000).derive(password.encode("utf-8"))


def import_private_key(value, password, *, replace=False):
    if len(password) < 12:
        raise ValueError("Use a OneWallet password of at least 12 characters.")
    path = vault_path()
    if path.exists() and not replace:
        raise FileExistsError("An access key is already imported on this computer.")
    raw, _ = _secret_bytes(value)
    salt, nonce = os.urandom(16), os.urandom(12)
    encrypted = AESGCM(_derive_key(password, salt)).encrypt(nonce, raw, AAD)
    record = {"version": 1, "salt": base64.b64encode(salt).decode(), "nonce": base64.b64encode(nonce).decode(), "encrypted": base64.b64encode(encrypted).decode()}
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".holder-key-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(record, output)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _imported_address(password):
    path = vault_path()
    if not path.is_file():
        raise RuntimeError("To use the scanner, you need a premium subscription or an imported Solana wallet holding at least $5 in $OneWallet tokens.")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("version") != 1:
            raise ValueError("Unsupported vault version")
        salt = base64.b64decode(record["salt"], validate=True)
        nonce = base64.b64decode(record["nonce"], validate=True)
        encrypted = base64.b64decode(record["encrypted"], validate=True)
        if len(salt) != 16 or len(nonce) != 12:
            raise ValueError("Invalid vault record")
        raw = AESGCM(_derive_key(password, salt)).decrypt(nonce, encrypted, AAD)
        if len(raw) != 64:
            raise ValueError("Invalid secret length")
        keypair = Keypair.from_seed(raw[:32])
        if bytes(keypair.pubkey()) != raw[32:]:
            raise ValueError("Invalid secret key")
        return keypair.pubkey()
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("Incorrect OneWallet password or damaged key vault.") from None
    except Exception:
        raise RuntimeError("Incorrect OneWallet password or damaged key vault.") from None


def _rpc(method, params):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = urllib.request.Request(RPC_URL, payload, {"Content-Type": "application/json", "User-Agent": "OneWallet/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.load(response)
    except (OSError, ValueError):
        raise RuntimeError("Could not verify OneWallet holdings. Scan remains locked.") from None
    if not isinstance(result, dict) or "error" in result or "result" not in result:
        raise RuntimeError("Could not verify OneWallet holdings. Scan remains locked.")
    return result["result"]


def require_holder(password):
    owner = _imported_address(password)
    accounts = [str(Pubkey.find_program_address([bytes(owner), bytes(program), bytes(MINT)], ASSOCIATED_TOKEN_PROGRAM)[0]) for program in TOKEN_PROGRAMS]
    result = _rpc("getMultipleAccounts", [accounts, {"encoding": "jsonParsed", "commitment": "confirmed"}])
    values = result.get("value") if isinstance(result, dict) else None
    if not isinstance(values, list) or len(values) != len(accounts):
        raise RuntimeError("Could not verify OneWallet holdings. Scan remains locked.")
    raw_total, decimals = 0, None
    for account in values:
        if account is None:
            continue
        info = account.get("data", {}).get("parsed", {}).get("info", {})
        if info.get("owner") != str(owner) or info.get("mint") != str(MINT):
            raise RuntimeError("Token account did not match the imported wallet.")
        token = info.get("tokenAmount", {})
        amount, digits = token.get("amount"), token.get("decimals")
        if not isinstance(amount, str) or not amount.isdecimal() or type(digits) is not int or not 0 <= digits <= 18 or decimals is not None and decimals != digits:
            raise RuntimeError("Invalid OneWallet token balance response.")
        raw_total += int(amount)
        decimals = digits
    if decimals is None or raw_total * 862 < 5 * 100000000 * 10 ** decimals:
        raise RuntimeError("Hold at least $5 of OneWallet tokens to start a scan.")
