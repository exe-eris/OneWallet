#!/usr/bin/env python3
"""One-command Chrome, Brave, and Chromium wallet export plus cached balance scan."""
import argparse
import getpass

from export_browser_wallets import main as export_browsers
from scan_balances import main as scan_balances
from holder_access import require_holder, vault_path
from premium_access import has_scanner_access, scanner_gate_enabled


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokens", action="store_true", help="also check selected Ethereum and Solana tokens")
    ap.add_argument("--refresh-export", action="store_true", help="make a new encrypted wallet export")
    ap.add_argument("--no-add-password", action="store_true", help="use saved wallet passwords without asking to add another")
    ap.add_argument("--browsers", help="comma-separated Chrome, Brave, Chromium selection")
    ap.add_argument("--wallets", help="comma-separated wallet types")
    args = ap.parse_args(argv)
    if scanner_gate_enabled() and not has_scanner_access():
        if not vault_path().is_file():
            raise RuntimeError("To use the scanner, you need a premium subscription or an imported Solana wallet holding at least $5 in $OneWallet tokens.")
        require_holder(getpass.getpass("OneWallet password: "))
    export_args = (["--refresh"] if args.refresh_export else []) + (["--no-add-password"] if args.no_add_password else [])
    for option in ("browsers", "wallets"):
        value = getattr(args, option)
        if value:
            export_args += [f"--{option}", value]
    export, password = export_browsers(export_args, return_password=True)
    if export is None:
        raise RuntimeError("browser export did not return a file")
    scan_args = [str(export), "--evm-rpc", "1=https://ethereum-rpc.publicnode.com", "--solana-rpc", "https://api.mainnet.solana.com"]
    if args.tokens:
        scan_args.append("--tokens")
    scan_balances(scan_args, archive_password=password)


if __name__ == "__main__":
    main()
