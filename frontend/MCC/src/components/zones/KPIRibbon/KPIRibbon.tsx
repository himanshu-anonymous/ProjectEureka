'use client';

import React, { useMemo, useState, useRef, useEffect } from 'react';
import { KPICard } from './KPICard';
import { KPIRibbonSkeleton } from '@/components/skeletons/KPIRibbonSkeleton';
import { useDashboardStore } from '@/stores/dashboardStore';
import { useTranslation } from '@/lib/translations';
import { displayValue, unavailableLabel } from '@/lib/displayValue';
import { summariseDistricts } from '@/lib/backendClient';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { useActivity } from '@/hooks/useActivity';
import { districtId } from '@/lib/activity';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';

export interface KPIRibbonProps {
  layout?: 'ribbon' | 'column';
}

export const KPIRibbon: React.FC<KPIRibbonProps> = ({ layout = 'ribbon' }) => {
  const {
    language,
    selectedDistrictId,
    setSelectedDistrictId,
    districts,
    districtsSource,
    districtsFetchedAt,
    incidents,
    incidentsSource,
    isLoadingData,
  } = useDashboardStore();

  const { activity } = useActivity();
  const [isDropdownOpen, setIsDropdownOpen] = useState(false);
  const [districtFilterSearch, setDistrictFilterSearch] = useState('');
  const dropdownRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setIsDropdownOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const filteredDistrictList = useMemo(() => {
    if (!districtFilterSearch.trim()) return districts;
    const q = districtFilterSearch.toLowerCase().trim();
    return districts.filter(
      (d) =>
        d.name.toLowerCase().includes(q) ||
        (d.nameMr && d.nameMr.includes(q)) ||
        d.division.toLowerCase().includes(q)
    );
  }, [districts, districtFilterSearch]);

  const t = useTranslation(language);

  const isDistrictSelected = Boolean(selectedDistrictId && selectedDistrictId !== 'all');
  const prettyDistrictName = selectedDistrictId
    .split(/[-\s]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ');

  // Selected district is only meaningful when it is part of the ingested dataset.
  const currentDistrict = isDistrictSelected
    ? districts.find((d) => d.id === selectedDistrictId.toLowerCase()) || null
    : null;

  const metrics = useMemo(() => {
    const isMr = language === 'mr';
    const summary = summariseDistricts(currentDistrict ? [currentDistrict] : districts);
    const scoped = currentDistrict
      ? incidents.filter((inc) => inc.district.toLowerCase() === currentDistrict.name.toLowerCase())
      : incidents;
    const scopeText = currentDistrict
      ? isMr ? 'सर्व नोंदी' : 'All recorded data'
      : isMr ? `${summary.districtCount} जिल्हे · सर्व नोंदी` : `${summary.districtCount} districts · all recorded data`;

    // Without scores, count the real records of the last 30 days instead.
    const row = currentDistrict && activity?.districts.find((d) => districtId(d.name) === currentDistrict.id);
    const counts = currentDistrict
      ? row && { releases: row.releases, news: row.news, positive: row.positive }
      : activity && { releases: activity.releases, news: activity.news, positive: activity.tone.positive };
    const recent = isMr ? 'गेले ३० दिवस' : 'Last 30 days';

    return {
      ...summary,
      scopeText,
      totalReleases: summary.totalReleases || (counts?.releases ?? summary.totalReleases),
      releasesText: summary.totalReleases ? scopeText : counts ? recent : scopeText,
      sentimentPercent: summary.sentimentPercent ?? (counts?.news ? Math.round((counts.positive / counts.news) * 100) : null),
      sentimentText: summary.sentimentPercent !== null || !counts?.news
        ? scopeText
        : isMr ? `${counts.news} बातम्यांपैकी सकारात्मक, ३० दिवस` : `Positive among ${counts.news} headlines, 30 days`,
      openTickets: incidentsSource === 'unavailable' ? null : scoped.filter((inc) => !inc.authorized).length,
    };
  }, [currentDistrict, districts, incidents, incidentsSource, language, activity]);

  if (isLoadingData) {
    return <KPIRibbonSkeleton cardsCount={4} />;
  }

  // A district outside the ingested scope has no telemetry. Never present the
  // statewide aggregates under a district label; say what is actually true.
  if (isDistrictSelected && !currentDistrict) {
    return (
      <section className="w-full space-y-2 select-none" aria-label={t.zone1.sectionTitle}>
        <div className="flex items-center justify-between px-1">
          <div className="flex items-center gap-2">
            <span className="w-2 h-2 rounded-full bg-amber-500 inline-block" />
            <h2 className="text-xs font-bold text-gov-primary uppercase tracking-wider">
              {t.zone1.sectionTitle}
            </h2>
          </div>
          <span className="text-[11px] font-semibold text-slate-500 font-mono bg-slate-100 border border-slate-200 px-2 py-0.5 rounded">
            {prettyDistrictName} {language === 'mr' ? 'जिल्हा कार्यक्षेत्र' : 'District Operations'}
          </span>
        </div>
        <div className="bg-white rounded-xl border border-slate-200/80 shadow-sm px-6 py-8 flex flex-col items-center justify-center text-center gap-2">
          <MaterialIcon name="bar_chart" size="md" className="text-slate-300" />
          <p className="text-sm font-semibold text-slate-700">
            {districtsSource === 'unavailable'
              ? unavailableLabel(language)
              : language === 'mr'
              ? 'या जिल्ह्याची माहिती उपलब्ध नाही'
              : 'No data for this district'}
          </p>
          <p className="text-xs text-slate-500 max-w-sm">
            {language === 'mr'
              ? 'आकडे दाखवता येत नाहीत. दुसरा जिल्हा निवडा किंवा नंतर पुन्हा प्रयत्न करा.'
              : 'No figures can be shown. Choose another district or try again later.'}
          </p>
        </div>
      </section>
    );
  }

  return (
    <section className="w-full space-y-0.5 select-none" aria-label={t.zone1.sectionTitle}>
      {/* Scope Sub-label */}
      <div className="flex items-center justify-between px-1">
        <div className="flex items-center gap-1">
          <h2 className="text-[10px] font-bold text-gov-primary uppercase tracking-wider">
            {t.zone1.sectionTitle}
          </h2>
          {districtsSource === 'demo' && <SampleDataBadge />}
          {districtsSource === 'unavailable' && (
            <span role="status" className="text-[10px] font-semibold text-amber-700">{unavailableLabel(language)}</span>
          )}
          {districtsFetchedAt && (
            <span className="text-[10px] text-slate-500 font-mono">
              {language === 'mr' ? 'मिळवले' : 'Fetched'} {new Date(districtsFetchedAt).toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
        {/* Interactive District Filter Tab & Dropdown */}
        <div className="relative" ref={dropdownRef}>
          <button
            type="button"
            onClick={() => setIsDropdownOpen((prev) => !prev)}
            className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-[9px] font-bold font-mono text-slate-700 bg-white hover:bg-slate-50 border border-slate-300 shadow-2xs hover:border-gov-blue/50 focus:outline-none focus:ring-1 focus:ring-gov-blue transition-all cursor-pointer group"
            aria-haspopup="listbox"
            aria-expanded={isDropdownOpen}
            title={language === 'mr' ? 'जिल्हा निवडा (सर्व ३६ जिल्हे)' : 'Select District (All 36 Districts)'}
          >
            <MaterialIcon name="location_on" size="xs" className="text-gov-primary group-hover:scale-110 transition-transform" />
            <span className="max-w-[130px] sm:max-w-[160px] truncate text-slate-900 font-semibold">
              {currentDistrict
                ? (language === 'mr' ? currentDistrict.nameMr : currentDistrict.name)
                : (language === 'mr' ? 'सर्व ३६ जिल्हे (महाराष्ट्र)' : 'Statewide (All 36 Districts)')}
            </span>
            <MaterialIcon
              name={isDropdownOpen ? 'expand_less' : 'expand_more'}
              size="xs"
              className="text-slate-400 group-hover:text-slate-600"
            />
          </button>

          {isDropdownOpen && (
            <div className="absolute right-0 top-full mt-1 w-64 bg-white rounded-lg shadow-xl border border-slate-200 z-50 py-1 overflow-hidden">
              {/* Search Input */}
              <div className="p-1.5 border-b border-slate-100 bg-slate-50/70">
                <div className="relative">
                  <input
                    type="text"
                    value={districtFilterSearch}
                    onChange={(e) => setDistrictFilterSearch(e.target.value)}
                    placeholder={language === 'mr' ? '३६ जिल्हे शोधा...' : 'Search 36 districts...'}
                    className="w-full text-[11px] bg-white border border-slate-200 rounded px-2 py-1 pl-6 text-slate-800 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-gov-blue"
                    autoFocus
                  />
                  <MaterialIcon
                    name="search"
                    size="xs"
                    className="absolute left-1.5 top-1/2 -translate-y-1/2 text-slate-400"
                  />
                </div>
              </div>

              <div className="max-h-56 overflow-y-auto divide-y divide-slate-50 text-[11px]">
                {/* All Districts Statewide Option */}
                <button
                  type="button"
                  onClick={() => {
                    setSelectedDistrictId('');
                    setIsDropdownOpen(false);
                    setDistrictFilterSearch('');
                  }}
                  className={`w-full text-left px-3 py-1.5 flex items-center justify-between hover:bg-gov-blue/5 transition-colors cursor-pointer ${
                    !isDistrictSelected ? 'bg-gov-blue/10 font-bold text-gov-primary' : 'text-slate-700'
                  }`}
                >
                  <span className="flex items-center gap-1.5">
                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-500" />
                    <span>{language === 'mr' ? 'सर्व ३६ जिल्हे (महाराष्ट्र राज्य)' : 'All Districts (Statewide)'}</span>
                  </span>
                  {!isDistrictSelected && <span className="text-[10px] text-gov-primary font-bold">✓</span>}
                </button>

                {/* 36 Districts in exact ranking order */}
                {filteredDistrictList.map((d) => {
                  const isSelected = selectedDistrictId.toLowerCase() === d.id.toLowerCase();
                  const dName = language === 'mr' ? d.nameMr : d.name;
                  return (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() => {
                        setSelectedDistrictId(d.id);
                        setIsDropdownOpen(false);
                        setDistrictFilterSearch('');
                      }}
                      className={`w-full text-left px-3 py-1.5 flex items-center justify-between hover:bg-slate-50 transition-colors cursor-pointer ${
                        isSelected ? 'bg-gov-primary/10 font-bold text-gov-primary' : 'text-slate-700'
                      }`}
                    >
                      <div className="flex items-center gap-1.5 truncate">
                        {d.rank !== null && (
                          <span className="text-[9px] font-mono font-bold px-1 py-0.2 rounded bg-slate-100 text-slate-600 border border-slate-200 shrink-0">
                            #{d.rank}
                          </span>
                        )}
                        <span className="truncate">{dName}</span>
                      </div>
                      <div className="flex items-center gap-1 shrink-0 text-[10px] text-slate-400 font-mono">
                        <span>CPI {displayValue(d.cpi, language)}</span>
                        {isSelected && <span className="text-gov-primary font-bold ml-1">✓</span>}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* KPI Cards: 2x2 grid in column mode, 4-col in ribbon mode */}
      <div
        className={
          layout === 'ribbon'
            ? 'grid grid-cols-2 lg:grid-cols-4 gap-1 sm:gap-1.5 w-full items-stretch'
            : 'grid grid-cols-2 gap-1 w-full items-stretch'
        }
      >
        <KPICard
          icon="description"
          title={t.zone1.totalReleases}
          value={displayValue(metrics.totalReleases, language)}
          targetText={metrics.releasesText}
          methodologyKey="totalReleases"
        />
        <KPICard
          icon="shield"
          title={t.zone1.avgTAT}
          value={displayValue(metrics.crisisSlaPercent, language, '%')}
          targetText={language === 'mr' ? 'उद्दिष्ट ≥ ९५%' : 'Target ≥ 95%'}
          methodologyKey="crisisSlaResolutionRate"
          chartType="bullet"
          progressPercent={metrics.crisisSlaPercent}
          targetPercent={95}
        />
        <KPICard
          icon="sentiment_satisfied"
          title={t.zone1.sentimentIndex}
          value={displayValue(metrics.sentimentPercent, language, '%')}
          targetText={metrics.sentimentText}
          methodologyKey="sentimentIndex"
        />
        <KPICard
          icon="error"
          title={t.zone1.misinformation}
          value={displayValue(metrics.openTickets, language)}
          unit={metrics.openTickets === null ? undefined : language === 'mr' ? 'चालू' : 'open'}
          targetText={
            incidentsSource === 'unavailable'
              ? unavailableLabel(language)
              : language === 'mr' ? 'सध्या चालू प्रकरणे' : 'Currently open tickets'
          }
          methodologyKey="misinformationTickets"
        />
      </div>
    </section>
  );
};
