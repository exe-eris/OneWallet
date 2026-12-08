"""Read-only Chrome wallet adapters. All LevelDB access uses disposable copies."""
import base64
import hashlib
import json
import subprocess
from pathlib import Path

from nacl.secret import SecretBox
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from export_phantom import read_leveldb_snapshot
from export_phantom import Mnemonic

BACKPACK = "aflkmfhebedbjioipglgcbcmnbpgliof"
SOLFLARE = "bhhhlbepdkbapadjdnnojkbgioiodbic"
RABBY = "acmacodkjbdgmoleebolmdjonilkdbch"
DOGE_LABS = "jiepnaheligkibgcjgjepjfppgbcghmp"
PLUG = "cfbfdhimifdmdehjmkdobpcjfefblkjm"
TON = "nphplpgoakhhjchkkhmiggakijnkhfnd"
UNISWAP = "nnpmfplkfogfpmcngplhnbdnnilmcdcg"
DPAL = "lmkncnlpeipongihbffpljgehamdebgi"
EXODUS = "aholpfdialjgjfhomihkjbmgjidlcdno"


def _text_passwords(passwords):
    return [item.decode("utf-8") if isinstance(item, bytes) else item for item in passwords]


def standard_seed_phrases(value):
    """Find BIP39 phrases in decrypted wallet records, without guessing from arbitrary strings."""
    validator = Mnemonic("english")
    found = []

    def visit(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if key == "mnemonic" and isinstance(child, str):
                    phrase = " ".join(child.strip().split())
                    if validator.check(phrase) and phrase not in found:
                        found.append(phrase)
                else:
                    visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)

    visit(value)
    return found


def rabby_imported_evm_keys(keyrings):
    keys = []
    if not isinstance(keyrings, list):
        return keys
    for item in keyrings:
        if not isinstance(item, dict) or item.get("type") != "Simple Key Pair":
            continue
        data = item.get("data")
        if not isinstance(data, list):
            continue
        for key in data:
            if not isinstance(key, str):
                continue
            try:
                if len(bytes.fromhex(key.removeprefix("0x"))) == 32 and key not in keys:
                    keys.append(key)
            except ValueError:
                continue
    return keys


def rabby_seed_records(keyrings):
    result = []
    validator = Mnemonic("english")
    if not isinstance(keyrings, list):
        return result
    for item in keyrings:
        if not isinstance(item, dict) or not isinstance(item.get("data"), dict):
            continue
        data = item["data"]
        phrase = data.get("mnemonic")
        path = data.get("hdPath")
        if not isinstance(phrase, str) or not isinstance(path, str):
            continue
        phrase = " ".join(phrase.strip().split())
        if not validator.check(phrase) or not path.startswith("m/"):
            continue
        record = {"phrase": phrase, "hd_path": path}
        if record not in result:
            result.append(record)
    return result


def uniswap_seeds_and_keys(vaults):
    seeds, keys = [], []
    if not isinstance(vaults, dict):
        return seeds, keys
    validator = Mnemonic("english")
    for name, clear in vaults.items():
        if not isinstance(clear, str):
            continue
        if ".mnemonic." in name:
            phrase = " ".join(clear.strip().split())
            if validator.check(phrase) and phrase not in seeds:
                seeds.append(phrase)
        elif ".privateKey." in name:
            try:
                if len(bytes.fromhex(clear.removeprefix("0x"))) == 32 and clear not in keys:
                    keys.append(clear)
            except ValueError:
                continue
    return seeds, keys


def backpack_imported_keys(vault):
    result = []
    users = vault.get("users") if isinstance(vault, dict) else None
    if not isinstance(users, dict):
        return result
    for user in users.values():
        blockchains = user.get("blockchains") if isinstance(user, dict) else None
        if not isinstance(blockchains, dict):
            continue
        for blockchain, state in blockchains.items():
            keyring = state.get("importedKeyring") if isinstance(state, dict) else None
            descriptors = keyring.get("walletDescriptors") if isinstance(keyring, dict) else None
            if not isinstance(descriptors, list):
                continue
            for item in descriptors:
                if not isinstance(item, dict) or not isinstance(item.get("privateKey"), str):
                    continue
                row = {"blockchain": blockchain, "private_key": item["privateKey"], "public_key": item.get("publicKey")}
                if row not in result:
                    result.append(row)
    return result


def extension_records(profile: Path, extension_id: str):
    db = profile / "Local Extension Settings" / extension_id
    if not db.is_dir():
        return None
    encoded = read_leveldb_snapshot(db, "--raw-json")
    return {key: json.loads(base64.b64decode(value)) for key, value in encoded.items()}


