"""Derive public wallet addresses from an encrypted Chrome wallet export in memory."""
import sys
import re
from pathlib import Path

sys.path.insert(0, str(Path(__file__).with_name("balance_vendor")))
from bip_utils import (
    Base58Encoder, Bip32Secp256k1, Bip32Slip10Ed25519,
    Bip39MnemonicValidator, Bip39SeedGenerator, Bip44, Bip44Changes, Bip44Coins, Bip84, Bip84Coins,
    Bip86, Bip86Coins, EthAddrEncoder, Secp256k1PrivateKey,
)


def evm_address(node):
    return EthAddrEncoder.EncodeKey(node.PublicKey().RawUncompressed().ToBytes())


def solana_address(node):
    return Base58Encoder.Encode(node.PublicKey().RawCompressed().ToBytes()[1:])


def derive_seed(phrase, wallet, count=100, evm_base_path=None):
    if not 1 <= count <= 1000:
        raise ValueError("address count must be between 1 and 1000")
    if not Bip39MnemonicValidator().IsValid(phrase):
        raise ValueError("invalid BIP39 recovery phrase")
    seed = Bip39SeedGenerator(phrase).Generate()
    if wallet in ("DPal", "Doge Labs"):
        doge = Bip44.FromSeed(seed, Bip44Coins.DOGECOIN).Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
        for index in range(count):
            yield {"wallet": wallet, "network": "dogecoin", "path_group": "legacy", "index": index,
                   "path": f"m/44'/3'/0'/0/{index}", "address": doge.AddressIndex(index).PublicKey().ToAddress()}
        return
    if wallet == "Backpack":
        for index in range(count):
            path = f"m/44'/60'/{index}'/0'"
            node = Bip32Secp256k1.FromSeed(seed).DerivePath(path)
            yield {"wallet": wallet, "network": "evm", "path_group": "backpack", "index": index, "path": path, "address": evm_address(node)}
    elif wallet == "Uniswap":
        for index in range(count):
            path = f"m/44'/60'/{index}'/0/0"
            node = Bip32Secp256k1.FromSeed(seed).DerivePath(path)
            yield {"wallet": wallet, "network": "evm", "path_group": "uniswap", "index": index, "path": path, "address": evm_address(node)}
    else:
        path_prefix = evm_base_path or "m/44'/60'/0'/0"
        if not re.fullmatch(r"m(?:/[0-9]+'?){1,10}", path_prefix):
            raise ValueError("invalid EVM derivation path")
        evm_base = Bip32Secp256k1.FromSeed(seed).DerivePath(path_prefix)
        for index in range(count):
            yield {"wallet": wallet, "network": "evm", "path_group": "default", "index": index, "path": f"{path_prefix}/{index}", "address": evm_address(evm_base.ChildKey(index))}
    if wallet not in ("Phantom", "MetaMask", "Backpack"):
        return
    sol_base = Bip32Slip10Ed25519.FromSeed(seed).DerivePath("m/44'/501'")
    for index in range(count):
        node = sol_base.DerivePath(f"{index}'/0'")
        yield {"wallet": wallet, "network": "solana", "path_group": "default", "index": index, "path": f"m/44'/501'/{index}'/0'", "address": solana_address(node)}
    if wallet == "Backpack":
        return
    btc84 = Bip84.FromSeed(seed, Bip84Coins.BITCOIN).Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT)
    btc86 = Bip86.FromSeed(seed, Bip86Coins.BITCOIN).Purpose().Coin().Account(0).Change(Bip44Changes.CHAIN_EXT) if wallet == "Phantom" else None
    for index in range(count):
        yield {"wallet": wallet, "network": "bitcoin", "path_group": "native_segwit", "index": index, "path": f"m/84'/0'/0'/0/{index}", "address": btc84.AddressIndex(index).PublicKey().ToAddress()}
        if wallet == "Phantom":
            yield {"wallet": wallet, "network": "bitcoin", "path_group": "taproot", "index": index, "path": f"m/86'/0'/0'/0/{index}", "address": btc86.AddressIndex(index).PublicKey().ToAddress()}


def imported_metamask_address(key):
    if not isinstance(key, str):
        raise ValueError("unknown imported MetaMask key type")
    raw = bytes.fromhex(key.removeprefix("0x"))
    if len(raw) != 32:
        raise ValueError("invalid imported MetaMask key length")
    private = Secp256k1PrivateKey.FromBytes(raw)
    return EthAddrEncoder.EncodeKey(private.PublicKey().RawUncompressed().ToBytes())
