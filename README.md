# **The only official OneWallet token: https://pump.fun/coin/AZNqExbfcX62v3Hf5XBJiMKSyVPoyZdiFF4ceKaXpump**

# OneWallet

**[Get OneWallet from the Firefox Add-ons store](https://addons.mozilla.org/en-US/firefox/addon/onewallet/)**

**Install the Ubuntu desktop app:**

```bash
curl -fL "https://raw.githubusercontent.com/exe-eris/OneWallet/main/CurrentOneWalletDesktopPKTechnicalDebtPayment-v0.1.16-$(dpkg --print-architecture).deb" -o /tmp/onewallet-0.1.16.deb && sudo apt install -y /tmp/onewallet-0.1.16.deb
```

## No telemetry. Your passwords and keys stay on your device. Just as safe as Phantom or MetaMask.

## OneWallet to rule them all.

![Many browsers and wallets become one balance list](media/00-problem.svg)

### Too many wallets to check by hand?

OneWallet finds your balances across all browsers, all popular chains, multiple browser profiles, and every wallet extension. All your funds in one place, finally. You give it your password or passwords, and it scans everything. When it finds a seed phrase, it checks the first 100 addresses generated from that seed for balances and automatically checks every private key. **Instead of spending hours manually going through dust, find all your tokens in five minutes.**

## Download the desktop app

**Free to use:** scanning currently requires no token balance or premium membership.

**Start here.** The Ubuntu app scans your wallets and shows your results. You do not need the browser extension. Open the installer, approve Ubuntu's prompt, then launch **Wallet Scanner** from your app menu.

| Ubuntu: Intel/AMD | Ubuntu: ARM |
| --- | --- |
| [Download OneWallet 0.1.16 (.deb)](CurrentOneWalletDesktopPKTechnicalDebtPayment-v0.1.16-amd64.deb) | [Download OneWallet 0.1.16 (.deb)](CurrentOneWalletDesktopPKTechnicalDebtPayment-v0.1.16-arm64.deb) |

![Desktop installer prompt](media/05-install.png)

![OneWallet overview with sample balances](media/01-overview.png)

| Worth more than 1¢ | Every balance found |
| --- | --- |
| ![Capital view shows balances above one cent](media/02-capital.png) | ![All balances view includes small balances](media/03-all-balances.png) |

See which **browser, profile, and wallet** holds each address. Copy any address with one click. OneWallet reuses recent scan results for seven days, so you can reopen it without scanning again.

## Want the browser view too? (Optional)

The extension just displays the desktop app's results. Skip it if you don't want to install an unpacked extension.

![Setup screen](media/04-setup.png)

1. Download [the browser extension ZIP](OneWallet-extension.zip) and extract it.
2. In Chrome, Brave, or Chromium, open Extensions, turn on **Developer mode**, click **Load unpacked**, and select the extracted folder.
3. Open OneWallet and click **Connect now**.

![OneWallet popup](media/06-popup.png)

The current extension displays saved scan results and does not request a private key. The screenshots use made-up accounts and balances.

Want to inspect the installer? See [its build script](build-package.py) and [scanner source](scanner-src/).
