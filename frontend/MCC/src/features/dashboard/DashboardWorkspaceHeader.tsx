'use client';

import React from 'react';
import { Button } from '@/components/ui/Button';
import { formatDistrictLabel } from '@/utils/formatters';
import type { Language } from '@/types/dashboard';

export type DashboardWorkspaceView = 'overview' | 'performance' | 'media' | 'crisis' | 'all';

export interface DashboardWorkspaceHeaderProps {
  language: Language;
  selectedDistrictId: string;
  activeView: DashboardWorkspaceView;
  onSelectView: (view: DashboardWorkspaceView) => void;
  onResetDistrict: () => void;
}

const VIEW_TABS: Array<{ id: DashboardWorkspaceView; en: string; mr: string }> = [
  { id: 'overview', en: 'Command Center (3-Col)', mr: 'कमांड सेंटर (३-स्तंभ)' },
  { id: 'performance', en: 'District Performance', mr: 'जिल्हा कामगिरी (CPI)' },
  { id: 'media', en: 'Media & Broadcast', mr: 'माध्यम व थेट प्रक्षेपण' },
  { id: 'crisis', en: 'Crisis Desk', mr: 'आपत्कालीन कक्ष' },
  { id: 'all', en: 'Command Wall (All)', mr: 'सर्व विभाग (कमांड वॉल)' },
];

export const DashboardWorkspaceHeader: React.FC<DashboardWorkspaceHeaderProps> = ({
  language,
  selectedDistrictId,
  activeView,
  onSelectView,
  onResetDistrict,
}) => {
  const isFiltered = Boolean(selectedDistrictId && selectedDistrictId !== 'all');

  return (
    <div className="shrink-0 flex items-center justify-between flex-wrap gap-1.5 w-full bg-[var(--bg-surface)] px-2 py-1 rounded-[var(--radius-md)] border border-[var(--border-subtle)] shadow-[var(--shadow-2xs)] min-h-[28px]">
      <div className="flex items-center gap-1.5 flex-wrap min-w-0">
        <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse shrink-0" aria-hidden="true" />
        <h2 className="text-[10px] font-bold text-[var(--gov-primary)] uppercase tracking-wider truncate">
          {language === 'mr' ? 'कमांड सेंटर (३-स्तंभ कार्यक्षेत्र)' : 'Command Center (3-Column Workspace)'}
        </h2>
        <span className="text-[10px] font-semibold text-[var(--text-secondary)] font-mono bg-[var(--bg-surface-secondary)] border border-[var(--border-subtle)] px-1.5 py-0.5 rounded whitespace-nowrap">
          {isFiltered
            ? `${formatDistrictLabel(selectedDistrictId)} District Telemetry`
            : language === 'mr'
            ? 'सर्व ३६ जिल्हे थेट'
            : 'Statewide 36 Districts Live'}
        </span>
        {isFiltered && (
          <Button
            variant="ghost"
            size="xs"
            onClick={onResetDistrict}
            title="Reset to Statewide 36 Districts"
            className="px-1.5 py-0.5 text-[10px] bg-slate-100 hover:bg-slate-200"
          >
            ✕ {language === 'mr' ? 'रीसेट' : 'Reset'}
          </Button>
        )}
      </div>

      <div
        role="tablist"
        aria-label={language === 'mr' ? 'डॅशबोर्ड दृश्य निवडा' : 'Dashboard workspace views'}
        className="inline-flex items-center gap-0.5 bg-slate-100 p-0.5 rounded-[var(--radius-sm)] border border-[var(--border-subtle)] overflow-x-auto max-w-full text-xs shrink-0 no-scrollbar"
      >
        {VIEW_TABS.map((tab) => {
          const isActive = activeView === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              onClick={() => onSelectView(tab.id)}
              className={`px-2 py-0.5 rounded text-[11px] font-semibold transition-all shrink-0 cursor-pointer whitespace-nowrap focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)] ${
                isActive
                  ? 'bg-white text-[var(--text-primary)] shadow-[var(--shadow-xs)] font-bold'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)] hover:bg-slate-200/60'
              }`}
            >
              {language === 'mr' ? tab.mr : tab.en}
            </button>
          );
        })}
      </div>
    </div>
  );
};
