#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if ! git diff --cached --quiet; then
    printf 'Already staged changes found. Publish stopped.\n' >&2
    exit 1
fi

git fetch -q origin main
if ! git merge-base --is-ancestor origin/main HEAD; then
    printf 'GitHub changed since this clone was made. Publish stopped.\n' >&2
    exit 1
fi

python3 - <<'PY'
import pathlib
import re
import subprocess

build = pathlib.Path('build-package.py')
text = build.read_text()
match = re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"$', text, re.M)
if not match:
    raise SystemExit('Could not read package version')
version = tuple(map(int, match.groups()))
old_build = subprocess.check_output(['git', 'show', 'origin/main:build-package.py'], text=True)
old_match = re.search(r'^VERSION = "(\d+)\.(\d+)\.(\d+)"$', old_build, re.M)
if not old_match:
    raise SystemExit('Could not read published package version')
published = tuple(map(int, old_match.groups()))
if version <= published:
    version = (published[0], published[1], published[2] + 1)
new = '.'.join(map(str, version))
build.write_text(re.sub(r'^VERSION = "[^"]+"$', f'VERSION = "{new}"', text, count=1, flags=re.M))
readme = pathlib.Path('README.md')
content = readme.read_text()
content, install_count = re.subn(r'CurrentOneWalletDesktopPKTechnicalDebtPayment-v\d+\.\d+\.\d+-\$\(dpkg --print-architecture\)\.deb" -o /tmp/onewallet-\d+\.\d+\.\d+\.deb && sudo apt install -y /tmp/onewallet-\d+\.\d+\.\d+\.deb', f'CurrentOneWalletDesktopPKTechnicalDebtPayment-v{new}-$(dpkg --print-architecture).deb" -o /tmp/onewallet-{new}.deb && sudo apt install -y /tmp/onewallet-{new}.deb', content)
content, link_count = re.subn(r'\[Download OneWallet \d+\.\d+\.\d+ \(\.deb\)\]\(CurrentOneWalletDesktopPKTechnicalDebtPayment-v\d+\.\d+\.\d+-(amd64|arm64)\.deb\)', lambda m: f'[Download OneWallet {new} (.deb)](CurrentOneWalletDesktopPKTechnicalDebtPayment-v{new}-{m.group(1)}.deb)', content)
if install_count != 1 or link_count != 2:
    raise SystemExit('README install links did not match expected format')
readme.write_text(content)
print(f'Publishing version {new}')
PY

version=$(sed -n 's/^VERSION = "\([^"]*\)"$/\1/p' build-package.py)
./rebuild-installer.sh
git add -u -- scanner-src
git add -- README.md build-package.py onewallet-scanner rebuild-installer.sh publish-installer.sh "CurrentOneWalletDesktopPKTechnicalDebtPayment-v${version}-amd64.deb" "CurrentOneWalletDesktopPKTechnicalDebtPayment-v${version}-arm64.deb"
while IFS= read -r old_package; do
    case "$old_package" in
        "CurrentOneWalletDesktopPKTechnicalDebtPayment-v${version}-"*) ;;
        CurrentOneWalletDesktopPKTechnicalDebtPayment-v*.deb) git rm -q --cached -- "$old_package" ;;
    esac
done < <(git ls-files 'CurrentOneWalletDesktopPKTechnicalDebtPayment-v*.deb')
git diff --cached --check
git commit -m "Release OneWallet desktop ${version}"
git push origin HEAD:main
