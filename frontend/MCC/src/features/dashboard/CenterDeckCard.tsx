'use client';

import React from 'react';
import dynamic from 'next/dynamic';
import { EnhancedMaharashtraGISMap } from '@/components/dashboard/EnhancedMaharashtraGISMap';
import { Skeleton } from '@/components/shared/Skeleton';
import type { Language } from '@/types/dashboard';

export type CenterDeckTab = 'map' | 'leaderboard' | 'score' | 'department';

const TabSkeleton = () => (
  <div className="p-3 space-y-2" role="status" aria-label="Loading panel">
    <Skeleton className="h-6 w-40 rounded" />
    <Skeleton className="h-44 w-full rounded-lg" />
  </div>
);

const DistrictLeaderboard = dynamic(
  () => import('@/components/zones/DistrictLeaderboard/DistrictLeaderboard').then((m) => m.DistrictLeaderboard),
  { ssr: false, loading: TabSkeleton }
);
const ScoreDecomposition = dynamic(
  () => import('@/components/zones/ScoreDecomposition/ScoreDecomposition').then((m) => m.ScoreDecomposition),
  { ssr: false, loading: TabSkeleton }
);
const DepartmentResolutionChart = dynamic(
  () => import('@/components/dashboard/DepartmentResolutionChart').then((m) => m.DepartmentResolutionChart),
  { ssr: false, loading: TabSkeleton }
);

export interface CenterDeckCardProps {
  language: Language;
  centerTab: CenterDeckTab;
  onSelectTab: (tab: CenterDeckTab) => void;
  onDistrictSelect: (district: { id: string; name: string }) => void;
}

const CENTER_TABS: Array<{ id: CenterDeckTab; en: string; mr: string }> = [
  { id: 'map', en: 'GIS Map', mr: 'नकाशा' },
  { id: 'leaderboard', en: 'Leaderboard', mr: 'जिल्हा तक्ता' },
  { id: 'score', en: 'CPI Pillars', mr: 'गुण रचना' },
  { id: 'department', en: 'Dept SLA', mr: 'विभाग SLA' },
];

export const CenterDeckCard: React.FC<CenterDeckCardProps> = ({
  language,
  centerTab,
  onSelectTab,
  onDistrictSelect,
}) => {
  const titleMap: Record<CenterDeckTab, string> = {
    map: language === 'mr' ? '३६ जिल्हे थेट GIS नकाशा' : '36-District Live GIS Map',
    leaderboard: language === 'mr' ? '३६ जिल्हे क्रमवारी तक्ता' : '36-District Roster Table',
    score: language === 'mr' ? 'गुण रचना (३५/३५/३०)' : 'Score Decomposition (35/35/30)',
    department: language === 'mr' ? 'विभागीय तक्रार निवारण' : 'Department Resolution',
  };

  return (
    <div className="flex flex-col bg-[var(--bg-surface)] rounded-[var(--radius-lg)] border border-[var(--border-subtle)] border-t-2 border-t-sky-600 shadow-[var(--shadow-2xs)] hover:shadow-md transition-shadow overflow-hidden h-full flex-1 min-h-0">
      <div className="px-2 py-1.5 bg-[var(--bg-surface-secondary)] border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-1.5 shrink-0">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="w-1.5 h-1.5 rounded-full bg-[var(--gov-primary)] shrink-0" aria-hidden="true" />
          <span className="text-[11px] font-bold text-[var(--text-primary)] uppercase tracking-wider truncate">
            {titleMap[centerTab]}
          </span>
        </div>
        <div
          role="tablist"
          aria-label={language === 'mr' ? 'केंद्रीय नकाशा विभाग' : 'Center deck views'}
          className="inline-flex items-center gap-0.5 bg-slate-200/80 p-0.5 rounded text-[11px] font-semibold overflow-x-auto max-w-full no-scrollbar"
        >
          {CENTER_TABS.map((tab) => {
            const active = centerTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => onSelectTab(tab.id)}
                className={`px-1.5 py-0.5 rounded whitespace-nowrap shrink-0 transition-all cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)] ${
                  active
                    ? 'bg-white text-[var(--text-primary)] shadow-[var(--shadow-2xs)] font-bold'
                    : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
                }`}
              >
                {language === 'mr' ? tab.mr : tab.en}
              </button>
            );
          })}
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-hidden flex flex-col p-0.5">
        {centerTab === 'map' && (
          <EnhancedMaharashtraGISMap
            className="w-full h-full shadow-none border-0"
            onDistrictSelect={onDistrictSelect}
          />
        )}
        {centerTab === 'leaderboard' && (
          <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin">
            <DistrictLeaderboard showChart={false} />
          </div>
        )}
        {centerTab === 'score' && (
          <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin">
            <ScoreDecomposition />
          </div>
        )}
        {centerTab === 'department' && (
          <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin p-1">
            <DepartmentResolutionChart />
          </div>
        )}
      </div>
    </div>
  );
};
