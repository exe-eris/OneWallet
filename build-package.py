#!/usr/bin/env python3
"""Build the button-installable Ubuntu companion without private user files."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "scanner-src"
FILES = ("wallet_gui.py", "scan_all_wallets.py", "holder_access.py", "premium_access.py", "uninstall_onewallet.py", "export_browser_wallets.py", "export_phantom.py",
         "chrome_wallet_adapters.py", "derive_addresses.py", "scan_balances.py", "scan_tokens.py",
         "capital_prices.py", "mirror_public_cache.py", "check_runtime.py", "dpal_decrypt.js",
         "run_wallet_scanner.sh", "install_wallet_scanner.sh",
         "wallet-scanner.svg", "wallet-check-on.svg", "wallet-check-off.svg")


def write(path, value, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value)
    path.chmod(mode)


def main(arch):
    output = HERE / f"OneWalletDesktopPKTechnicalDebtPayment-{arch}.deb"
    with tempfile.TemporaryDirectory(prefix="onewallet-package-") as directory:
        root = Path(directory)
        scanner = root / "opt/onewallet/scanner"
        scanner.mkdir(parents=True)
        for name in FILES:
            shutil.copy2(SOURCE / name, scanner / name)
        subprocess.run(["go", "build", "-trimpath", "-buildvcs=false", "-o", str(scanner / "vault-reader"), "inspect.go"], cwd=SOURCE, check=True,
                       env={**os.environ, "GOOS": "linux", "GOARCH": arch, "CGO_ENABLED": "0"},
                       stdout=subprocess.DEVNULL)
        for name in ("py_vendor",):
            shutil.copytree(SOURCE / name, scanner / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        bridge = root / "opt/onewallet/bridge"
        bridge.mkdir(parents=True)
        for name in ("native_host.py", "native_host_launcher.sh", "price-ids.json"):
            shutil.copy2(HERE / name, bridge / name)
        (bridge / "native_host_launcher.sh").chmod(0o755)
        write(root / "usr/bin/onewallet-scanner", (HERE / "onewallet-scanner").read_text(), 0o755)
        manifest = {"name": "com.onewallet.scanner", "description": "OneWallet desktop scanner bridge",
                    "path": "/opt/onewallet/bridge/native_host_launcher.sh", "type": "stdio",
                    "allowed_origins": ["chrome-extension://gohjpngealcfmkaniiaelpcgcfklgmda/", "chrome-extension://ijngolbhiomkjooadmpmlnfcihcljgng/"]}
        manifest_text = json.dumps(manifest, separators=(",", ":")) + "\n"
        for base in ("etc/opt/chrome", "etc/chromium", "etc/brave"):
            write(root / base / "native-messaging-hosts/com.onewallet.scanner.json", manifest_text)
        write(root / "usr/share/applications/onewallet-scanner.desktop", """[Desktop Entry]
Type=Application
Name=OneWallet Scanner
Comment=Scan local browser wallets and view saved balances
Exec=/usr/bin/onewallet-scanner %u
Icon=onewallet-scanner
Terminal=false
Categories=Utility;Security;
MimeType=x-scheme-handler/onewallet;
StartupNotify=true
StartupWMClass=onewallet-scanner
""")
        icon_dir = root / "usr/share/icons/hicolor/scalable/apps"
        icon_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SOURCE / "wallet-scanner.svg", icon_dir / "onewallet-scanner.svg")
        write(root / "DEBIAN/control", """Package: onewallet-desktop
Version: 0.1.1
Section: utils
Priority: optional
Architecture: {arch}
Maintainer: OneWallet
Depends: python3, python3-venv, python3-pip, zenity, gnupg, nodejs, xdg-utils, desktop-file-utils
Description: Desktop scanner and native bridge for OneWallet
 Scans local wallet profiles with user permission and shares public balance results with the OneWallet browser extension.
""".format(arch=arch))
        postinst = """#!/usr/bin/env python3
