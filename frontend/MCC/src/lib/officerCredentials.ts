import { scryptSync, timingSafeEqual } from 'node:crypto';

export type PinCheck = 'valid' | 'invalid' | 'unconfigured';

const DEVELOPMENT_PIN = 'dev-only-pin';
const MAX_FAILURES = 5;
const FAILURE_WINDOW_MS = 15 * 60 * 1000;
const MAX_TRACKED = 10_000;

const failures = new Map<string, { count: number; since: number }>();

/** True when this key has used up its wrong attempts. Held in memory, so a restart clears it. */
export function isLockedOut(key: string, now = Date.now()): boolean {
  const entry = failures.get(key);
  if (entry && now - entry.since > FAILURE_WINDOW_MS) failures.delete(key);
  return (failures.get(key)?.count ?? 0) >= MAX_FAILURES;
}

export function recordFailure(key: string, now = Date.now()): void {
  if (failures.size >= MAX_TRACKED) failures.delete(failures.keys().next().value as string);
  const entry = failures.get(key);
  failures.set(key, { count: (entry?.count ?? 0) + 1, since: entry?.since ?? now });
}

export function clearFailures(key: string): void {
  failures.delete(key);
}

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
  if (!salt || !hash) {
    // Same work as a real check, so response time does not reveal which officer IDs exist.
    scryptSync(pin, 'no such officer', 32);
    return 'invalid';
  }

  const expected = Buffer.from(hash, 'hex');
  const actual = scryptSync(pin, Buffer.from(salt, 'hex'), 32);
  return expected.length === actual.length && timingSafeEqual(actual, expected) ? 'valid' : 'invalid';
}
