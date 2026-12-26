'use client';

import React from 'react';
import { notConnectedLabel } from '@/lib/displayValue';
import { useDashboardStore } from '@/stores/dashboardStore';

/** A disabled control for an action that has no backend yet. */
export const NotConnectedButton: React.FC<{ className?: string; children?: React.ReactNode }> = ({
  className = '',
  children,
}) => {
  const { language } = useDashboardStore();

  return (
    <button type="button" disabled className={`${className} opacity-60 !cursor-not-allowed`}>
      {children}
      <span className="text-[10px] font-medium">({notConnectedLabel(language)})</span>
    </button>
  );
};