def decrypt_box(record, password, *, backpack=False):
    if backpack:
        if record.get("version") != 3:
            raise ValueError("unsupported Backpack vault version")
        ciphertext, nonce, salt = (record[k] for k in ("ciphertext", "nonce", "salt"))
        password = "bp_sha256_" + base64.b64encode(hashlib.sha256(password.encode()).digest()).decode() if not password.startswith("bp_sha256_") else password
    else:
        if record.get("encoding") != "base64":
            raise ValueError("unsupported Solflare encoding")
        ciphertext, nonce, salt = (record[k] for k in ("encrypted64", "nonce64", "salt64"))
    if record.get("kdf") != "pbkdf2" or record.get("digest") != "sha256":
        raise ValueError("unsupported wallet key derivation")
    iterations = record.get("iterations")
    if not isinstance(iterations, int) or not 1 <= iterations <= 2_000_000:
        raise ValueError("invalid iteration count")
    key = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt, validate=True), iterations, 32)
    plain = SecretBox(key).decrypt(base64.b64decode(ciphertext, validate=True), base64.b64decode(nonce, validate=True))
    return json.loads(plain)


def unlock_backpack(records, passwords):
    passwords = _text_passwords(passwords)
    vault = records.get("keyring-store-v2")
    if not isinstance(vault, dict):
        return None
    for password in passwords:
        try:
            return decrypt_box(vault, password, backpack=True)
        except Exception:
            continue
    raise ValueError("no saved password unlocked Backpack")


def unlock_solflare(records, passwords):
    passwords = _text_passwords(passwords)
    vaults = {}
    failed = []
    for name in ("solflaredata", "walletdata"):
        wrapper = records.get(name)
        if not isinstance(wrapper, dict) or not isinstance(wrapper.get("data"), dict):
            continue
        if not wrapper.get("locked"):
            vaults[name] = wrapper["data"]
            continue
        for password in passwords:
            try:
                vaults[name] = decrypt_box(wrapper["data"], password)
                break
            except Exception:
                continue
        else:
            failed.append(name)
    if vaults:
        if failed:
            vaults["_failed_vault_records"] = failed
        return vaults
    if failed:
        raise ValueError("no saved password unlocked Solflare")
    return None


def unlock_keyring_state(records, passwords, *, doge_labs=False):
    passwords = _text_passwords(passwords)
    state = records.get("keyringState")
    if not isinstance(state, dict) or not state.get("vault"):
        return None
    vault = json.loads(state["vault"])
    metadata = vault.get("keyMetadata") or {}
    if doge_labs:
        # Doge Labs extension source uses PBKDF2-SHA256 with 10,000 rounds.
        iterations = 10_000
    else:
        if metadata.get("algorithm") != "PBKDF2":
            raise ValueError("unsupported Rabby vault algorithm")
        iterations = (metadata.get("params") or {}).get("iterations")
    if not isinstance(iterations, int) or not 1 <= iterations <= 2_000_000:
        raise ValueError("invalid vault iteration count")
    salt = base64.b64decode(vault["salt"], validate=True)
    iv = base64.b64decode(vault["iv"], validate=True)
    encrypted = base64.b64decode(vault["data"], validate=True)
    for password in passwords:
        try:
            key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations, 32)
            return json.loads(AESGCM(key).decrypt(iv, encrypted, None))
        except Exception:
            continue
    raise ValueError("no saved password unlocked keyring")


def unlock_plug(records, passwords):
    passwords = _text_passwords(passwords)
    raw = records.get("plug-vault")
    if not isinstance(raw, str):
        return None
    vault = json.loads(raw)
    metadata = vault.get("keyMetadata") or {}
    if metadata.get("algorithm") != "PBKDF2":
        raise ValueError("unsupported Plug vault algorithm")
    iterations = (metadata.get("params") or {}).get("iterations")
    if not isinstance(iterations, int) or not 1 <= iterations <= 2_000_000:
        raise ValueError("invalid Plug iteration count")
    salt = base64.b64decode(vault["salt"], validate=True)
    iv = base64.b64decode(vault["iv"], validate=True)
    encrypted = base64.b64decode(vault["data"], validate=True)
    for password in passwords:
        try:
            key = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations, 32)
            return json.loads(AESGCM(key).decrypt(iv, encrypted, None))
        except Exception:
            continue
    raise ValueError("no saved password unlocked Plug")


