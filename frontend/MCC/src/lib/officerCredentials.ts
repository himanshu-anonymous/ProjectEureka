import { scryptSync, timingSafeEqual } from 'node:crypto';

export type PinCheck = 'valid' | 'invalid' | 'unconfigured';

const DEVELOPMENT_PIN = 'dev-only-pin';

/**
 * Checks an officer's PIN against MCC_OFFICER_PIN_HASHES, a JSON object of
 * username to "<salt hex>:<scrypt hash hex>". Create an entry with
 * `node scripts/hash-officer-pin.mjs <username>`.
 */
export function checkOfficerPin(username: string | undefined, pin: string): PinCheck {
  const configured = process.env.MCC_OFFICER_PIN_HASHES;
  if (!configured) {
    if (process.env.NODE_ENV === 'production') return 'unconfigured';
    return username && pin === DEVELOPMENT_PIN ? 'valid' : 'invalid';
  }

  const hashes: Record<string, string> = JSON.parse(configured);
  const entry = username && Object.hasOwn(hashes, username) ? hashes[username] : '';
  const [salt, hash] = entry.split(':');
  if (!salt || !hash) return 'invalid';

  const expected = Buffer.from(hash, 'hex');
  const actual = scryptSync(pin, Buffer.from(salt, 'hex'), 32);
  return expected.length === actual.length && timingSafeEqual(actual, expected) ? 'valid' : 'invalid';
}
