'use client';

import React, { useState } from 'react';
import { SourceNote } from '@/components/shared/SourceNote';
import { usePublicRecords } from '@/hooks/usePublicRecords';
import { codeOfDistrict } from '@/lib/publicRecords';
import { useDashboardStore } from '@/stores/dashboardStore';

const TEXT = {
  en: {
    title: 'Official hoarding list: Mira Bhayandar, Thane', entries: 'entries', search: 'Search a place', none: 'No entry matches this search.',
    other: 'No official list is held for this district yet.', unavailable: 'The official list is unavailable.', loading: 'Loading…',
    place: 'Place', size: 'Size (ft)', land: 'Land', municipal: 'Municipal', private: 'Private', note: 'The list gives no map positions or photos.',
  },
  mr: {
    title: 'अधिकृत होर्डिंग यादी: मिरा भाईंदर, ठाणे', entries: 'नोंदी', search: 'ठिकाण शोधा', none: 'या शोधाशी जुळणारी नोंद नाही.',
    other: 'या जिल्ह्याची अधिकृत यादी अद्याप उपलब्ध नाही.', unavailable: 'अधिकृत यादी उपलब्ध नाही.', loading: 'लोड होत आहे…',
    place: 'ठिकाण', size: 'आकार (फूट)', land: 'जागा', municipal: 'महापालिका', private: 'खाजगी', note: 'यादीत नकाशावरील स्थान किंवा छायाचित्रे नाहीत.',
  },
};

/** Hoardings from a municipal list, as published. */
export const OfficialHoardings: React.FC<{ district: string }> = ({ district }) => {
  const language = useDashboardStore((store) => store.language);
  const text = language === 'mr' ? TEXT.mr : TEXT.en;
  const { records, status } = usePublicRecords();
  const [search, setSearch] = useState('');

  const code = codeOfDistrict(district);
  const all = (records?.hoardings.rows ?? []).filter((row) => !code || row.district_code === code);
  const rows = all.filter((row) => row.place.includes(search.trim()));
  const message = !records ? (status === 'unavailable' ? text.unavailable : text.loading) : !all.length ? text.other : !rows.length ? text.none : '';
  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm" aria-label={text.title}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-sm font-bold text-slate-900">
          {text.title} {all.length > 0 && <span className="font-medium text-slate-600">({rows.length} {text.entries})</span>}
        </h4>
        {all.length > 0 && (
          <input aria-label={text.search} placeholder={text.search} value={search} onChange={(event) => setSearch(event.target.value)} className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-800" />
        )}
      </div>
      {message ? (
        <p className="text-xs text-slate-600">{message}</p>
      ) : (
        <div className="max-h-80 overflow-auto rounded-lg border border-slate-200">
          <table className="w-full text-left text-xs">
            <thead className="sticky top-0 bg-slate-100 text-slate-700">
              <tr>{[text.place, text.size, text.land].map((label) => <th key={label} scope="col" className="px-3 py-2 font-semibold">{label}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100 text-slate-800">
              {rows.map((row, index) => (
                <tr key={`${index}-${row.place}`}>
                  <td className="px-3 py-2">{row.place}</td>
                  <td className="whitespace-nowrap px-3 py-2 font-mono">{row.size_ft}</td>
                  <td className="whitespace-nowrap px-3 py-2">{text[row.land]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {records && all.length > 0 && (
        <>
          <SourceNote source={records.hoardings.source} url={records.hoardings.source_urls[0]} period={records.hoardings.period} collected={records.hoardings.collected} language={language} />
          <p className="text-[11px] text-slate-600">{text.note}</p>
        </>
      )}
    </section>
  );
};
