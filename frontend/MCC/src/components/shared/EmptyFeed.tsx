'use client';

import React from 'react';
import { noDataLabel, unavailableLabel } from '@/lib/displayValue';
import { useDashboardStore, type FeedSource } from '@/stores/dashboardStore';

/** Says why a panel is empty: the source could not be read, or it returned nothing. */
export const EmptyFeed: React.FC<{ source: FeedSource }> = ({ source }) => {
  const { language } = useDashboardStore();

  return (
    <p role="status" className="p-6 text-center text-xs font-medium text-slate-500">
      {source === 'unavailable' ? unavailableLabel(language) : noDataLabel(language)}
    </p>
  );
};
