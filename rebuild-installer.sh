#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

version=$(sed -n 's/^VERSION = "\([^"]*\)"$/\1/p' build-package.py)
if [[ -z "$version" ]]; then
    printf 'Could not read package version.\n' >&2
    exit 1
fi

python3 build-package.py >/dev/null
for arch in amd64 arm64; do
    source_package="OneWalletDesktopPKTechnicalDebtPayment-v${version}-${arch}.deb"
    current_package="CurrentOneWalletDesktopPKTechnicalDebtPayment-v${version}-${arch}.deb"
    cp -- "$source_package" "$current_package"
    printf 'Built %s\n' "$current_package"
done