import json, os, pathlib, pwd, subprocess
manifest=json.loads(pathlib.Path('/etc/opt/chrome/native-messaging-hosts/com.onewallet.scanner.json').read_text())
subprocess.run(['update-desktop-database','/usr/share/applications'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
for user in pwd.getpwall():
    if user.pw_uid < 1000 or not user.pw_dir.startswith('/home/'):
        continue
    home=pathlib.Path(user.pw_dir)
    if not home.is_dir():
        continue
    paths=[home/'.config/google-chrome/NativeMessagingHosts',home/'.config/BraveSoftware/Brave-Browser/NativeMessagingHosts',home/'.config/chromium/NativeMessagingHosts']
    for snap in ('brave','chromium'):
        common=home/'snap'/snap
        if common.is_dir():
            browser=common/'current/.config/BraveSoftware/Brave-Browser' if snap=='brave' else common/'common/chromium'
            paths.append(browser/'NativeMessagingHosts')
    for folder in paths:
        folder.mkdir(parents=True,exist_ok=True)
        path=folder/'com.onewallet.scanner.json'
        path.write_text(json.dumps(manifest)+'\\n')
        os.chown(folder,user.pw_uid,user.pw_gid)
        os.chown(path,user.pw_uid,user.pw_gid)
        path.chmod(0o600)
    for snap in ('brave','chromium'):
        common=home/'snap'/snap/'common'
        if common.is_dir():
            shared=common/'OneWallet'
            shared.mkdir(exist_ok=True)
            os.chown(shared,user.pw_uid,user.pw_gid)
            shared.chmod(0o700)
            bridge=shared/'bridge'
            bridge.mkdir(exist_ok=True)
            os.chown(bridge,user.pw_uid,user.pw_gid)
            for name in ('native_host.py','native_host_launcher.sh','price-ids.json'):
                item=bridge/name
                item.write_bytes((pathlib.Path('/opt/onewallet/bridge')/name).read_bytes())
                os.chown(item,user.pw_uid,user.pw_gid)
                item.chmod(0o755 if name.endswith('.sh') else 0o644)
            folder=paths[-1] if snap=='chromium' else home/'snap/brave/current/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts'
            host=dict(manifest)
            host['path']=str(bridge/'native_host_launcher.sh')
            path=folder/'com.onewallet.scanner.json'
            path.write_text(json.dumps(host)+'\\n')
            os.chown(path,user.pw_uid,user.pw_gid)
            path.chmod(0o600)
            for name in ('results.json','prices.json','sources.json'):
                source=home/'.local/state/wallet-scanner'/name
                if source.is_file():
                    target=shared/name
                    target.write_bytes(source.read_bytes())
                    os.chown(target,user.pw_uid,user.pw_gid)
                    target.chmod(0o600)
    shortcut=home/'Desktop/onewallet-scanner.desktop'
    if shortcut.parent.is_dir():
        shortcut.write_bytes(pathlib.Path('/usr/share/applications/onewallet-scanner.desktop').read_bytes())
        os.chown(shortcut,user.pw_uid,user.pw_gid)
        shortcut.chmod(0o755)
        subprocess.run(['runuser','-u',user.pw_name,'--','gio','set',str(shortcut),'metadata::trusted','true'],env={**os.environ,'HOME':str(home)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    bus=pathlib.Path('/run/user')/str(user.pw_uid)/'bus'
    if bus.exists():
        env={**os.environ,'HOME':str(home),'DBUS_SESSION_BUS_ADDRESS':'unix:path='+str(bus),'XDG_RUNTIME_DIR':str(bus.parent)}
        cmd=['runuser','-u',user.pw_name,'--','gsettings']
        current=subprocess.run(cmd+['get','org.gnome.shell','favorite-apps'],env=env,capture_output=True,text=True)
        if current.returncode==0:
            import ast
            try: favorites=ast.literal_eval(current.stdout)
            except (ValueError,SyntaxError): favorites=[]
            if 'onewallet-scanner.desktop' not in favorites:
                if 'wallet-scanner.desktop' in favorites:
                    favorites[favorites.index('wallet-scanner.desktop')]='onewallet-scanner.desktop'
                else: favorites.append('onewallet-scanner.desktop')
                subprocess.run(cmd+['set','org.gnome.shell','favorite-apps',str(favorites)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    subprocess.run(['runuser','-u',user.pw_name,'--','xdg-mime','default','onewallet-scanner.desktop','x-scheme-handler/onewallet'],env={**os.environ,'HOME':str(home)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
"""
        write(root / "DEBIAN/postinst", postinst, 0o755)
        executable = {"postinst", "onewallet-scanner", "native_host_launcher.sh", "run_wallet_scanner.sh", "install_wallet_scanner.sh", "vault-reader"}
        for path in root.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
            elif path.is_file():
                path.chmod(0o755 if path.name in executable else 0o644)
        subprocess.run(["dpkg-deb", "--build", "--root-owner-group", str(root), str(output)], check=True)
    print(output)


if __name__ == "__main__":
    for architecture in ("amd64", "arm64"):
        main(architecture)
