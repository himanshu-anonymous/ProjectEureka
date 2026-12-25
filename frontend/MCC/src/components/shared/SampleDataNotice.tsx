'use client';

import React from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';

/** Heads a screen whose content is not connected to a live source. */
export const SampleDataNotice: React.FC<{ className?: string }> = ({ className = '' }) => {
  const { language } = useDashboardStore();

  return (
    <div
      role="note"
      className={`flex flex-wrap items-center gap-2 px-3 py-2 rounded-lg border border-amber-300 bg-amber-50 text-xs text-amber-950 ${className}`}
    >
      <SampleDataBadge size="sm" />
      <span>
        {language === 'mr'
          ? 'या पानावरील माहिती व आकडे नमुना आहेत. हे पान अद्याप थेट स्रोताशी जोडलेले नाही. अधिकृत कामासाठी वापरू नका.'
          : 'The content and figures on this page are samples. The page is not connected to a live source yet. Do not use it for official work.'}
      </span>
    </div>
  );
};
