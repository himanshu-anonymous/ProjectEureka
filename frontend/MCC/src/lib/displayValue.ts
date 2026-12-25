import type { Language } from '@/types/dashboard';

export const noDataLabel = (language: Language) => (language === 'mr' ? 'माहिती नाही' : 'No data');

export const unavailableLabel = (language: Language) =>
  language === 'mr' ? 'थेट माहिती सध्या उपलब्ध नाही' : 'Live data is unavailable right now';

export const notConnectedLabel = (language: Language) =>
  language === 'mr' ? 'अद्याप जोडलेले नाही' : 'Not connected yet';

/** Formats a figure, or says plainly that there is none. */
export function displayValue(value: number | null | undefined, language: Language, suffix = '') {
  return value === null || value === undefined ? noDataLabel(language) : `${value.toLocaleString('en-IN')}${suffix}`;
}
