import { encrypt, decrypt } from './zerion/crypto/aes';
import { fromSecretKeyToEd25519 } from './zerion/solana/keypairs';
import { isSolanaPrivateKey, maybeNormalizeSolanaPrivateKey } from './zerion/solana/shared';
import { PublicKey } from '@solana/web3.js';

const STORAGE_KEY = 'onewallet.solana.wallet.v1';
const BALANCE_CACHE_KEY = 'onewallet.solana.importedBalances.v1';
const SOLANA_RPC = 'https://solana-rpc.publicnode.com';
const ONE_WALLET_MINT = 'AZNqExbfcX62v3Hf5XBJiMKSyVPoyZdiFF4ceKaXpump';
const TOKEN_PROGRAMS = ['TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA', 'TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'];
const ASSOCIATED_TOKEN_PROGRAM = new PublicKey('ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL');
const ONE_WALLET_USD_PRICE = 0.00000862;
const ONE_WALLET_PRICE_ID = `solana:${ONE_WALLET_MINT}`;
type StoredWallet = { version: 1; address: string; encrypted: string };
const debug = (stage: string, detail?: Record<string, unknown>) => console.info('[OneWallet import background]', stage, detail ?? '');
const progress = (stage: string) => {
  debug(stage);
  chrome.runtime.sendMessage({ action: 'onewalletImportProgress', stage, at: Date.now() }).catch(() => {});
};
debug('service worker loaded');
chrome.action.onClicked.addListener(() => {
  chrome.tabs.create({ url: chrome.runtime.getURL('dashboard.html') });
});

async function storedWallet(): Promise<StoredWallet | null> {
  debug('reading wallet storage');
  const data = await chrome.storage.local.get(STORAGE_KEY);
  const wallet = data[STORAGE_KEY];
  debug('wallet storage read complete', { recordPresent: !!wallet, versionValid: wallet?.version === 1 });
  return wallet?.version === 1 && typeof wallet.address === 'string' && typeof wallet.encrypted === 'string'
    ? wallet as StoredWallet
    : null;
}

async function importPrivateKey(input: unknown, password: unknown) {
  progress('BACKGROUND: import started');
  debug('input types', { inputIsString: typeof input === 'string', passwordIsString: typeof password === 'string' });
  if (typeof input !== 'string' || typeof password !== 'string' || password.length < 12) {
    throw new Error('Enter a private key and a password of at least 12 characters.');
  }
  if (await storedWallet()) {
    throw new Error('This Chrome profile already has an imported account.');
  }
  progress('BACKGROUND: no existing wallet; normalizing key');
  const privateKey = maybeNormalizeSolanaPrivateKey(input.trim());
  progress('BACKGROUND: key normalized; validating format');
  if (!isSolanaPrivateKey(privateKey)) {
    throw new Error('Enter a 64-byte Solana private key in base58 or JSON array form.');
  }
  let address: string;
  try {
    progress('BACKGROUND: deriving Solana public key');
    address = fromSecretKeyToEd25519(privateKey).publicKey.toBase58();
  } catch {
    throw new Error('That Solana private key is invalid.');
  }
  progress('BACKGROUND: public key derived; starting encryption');
  const encrypted = await encrypt(password, { privateKey, address });
  progress('BACKGROUND: encryption complete; writing wallet storage');
  await chrome.storage.local.set({ [STORAGE_KEY]: { version: 1, address, encrypted } });
  progress('BACKGROUND: wallet storage write complete');
  return { address };
}

async function unlockWallet(password: unknown) {
  if (typeof password !== 'string') throw new Error('Enter your OneWallet password.');
  const wallet = await storedWallet();
  if (!wallet) throw new Error('Import a Solana account first.');
  try {
    const unlocked = await decrypt<{ privateKey: string; address: string }>(password, wallet.encrypted);
    const address = fromSecretKeyToEd25519(unlocked.privateKey).publicKey.toBase58();
    if (address !== wallet.address || unlocked.address !== address) throw new Error('Wallet mismatch');
    return { address };
  } catch {
    throw new Error('Incorrect password or damaged wallet record.');
  }
}

async function rpc(method: string, params: unknown[]) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(SOLANA_RPC, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }), signal: controller.signal });
    if (!response.ok) throw new Error(`Solana RPC returned HTTP ${response.status}.`);
    const body = await response.json();
    if (body.error) throw new Error(`Solana RPC error ${body.error.code}.`);
    return body.result;
  } finally { clearTimeout(timeout); }
}

