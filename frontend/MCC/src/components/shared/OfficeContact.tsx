'use client';

import React from 'react';
import { SourceNote } from '@/components/shared/SourceNote';
import { usePublicRecords } from '@/hooks/usePublicRecords';
import { districtOffice } from '@/lib/publicRecords';
import { useDashboardStore } from '@/stores/dashboardStore';

/** Published phone and email of a district information office. */
export const OfficeContact: React.FC<{ district?: string }> = ({ district }) => {
  const { language } = useDashboardStore();
  const { records, status } = usePublicRecords();
  const office = districtOffice(records?.offices.rows ?? [], district);
  const missing = status === 'ready' ? (language === 'mr' ? 'प्रकाशित नाही' : 'Not published') : status === 'unavailable' ? (language === 'mr' ? 'उपलब्ध नाही' : 'Unavailable') : '…';
  return (
    <div className="space-y-1 text-[11px] text-slate-700">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-slate-600">{language === 'mr' ? 'कार्यालय फोन' : 'Office phone'}</span>
        <span className="font-mono font-bold text-slate-900">{office?.phone ?? missing}</span>
      </div>
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-slate-600">{language === 'mr' ? 'कार्यालय ईमेल' : 'Office email'}</span>
        {office?.email ? (
          <a href={`mailto:${office.email}`} className="min-w-0 break-all text-right font-mono font-bold text-gov-blue hover:underline">{office.email}</a>
        ) : (
          <span className="font-mono text-slate-900">{missing}</span>
        )}
      </div>
      {office && records && <SourceNote source={records.offices.source} url={records.offices.source_url} collected={records.offices.collected} language={language} />}
    </div>
  );
};
