const openButton = document.querySelector<HTMLButtonElement>('#importWallet')!;
const closeButton = document.querySelector<HTMLButtonElement>('#closeWalletImport')!;
const modal = document.querySelector<HTMLElement>('#walletImportModal')!;
const form = document.querySelector<HTMLFormElement>('#walletImportForm')!;
const keyInput = document.querySelector<HTMLInputElement>('#walletPrivateKey')!;
const passwordInput = document.querySelector<HTMLInputElement>('#walletPassword')!;
const confirmInput = document.querySelector<HTMLInputElement>('#walletPasswordConfirm')!;
const status = document.querySelector<HTMLElement>('#walletImportStatus')!;
const debug = (stage: string, detail?: Record<string, unknown>) => console.log('[OneWallet import DEBUG v3]', stage, detail ?? '');
debug('SCRIPT LOADED', { runtimeAvailable: !!chrome?.runtime?.id, page: 'dashboard' });
chrome.runtime.onMessage.addListener((message) => {
  if (message?.action === 'onewalletImportProgress') debug(message.stage, { at: message.at });
});
window.addEventListener('error', (event) => debug('PAGE ERROR', { type: event.error?.name ?? 'Error', message: event.message }));
window.addEventListener('unhandledrejection', (event) => debug('UNHANDLED REJECTION', { type: event.reason?.name ?? typeof event.reason }));
setInterval(() => { if (!modal.hidden) debug('MODAL HEARTBEAT', { status: status.textContent, time: new Date().toLocaleTimeString() }); }, 3000);

function closeModal() {
  modal.hidden = true;
  form.reset();
  status.textContent = '';
  openButton.focus();
}

openButton.addEventListener('click', async () => {
  debug('modal opened; requesting wallet status');
  modal.hidden = false;
  keyInput.focus();
  try {
    const result = await chrome.runtime.sendMessage({ action: 'solanaWalletStatus' });
    debug('wallet status response', { ok: result?.ok, hasAccount: !!result?.address, error: result?.error });
    if (result?.address) status.textContent = 'This Chrome profile already has an imported Solana account.';
  } catch {
    debug('wallet status request failed');
    status.textContent = 'Wallet storage is unavailable.';
  }
});
closeButton.addEventListener('click', closeModal);
modal.addEventListener('click', (event) => { if (event.target === modal) closeModal(); });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !modal.hidden) closeModal(); });

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  debug('form submitted', { keyPresent: !!keyInput.value, passwordPresent: !!passwordInput.value, passwordsMatch: passwordInput.value === confirmInput.value });
  if (passwordInput.value !== confirmInput.value) {
    status.textContent = 'Passwords do not match.';
    return;
  }
  status.textContent = 'Importing account…';
  debug('sending import request to background');
  const started = performance.now();
  const waiting = setInterval(() => debug('still waiting for background response', { elapsedSeconds: Math.round((performance.now() - started) / 1000) }), 5000);
  try {
    const result = await chrome.runtime.sendMessage({
      action: 'importSolanaPrivateKey', privateKey: keyInput.value, password: passwordInput.value,
    });
    debug('background response received', { elapsedMs: Math.round(performance.now() - started), ok: result?.ok, error: result?.error });
    if (!result?.ok) throw new Error(result?.error || 'Import failed.');
    form.reset();
    status.textContent = 'Solana account imported and encrypted in this Chrome profile.';
    void (globalThis as typeof globalThis & { onewalletShowImportedWallet?: () => Promise<void> }).onewalletShowImportedWallet?.();
    void (globalThis as typeof globalThis & { onewalletRefreshImportedBalance?: () => Promise<void> }).onewalletRefreshImportedBalance?.();
  } catch (error) {
    debug('import failed', { elapsedMs: Math.round(performance.now() - started), errorType: error instanceof Error ? error.name : typeof error });
    keyInput.value = '';
    passwordInput.value = '';
    confirmInput.value = '';
    status.textContent = error instanceof Error ? error.message : 'Import failed.';
  } finally {
    clearInterval(waiting);
  }
});
