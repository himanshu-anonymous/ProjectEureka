'use client';

import React, { useMemo, useState } from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { useTranslation } from '@/lib/translations';
import { LeaderboardTabs, LeaderboardTab } from './LeaderboardTabs';
import { DistrictPerformanceChart } from './DistrictPerformanceChart';
import { DistrictSearchBar, DistrictViewScope } from './DistrictSearchBar';
import { DistrictTable } from './DistrictTable';
import { EmptyFeed } from '@/components/shared/EmptyFeed';
import type { Language } from '@/types/dashboard';
import { useActivity } from '@/hooks/useActivity';
import { districtId, districtOfCode, rankByActivity, type DistrictActivity } from '@/lib/activity';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { LeaderboardSkeleton } from '@/components/skeletons/LeaderboardSkeleton';

export interface DistrictLeaderboardProps {
  showChart?: boolean;
  /** Optional prop to enable cross-panel highlighting when a district row is clicked */
  highlightDistrict?: (districtId: string) => void;
}

interface ActivityTableProps {
  rows: DistrictActivity[];
  selectedDistrictId: string;
  onSelectDistrict: (id: string) => void;
  language: Language;
}

/** Districts by number of real records, shown until scores exist. */
const ActivityTable: React.FC<ActivityTableProps> = ({ rows, selectedDistrictId, onSelectDistrict, language }) => {
  const mr = language === 'mr';
  return (
    <div className="overflow-auto max-h-[420px]">
      <p className="pb-2 text-xs text-slate-500">
        {mr ? 'गेल्या ३० दिवसांतील नोंदींची संख्या. हा कामगिरी गुणांक नाही.' : 'Number of records in the last 30 days. This is not a performance score.'}
      </p>
      <table className="w-full text-xs">
        <thead className="text-left text-slate-500">
          <tr>
            <th className="py-1.5">{mr ? 'जिल्हा' : 'District'}</th>
            <th className="py-1.5 text-right">{mr ? 'प्रसिद्धीपत्रके' : 'Releases'}</th>
            <th className="py-1.5 text-right">{mr ? 'बातम्या' : 'News'}</th>
            <th className="py-1.5 text-right">{mr ? 'नकारात्मक' : 'Negative'}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {rows.map((row) => {
            const id = districtId(row.name);
            return (
              <tr key={row.district_code} className={id === selectedDistrictId ? 'bg-blue-50' : 'hover:bg-slate-50'}>
                <td className="py-1.5">
                  <button type="button" className="font-semibold text-slate-900 cursor-pointer" onClick={() => onSelectDistrict(id)}>
                    {mr ? districtOfCode(row.district_code)?.nameMr : row.name}
                  </button>
                </td>
                <td className="py-1.5 text-right font-mono">{row.releases}</td>
                <td className="py-1.5 text-right font-mono">{row.news}</td>
                <td className="py-1.5 text-right font-mono">{row.negative}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export const DistrictLeaderboard: React.FC<DistrictLeaderboardProps> = (
  { showChart = true, highlightDistrict }: DistrictLeaderboardProps) => {
  const {
    districts,
    districtsSource,
    selectedDistrictId,
    setSelectedDistrictId,
    selectedDivision,
    searchDistrict,
    setSearchDistrict,
    language,
    isLoadingData,
  } = useDashboardStore();
  const t = useTranslation(language);
  const { activity } = useActivity();
  const unscored = !districts.some((d) => d.cpi !== null);

  const [activeTab, setActiveTab] = useState<LeaderboardTab>('cpi');
  const [viewScope, setViewScope] = useState<DistrictViewScope>('topBottom5');

  // Filtered districts according to division, search, and user-requested view scope (Top 5 & Low 5 only)
  const scopedDistricts = useMemo(() => {
    const divisionAndSearchFiltered = districts.filter((d) => {
      const matchesDivision =
        selectedDivision === 'All Maharashtra' || d.division === selectedDivision;
      const matchesSearch = d.name.toLowerCase().includes(searchDistrict.toLowerCase());
      return matchesDivision && matchesSearch;
    });

    // If user is actively searching by text, show all search matches
    if (searchDistrict.trim().length > 0) {
      return divisionAndSearchFiltered;
    }

    // Highest CPI first; districts without a score go last
    const sorted = [...divisionAndSearchFiltered].sort((a, b) => (b.cpi ?? -1) - (a.cpi ?? -1));

    if (viewScope === 'top5') {
      return sorted.slice(0, 5);
    }
    if (viewScope === 'low5') {
      return sorted.slice(-5);
    }
    if (viewScope === 'topBottom5') {
      if (sorted.length <= 10) return sorted;
      const top5 = sorted.slice(0, 5);
      const bottom5 = sorted.slice(-5);
      return [...top5, ...bottom5];
    }

    return sorted;
  }, [districts, selectedDivision, searchDistrict, viewScope]);

  // Safeguard #1: Return skeleton directly at root level to prevent double card wrappers
  if (isLoadingData) {
    return <LeaderboardSkeleton />;
  }

  return (
    <div className="bg-white rounded-xl shadow-sm border border-slate-200/80 flex flex-col overflow-hidden h-full">
      {/* Header and Sub-tabs */}
      <div className="p-4 sm:p-5 border-b border-slate-100 bg-white">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-sm font-bold text-gov-primary tracking-tight">
            {t.zone2.title}
          </h3>
          {districtsSource === 'demo' ? (
            <SampleDataBadge />
          ) : (
            <span className="text-[11px] text-slate-500 font-medium hidden sm:inline">{t.zone2.subtitle}</span>
          )}
        </div>
        <LeaderboardTabs activeTab={activeTab} onTabChange={setActiveTab} />
      </div>

      <div className="p-4 sm:p-5 flex-1 flex flex-col justify-between gap-4">
        {/* Top 5 Bar Chart */}
        {showChart && districts.length > 0 && !(unscored && activity) && (
          <DistrictPerformanceChart
            districts={districts}
            selectedDistrictId={selectedDistrictId}
            onSelectDistrict={setSelectedDistrictId}
          />
        )}

        {/* Controls: Search and Division Counter + Top 5 & Low 5 Dropdown */}
        <DistrictSearchBar
          searchDistrict={searchDistrict}
          onSearchChange={setSearchDistrict}
          filteredCount={scopedDistricts.length}
          totalCount={districts.length}
          viewScope={viewScope}
          onViewScopeChange={setViewScope}
        />

        {/* Ranked District Table - rows now support cross-panel highlighting and prominent KRA highlighting */}
        {unscored && activity ? (
          <ActivityTable
            rows={rankByActivity(activity.districts, selectedDivision).filter((row) =>
              row.name.toLowerCase().includes(searchDistrict.toLowerCase())
            )}
            selectedDistrictId={selectedDistrictId}
            onSelectDistrict={setSelectedDistrictId}
            language={language}
          />
        ) : (
        <DistrictTable
          districts={scopedDistricts}
          selectedDistrictId={selectedDistrictId}
          onSelectDistrict={setSelectedDistrictId}
          highlightDistrict={highlightDistrict}
          viewScope={viewScope}
        />
        )}
        {districts.length === 0 && <EmptyFeed source={districtsSource} />}
      </div>
    </div>
  );
};
