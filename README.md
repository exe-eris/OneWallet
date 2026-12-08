# OneWallet

## OneWallet to rule them all.

![Many browsers and wallets become one balance list](media/00-problem.svg)

### Too many wallets to check by hand?

OneWallet finds your balances across all browsers, multiple profiles, and every wallet extension. You give it your password, or passwords, and it scans everything. When it finds a seed phrase it checks the first 100 addresses for that seed for balances, and automatically checks every private key. Instead of spending hours manually going through dust, find all your tokens in five minutes

![OneWallet overview with sample balances](media/01-overview.png)

| Worth more than 1¢ | Every balance found |
| --- | --- |
| ![Capital view shows balances above one cent](media/02-capital.png) | ![All balances view includes small balances](media/03-all-balances.png) |

See which **browser, profile, and wallet** holds each address. Copy any address with one click. OneWallet reuses recent scan results for seven days, so you can reopen it without scanning again.

## Install on Ubuntu

![Setup screen](media/04-setup.png)

1. Download [OneWallet for your browser](OneWallet-extension.zip) and extract the ZIP. In Chrome, Brave, or Chromium, open the Extensions page, turn on **Developer mode**, click **Load unpacked**, and select the extracted folder.
2. Click **Download desktop app** in OneWallet. Open the downloaded installer and approve Ubuntu’s prompt.
3. Return to OneWallet and click **Connect now**.

![Desktop installer prompt](media/05-install.png)

| Desktop app, Intel/AMD | Desktop app, ARM |
| --- | --- |
| [Download .deb](OneWallet-desktop-amd64.deb) | [Download .deb](OneWallet-desktop-arm64.deb) |

![OneWallet popup](media/06-popup.png)

The Ubuntu app scans your wallets. The browser extension shows the results. It never receives your passwords, seed phrases, or private keys. The screenshots above use made-up accounts and balances.

Want to inspect the installer? See [its build script](build-package.py) and [scanner source](scanner-src/).
