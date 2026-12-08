# OneWallet

## OneWallet to rule them all.

![Browsers, profiles, wallets and chains become one balance view](media/00-problem.svg)

**Too many wallets to check by hand?** OneWallet finds balances across supported browser profiles and wallet extensions. See where your money is, including tiny amounts you forgot.

![OneWallet overview with sample balances](media/01-overview.png)

| Find the money | Keep the dust |
| --- | --- |
| ![Capital view shows balances above one cent](media/02-capital.png) | ![All balances view includes small balances](media/03-all-balances.png) |

**Browser → profile → wallet → address.** Copy the address when you find it. Balance and price results stay saved for seven days.

## Install on Ubuntu

![Setup screen](media/04-setup.png)

1. Download [the browser extension ZIP](OneWallet-extension.zip). Extract it, open your browser’s Extensions page, turn on **Developer mode**, and choose **Load unpacked**. Pick the extracted folder.
2. In OneWallet, press **Download desktop app**, then **Open Ubuntu installer**. Approve Ubuntu’s install prompt.
3. Press **Connect now**.

![Desktop installer prompt](media/05-install.png)

| Desktop app, Intel/AMD | Desktop app, ARM |
| --- | --- |
| [Download .deb](OneWallet-desktop-amd64.deb) | [Download .deb](OneWallet-desktop-arm64.deb) |

![OneWallet popup](media/06-popup.png)

The desktop app scans locally. The browser extension displays saved **public** addresses and balances. Passwords, recovery phrases, and private keys are not sent to the extension. Screenshots show sample balances and addresses.

Source for the Ubuntu package: [build-package.py](build-package.py).