async function oneWalletTokenBalance(address: string) {
  const owner = new PublicKey(address);
  const mint = new PublicKey(ONE_WALLET_MINT);
  const tokenAccounts = TOKEN_PROGRAMS.map((program) => PublicKey.findProgramAddressSync(
    [owner.toBuffer(), new PublicKey(program).toBuffer(), mint.toBuffer()], ASSOCIATED_TOKEN_PROGRAM,
  )[0].toBase58());
  const tokens = await rpc('getMultipleAccounts', [tokenAccounts, { encoding: 'jsonParsed', commitment: 'confirmed' }]);
  if (!Array.isArray(tokens?.value) || tokens.value.length !== tokenAccounts.length) throw new Error('Invalid token account response.');
  let rawAmount = 0n;
  let decimals: number | null = null;
  for (const account of tokens.value) {
    const info = account?.data?.parsed?.info;
    if (!info || info.mint !== ONE_WALLET_MINT || info.owner !== address) continue;
    const accountDecimals = info.tokenAmount?.decimals;
    const amount = info.tokenAmount?.amount;
    if (!Number.isInteger(accountDecimals) || accountDecimals < 0 || accountDecimals > 18 || !/^\d+$/.test(amount)) throw new Error('Invalid OneWallet token amount.');
    if (decimals !== null && decimals !== accountDecimals) throw new Error('Inconsistent OneWallet token decimals.');
    decimals = accountDecimals;
    rawAmount += BigInt(amount);
  }
  return {
    amount: decimals === null ? 0 : Number(rawAmount) / 10 ** decimals,
    eligible: decimals !== null && rawAmount * 862n >= 5n * 100000000n * 10n ** BigInt(decimals),
  };
}

async function scannerAccess() {
  const wallet = await storedWallet();
  if (!wallet) return { eligible: false, reason: 'Import a Solana wallet first.' };
  const token = await oneWalletTokenBalance(wallet.address);
  return { eligible: token.eligible };
}

async function importedBalances() {
  const wallet = await storedWallet();
  if (!wallet) return { balances: [], prices: {} };
  progress('BACKGROUND: checking imported SOL balance');
  const sol = await rpc('getBalance', [wallet.address, { commitment: 'confirmed' }]);
  progress('BACKGROUND: checking imported OneWallet token balance');
  const token = await oneWalletTokenBalance(wallet.address);
  const tokenAmount = token.amount;
  if (!Number.isSafeInteger(sol?.value) || sol.value < 0 || !Number.isFinite(tokenAmount) || tokenAmount < 0) throw new Error('Invalid Solana balance response.');
  const balances = [
    ...(sol.value > 0 ? [['Solana', 'SOL', String(sol.value / 1e9), wallet.address]] : []),
    ...(tokenAmount > 0 ? [['Solana', 'ONEWALLET', String(tokenAmount), wallet.address]] : []),
  ];
  progress('BACKGROUND: checking imported asset prices');
  let prices: Record<string, { price: number }> = { [ONE_WALLET_PRICE_ID]: { price: ONE_WALLET_USD_PRICE } };
  const priceController = new AbortController();
  const priceTimeout = setTimeout(() => priceController.abort(), 10000);
  try {
    const response = await fetch('https://coins.llama.fi/prices/current/coingecko:solana', { signal: priceController.signal });
    if (response.ok) prices = { ...((await response.json()).coins ?? {}), [ONE_WALLET_PRICE_ID]: { price: ONE_WALLET_USD_PRICE } };
  } catch { debug('imported asset prices unavailable'); }
  finally { clearTimeout(priceTimeout); }
  const result = { address: wallet.address, balances, prices, eligible: token.eligible, checkedAt: Date.now() / 1000 };
  await chrome.storage.local.set({ [BALANCE_CACHE_KEY]: result });
  progress('BACKGROUND: imported balances cached and ready');
  return result;
}

async function cachedImportedBalances() {
  const wallet = await storedWallet();
  if (!wallet) return { balances: [], prices: {} };
  const data = await chrome.storage.local.get(BALANCE_CACHE_KEY);
  const cache = data[BALANCE_CACHE_KEY];
  return cache?.address === wallet.address && Array.isArray(cache.balances)
    ? { ...cache, prices: { ...cache.prices, [ONE_WALLET_PRICE_ID]: { price: ONE_WALLET_USD_PRICE } } }
    : { address: wallet.address, balances: [], prices: {} };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  debug('message received', { action: message?.action, senderIsOwnExtension: sender.id === chrome.runtime.id, senderIsDashboard: sender.url === chrome.runtime.getURL('dashboard.html') });
  if (sender.id !== chrome.runtime.id || sender.url !== chrome.runtime.getURL('dashboard.html')) {
    debug('message rejected: sender mismatch');
    return;
  }
  const task = message?.action === 'importSolanaPrivateKey'
    ? importPrivateKey(message.privateKey, message.password)
    : message?.action === 'unlockSolanaWallet'
      ? unlockWallet(message.password)
      : message?.action === 'getImportedBalances'
        ? importedBalances()
        : message?.action === 'checkScannerAccess'
          ? scannerAccess()
        : message?.action === 'getCachedImportedBalances'
          ? cachedImportedBalances()
        : message?.action === 'solanaWalletStatus'
        ? storedWallet().then((wallet) => ({ address: wallet?.address ?? null }))
        : null;
  if (!task) { debug('message ignored: unknown action'); return; }
  debug('message accepted; awaiting action', { action: message.action });
  task.then((result) => { debug('action complete; sending response', { action: message.action }); sendResponse({ ok: true, ...result }); })
    .catch((error) => { progress('BACKGROUND: action failed; sending response'); debug('action failed', { action: message.action, errorType: error?.name }); sendResponse({ ok: false, error: error.message }); });
  return true;
});
