import React from 'react';
import type { Language } from '@/types/dashboard';

interface SourceNoteProps {
  source: string;
  url?: string;
  period?: string;
  collected: string;
  language: Language;
}

/** Where a published figure comes from and how old it is. */
export const SourceNote: React.FC<SourceNoteProps> = ({ source, url, period, collected, language }) => (
  <p className="text-[11px] text-slate-600">
    {language === 'mr' ? 'स्रोत' : 'Source'}:{' '}
    {url ? <a href={url} target="_blank" rel="noopener noreferrer" className="font-medium text-gov-blue underline">{source}</a> : source}
    {period && ` · ${period}`} · {language === 'mr' ? 'संकलन' : 'collected'} {new Date(collected).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata' })}
  </p>
);
