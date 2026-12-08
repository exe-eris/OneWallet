// Run the installed DPal CryptoJS library inside an isolated VM context.
const fs = require('fs');
const vm = require('vm');
const request = JSON.parse(fs.readFileSync(0, 'utf8'));
const sandbox = {window: {}, self: {}};
vm.runInNewContext(fs.readFileSync(request.library, 'utf8'), sandbox, {timeout: 2000});
const crypto = sandbox.window.cryptoJs;
const salt = crypto.enc.Hex.parse(request.vault.salt);
const iv = crypto.enc.Hex.parse(request.vault.iv);
const key = crypto.PBKDF2(request.password, salt, {keySize: 16, iterations: 10000});
const plaintext = crypto.AES.decrypt(request.vault.data, key, {iv}).toString(crypto.enc.Utf8);
if (!plaintext) process.exit(2);
process.stdout.write(plaintext);
