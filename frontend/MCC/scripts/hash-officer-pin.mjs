import { randomBytes, scryptSync } from 'node:crypto';
import { createInterface } from 'node:readline/promises';

const username = process.argv[2];
if (!username) {
  console.error('Usage: node scripts/hash-officer-pin.mjs <username>');
  process.exit(1);
}

const prompt = createInterface({ input: process.stdin, output: process.stderr });
const pin = (await prompt.question(`PIN or password for ${username}: `)).trim();
prompt.close();
if (pin.length < 8) {
  console.error('Use at least 8 characters.');
  process.exit(1);
}

const salt = randomBytes(16);
console.log(JSON.stringify({ [username]: `${salt.toString('hex')}:${scryptSync(pin, salt, 32).toString('hex')}` }));