def unlock_ton(records, passwords):
    passwords = _text_passwords(passwords)
    accounts = records.get("accounts")
    if not isinstance(accounts, dict):
        return None
    result = {}
    for account_id, account in accounts.items():
        encrypted = account.get("mnemonicEncrypted") if isinstance(account, dict) else None
        if not encrypted:
            continue
        for password in passwords:
            try:
                if ":" in encrypted:
                    salt_hex, iv_hex, ciphertext = encrypted.split(":", 2)
                    key = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 100_000, 32)
                    iv = bytes.fromhex(iv_hex)
                    cipher = base64.b64decode(ciphertext, validate=True)
                else:
                    key = hashlib.sha256(password.encode()).digest()
                    iv = bytes.fromhex(encrypted[:24])
                    cipher = base64.b64decode(encrypted[24:], validate=True)
                words = AESGCM(key).decrypt(iv, cipher, None).decode().split(",")
                if len(words) not in (12, 15, 18, 21, 24):
                    raise ValueError("invalid TON recovery phrase")
                result[account_id] = words
                break
            except Exception:
                continue
        else:
            raise ValueError(f"no saved password unlocked TON account {account_id}")
    return result


def unlock_uniswap(records, passwords):
    passwords = _text_passwords(passwords)
    encrypted = {name: json.loads(value) for name, value in records.items()
                 if name.startswith(("com.uniswap.web.mnemonic.", "com.uniswap.web.privateKey."))}
    if not encrypted:
        return None
    result = {}
    session_keys = []
    failed = []
    for name, vault in sorted(encrypted.items(), key=lambda row: ".privateKey." in row[0]):
        if vault.get("name") != "PBKDF2" or vault.get("hash") != "SHA-256":
            raise ValueError("unsupported Uniswap vault algorithm")
        count = vault.get("iterations")
        if not isinstance(count, int) or not 1 <= count <= 2_000_000:
            raise ValueError("invalid Uniswap iteration count")
        def byte_string(field):
            values = [int(item) for item in vault[field].split(",")]
            if not values or any(item < 0 or item > 255 for item in values):
                raise ValueError("invalid Uniswap byte array")
            return bytes(values)
        salt, iv, ciphertext = (byte_string(key) for key in ("salt", "iv", "ciphertext"))
        candidate_keys = []
        if ".privateKey." in name:
            candidate_keys.extend(session_keys)
        candidate_keys.extend(hashlib.pbkdf2_hmac("sha256", password.encode(), salt, count, 32) for password in passwords)
        for key in candidate_keys:
            try:
                # Uniswap authenticates each secret against its address suffix.
                result[name] = AESGCM(key).decrypt(iv, ciphertext, name.rsplit(".", 1)[1].encode()).decode()
                if ".mnemonic." in name and key not in session_keys:
                    session_keys.append(key)
                break
            except Exception:
                continue
        else:
            failed.append(name)
    if result:
        if failed:
            result["_failed_vault_records"] = failed
        return result
    raise ValueError("no saved password unlocked Uniswap")


def unlock_dpal(profile, records, passwords):
    passwords = _text_passwords(passwords)
    vault = records.get("wallet")
    if not isinstance(vault, dict) or not all(isinstance(vault.get(k), str) for k in ("data", "iv", "salt")):
        return None
    extension = profile / "Extensions" / DPAL
    library = next(extension.glob("*/static/dogejs/cryptoJs-lib.js"), None)
    if library is None:
        raise ValueError("DPal decryption library missing")
    helper = Path(__file__).with_name("dpal_decrypt.js")
    for password in passwords:
        request = {"library": str(library), "vault": vault, "password": password}
        run = subprocess.run(["node", str(helper)], input=json.dumps(request), text=True,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15)
        if run.returncode == 0:
            try:
                return json.loads(run.stdout)
            except json.JSONDecodeError:
                continue
    raise ValueError("no saved password unlocked DPal")


def unlock_exodus(records, passwords):
    passwords = _text_passwords(passwords)
    encoded = records.get("!wallet!seed")
    if not isinstance(encoded, str):
        return None
    container = base64.b64decode(encoded, validate=True)
    if container[:4] != b"SECO" or len(container) < 512:
        raise ValueError("unsupported Exodus container")
    import struct
    salt = container[256:288]
    n, r, p = struct.unpack(">III", container[288:300])
    if (n, r, p) != (16384, 8, 1) or container[300:332].split(b"\0")[0] != b"aes-256-gcm":
        raise ValueError("unsupported Exodus cryptography")
    key_iv, key_tag, encrypted_key = container[332:344], container[344:360], container[360:392]
    blob_iv, blob_tag = container[392:404], container[404:420]
    blob_len = struct.unpack(">I", container[512:516])[0]
    if len(container) != 516 + blob_len:
        raise ValueError("invalid Exodus container length")
    encrypted_blob = container[516:]
    if hashlib.sha256(container[256:512] + container[512:516] + encrypted_blob).digest() != container[224:256]:
        raise ValueError("Exodus container checksum failed")
    for password in passwords:
        try:
            wrapping_key = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
            blob_key = AESGCM(wrapping_key).decrypt(key_iv, encrypted_key + key_tag, None)
            return AESGCM(blob_key).decrypt(blob_iv, encrypted_blob + blob_tag, None)
        except Exception:
            continue
    raise ValueError("no saved password unlocked Exodus")
