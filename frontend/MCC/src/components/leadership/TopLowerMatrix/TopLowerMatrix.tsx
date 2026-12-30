'use client';

import React, { useMemo, useState } from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { useTranslation } from '@/lib/translations';
import type { DistrictData } from '@/types/dashboard';
import { ArrowTrendingUpIcon, ArrowTrendingDownIcon } from '@heroicons/react/20/solid';
import {
  getDistrictName,
  getDivisionName,
} from '@/lib/dataLocalization';
import { useActivity } from '@/hooks/useActivity';
import { activityCount, districtId, districtOfCode, rankByActivity } from '@/lib/activity';
import { EmptyFeed } from '@/components/shared/EmptyFeed';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { TopLowerMatrixSkeleton } from '@/components/skeletons/TopLowerMatrixSkeleton';

interface MatrixRow {
  id: string;
  rank: number | null;
  name: string;
  division: string;
  extreme: 'Top High' | 'Lower Band';
  metricPercent: number;
  cpi: number;
}

export const TopLowerMatrix: React.FC = () => {
  const { districts, districtsSource, selectedDivision, selectedDistrictId, setSelectedDistrictId, language, isLoadingData } =
    useDashboardStore();
  const t = useTranslation(language);
  const { activity } = useActivity();
  const [filterMode, setFilterMode] = useState<'all' | 'top' | 'lower'>('all');

  // Compute dynamic top 5 and bottom 5 from live store
  const matrixData: MatrixRow[] = useMemo(() => {
    // 1. Filter by selected division if not "All Maharashtra"
    const pool = districts.filter(
      (d): d is DistrictData & { cpi: number } =>
        d.cpi !== null && (selectedDivision === 'All Maharashtra' || d.division === selectedDivision)
    );
    if (pool.length < 2) {
      // No scores yet: rank by the number of real records instead, and say so in the heading.
      const ranked = rankByActivity(activity?.districts ?? [], selectedDivision);
      if (ranked.length < 2) return [];
      const highest = activityCount(ranked[0]) || 1;
      const size = Math.min(5, Math.ceil(ranked.length / 2));
      const toRow = (row: (typeof ranked)[number], extreme: MatrixRow['extreme']): MatrixRow => ({
        id: districtId(row.name),
        rank: ranked.indexOf(row) + 1,
        name: row.name,
        division: districtOfCode(row.district_code)?.division ?? '',
        extreme,
        metricPercent: Math.round((activityCount(row) / highest) * 100),
        cpi: activityCount(row),
      });
      return [
        ...ranked.slice(0, size).map((row) => toRow(row, 'Top High')),
        ...ranked.slice(Math.max(size, ranked.length - 5)).reverse().map((row) => toRow(row, 'Lower Band')),
      ];
    }

    // Sort pool by CPI descending
    const sorted = [...pool].sort((a, b) => b.cpi - a.cpi);

    // Prevent overlap when fewer than 10 districts match (e.g. 7 Konkan districts)
    const topCount = sorted.length < 10 ? Math.ceil(sorted.length / 2) : 5;
    const topSource = sorted.slice(0, topCount);
    const bottomSource = (sorted.length < 10 ? sorted.slice(topCount) : sorted.slice(-5)).slice().reverse();

    const toMatrixRow = (d: (typeof sorted)[number], extreme: 'Top High' | 'Lower Band'): MatrixRow => ({
      id: d.id,
      rank: d.rank,
      name: d.name,
      division: d.division,
      extreme,
      metricPercent: Math.round(d.cpi),
      cpi: d.cpi,
    });

    return [
      ...topSource.map((d) => toMatrixRow(d, 'Top High')),
      ...bottomSource.map((d) => toMatrixRow(d, 'Lower Band')),
    ];
  }, [districts, selectedDivision, activity]);
  const byActivity = matrixData.length > 0 && !districts.some((d) => d.cpi !== null);

  const displayedRows = matrixData.filter((r) => {
    if (filterMode === 'top') return r.extreme === 'Top High';
    if (filterMode === 'lower') return r.extreme === 'Lower Band';
    return true;
  });

  if (isLoadingData) {
    return <TopLowerMatrixSkeleton />;
  }

  return (
    <div className="bg-white rounded-xl shadow-sm border border-slate-200/80 flex flex-col overflow-hidden h-full min-h-0">
      {/* Header matching Wireframe 2 */}
      <div className="px-2 py-1 border-b border-slate-100 bg-white flex items-center justify-between flex-wrap gap-1 shrink-0">
        <div className="flex items-center gap-1.5">
          <h3 className="text-xs sm:text-sm font-bold text-gov-primary tracking-tight">
            {byActivity ? (language === 'mr' ? 'बातम्या व प्रसिद्धीपत्रके, ३० दिवस' : 'News and releases, 30 days') : t.leadership.matrixTitle}
          </h3>
          {districtsSource === 'demo' && <SampleDataBadge />}
          {selectedDivision !== 'All Maharashtra' && (
            <span className="text-[10px] font-mono border-l-2 border-gov-blue pl-1.5 text-gov-blue font-semibold whitespace-nowrap">
              {language === 'mr' ? getDivisionName(selectedDivision, 'mr') : selectedDivision}
            </span>
          )}
        </div>

        <div className="flex gap-1 text-xs">
          <button
            onClick={() => setFilterMode('all')}
            className={`px-2 py-0.5 rounded text-xs font-semibold transition-colors cursor-pointer ${
              filterMode === 'all'
                ? 'bg-gov-primary text-white shadow-2xs'
                : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {t.leadership.matrixAllBtn}
          </button>
          <button
            onClick={() => setFilterMode('top')}
            className={`px-2 py-0.5 rounded text-xs font-semibold transition-colors cursor-pointer ${
              filterMode === 'top'
                ? 'bg-[#20A765] text-white shadow-2xs'
                : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {t.leadership.matrixTopBtn}
          </button>
          <button
            onClick={() => setFilterMode('lower')}
            className={`px-2 py-0.5 rounded text-xs font-semibold transition-colors cursor-pointer ${
              filterMode === 'lower'
                ? 'bg-[#E94B4B] text-white shadow-2xs'
                : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {t.leadership.matrixLowerBtn}
          </button>
        </div>
      </div>

      {/* Wireframe Diagram Table Representation */}
      <div className="p-1 flex-1 min-h-0 flex flex-col overflow-hidden">
        <div className="overflow-x-auto -mx-1 px-1 border border-slate-200/90 rounded-lg shadow-2xs flex-1 min-h-0 overflow-y-auto scrollbar-thin">
          <table className="w-full text-left text-xs table-fixed">
            <colgroup>
              <col className="w-[50%]" />
              <col className="w-[27%]" />
              <col className="w-[23%]" />
            </colgroup>
            <thead className="bg-slate-50 text-gov-primary font-bold border-b border-slate-200 text-xs sticky top-0 z-10">
              <tr>
                <th
                  style={{ padding: '6px 4px' }}
                  className="py-3 px-3 text-[11px] sm:text-xs font-bold text-slate-800 truncate"
                  title={language === 'mr' ? 'जिल्ह्याचे नाव' : 'District Name'}
                >
                  {language === 'mr' ? 'जिल्हा' : 'District'}
                </th>
                <th
                  style={{ padding: '6px 4px' }}
                  className="py-3 px-3 text-[11px] sm:text-xs font-bold text-slate-800 truncate"
                  title={byActivity ? (language === 'mr' ? 'नोंदींची संख्या, गुणांक नाही' : 'Number of records, not a score') : language === 'mr' ? 'सक्रियता व सीपीआय' : 'Activity & CPI'}
                >
                  {byActivity ? (language === 'mr' ? 'नोंदी' : 'Records') : language === 'mr' ? 'सीपीआय' : 'CPI'}
                </th>
                <th
                  style={{ padding: '6px 4px' }}
                  className="py-3 px-3 text-right text-[11px] sm:text-xs font-bold text-slate-800 truncate"
                  title={language === 'mr' ? 'कामगिरी गट' : 'Coverage Extreme'}
                >
                  {language === 'mr' ? 'गट' : 'Extreme'}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 font-sans text-slate-800 text-xs">
              {displayedRows.map((row) => {
                const isTop = row.extreme === 'Top High';
                const isSelected = row.id === selectedDistrictId;

                return (
                  <tr
                    key={`${row.extreme}-${row.id}`}
                    role="button"
                    tabIndex={0}
                    onClick={() => setSelectedDistrictId(row.id)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        setSelectedDistrictId(row.id);
                      }
                    }}
                    className={`cursor-pointer transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-gov-blue ${
                      isSelected
                        ? 'bg-blue-50/70 border-l-2 border-l-gov-blue font-medium'
                        : 'hover:bg-slate-50/80'
                    }`}
                  >
                    <td style={{ padding: '6px 4px' }} className="truncate" title={`${row.name} (${row.division})`}>
                      <div className="flex items-center gap-1.5 min-w-0">
                        {row.rank !== null && (
                          <span className="font-mono text-xs text-slate-400 font-bold shrink-0">
                            #{row.rank}
                          </span>
                        )}
                        <span className="font-bold text-slate-900 text-xs sm:text-[13px] block leading-tight truncate">
                          {language === 'mr' ? getDistrictName(row.name, 'mr') : row.name}
                        </span>
                      </div>
                    </td>

                    <td style={{ padding: '4px 4px' }} className="truncate">
                      <div className="flex items-center gap-1">
                        <div className="hidden 2xl:inline-block w-8 bg-slate-200 h-1.5 rounded-full overflow-hidden shrink-0">
                          <div
                            className={`h-full rounded-full ${
                              isTop ? 'bg-[#20A765]' : 'bg-[#F2994A]'
                            }`}
                            style={{ width: `${row.metricPercent}%` }}
                          ></div>
                        </div>
                        <span className="font-mono font-bold text-slate-900 text-xs">
                          {row.cpi}
                        </span>
                      </div>
                    </td>

                    <td style={{ padding: '4px 4px' }} className="text-right truncate">
                      <span
                        className={`inline-flex items-center gap-0.5 text-[10px] sm:text-[10.5px] font-bold px-1 py-0.5 rounded ${
                          isTop
                            ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                            : 'bg-amber-50 text-amber-700 border border-amber-200'
                        }`}
                      >
                        {isTop ? (
                          <ArrowTrendingUpIcon className="w-2.5 h-2.5 shrink-0 text-emerald-600" />
                        ) : (
                          <ArrowTrendingDownIcon className="w-2.5 h-2.5 shrink-0 text-amber-600" />
                        )}
                        <span>{byActivity ? (isTop ? (language === 'mr' ? 'जास्त' : 'Most') : language === 'mr' ? 'कमी' : 'Fewest') : isTop ? 'Top' : 'Low'}</span>
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {matrixData.length === 0 && <EmptyFeed source={districtsSource} />}
        </div>
      </div>
    </div>
  );
};
