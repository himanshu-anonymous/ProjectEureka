'use client';

import React, { useState } from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { useTranslation } from '@/lib/translations';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { getDistrictName } from '@/lib/dataLocalization';
import { EmptyFeed } from '@/components/shared/EmptyFeed';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { OCRFilterPills } from './OCRFilterPills';
import { OCRFeedItem } from './OCRFeedItem';
import { PrintClippingIntakeModal } from '@/components/ingestion/PrintClippingIntakeModal';

export const OCRFeed: React.FC = () => {
  const {
    ocrFeed,
    sentimentFilter,
    setSentimentFilter,
    ocrSource,
    language,
    selectedDistrictId,
    setSelectedDistrictId,
    districts,
  } = useDashboardStore();
  const t = useTranslation(language);

  // Active district resolution
  const activeDistrictObj =
    districts.find((d) => d.id === selectedDistrictId) ||
    districts[0] || { id: 'palghar', name: 'Palghar' };
  const activeDistrictName = activeDistrictObj.name;
  const localizedDistrictName = getDistrictName(activeDistrictName, language);

  const [filterBySelectedDistrict, setFilterBySelectedDistrict] = useState<boolean>(false);
  const [intakeModalOpen, setIntakeModalOpen] = useState<boolean>(false);

  const filteredFeed = ocrFeed.filter((item) => {
    const matchesSentiment =
      sentimentFilter === 'All' ? true : item.sentiment === sentimentFilter;
    const matchesDistrict = filterBySelectedDistrict
      ? item.district.toLowerCase() === activeDistrictName.toLowerCase()
      : true;
    return matchesSentiment && matchesDistrict;
  });

  const districtItemCount = ocrFeed.filter(
    (item) => item.district.toLowerCase() === activeDistrictName.toLowerCase()
  ).length;

  return (
    <div className="bg-surface border border-slate-200 rounded-lg flex flex-col shadow-xs overflow-hidden h-full">
      {/* Header */}
      <div className="px-4 py-3 border-b border-slate-200 bg-surface flex items-center justify-between flex-wrap gap-2">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-bold text-gov-primary tracking-tight">
              {t.zone4.title}
            </h3>
            {ocrSource === 'demo' && <SampleDataBadge />}
          </div>
          <p className="text-[11px] text-slate-500 font-medium">
            {filterBySelectedDistrict
              ? localizedDistrictName
              : language === 'mr' ? 'तुमच्या कार्यक्षेत्रातील कात्रणे' : 'Clippings in your scope'}
          </p>
        </div>

        <div className="flex items-center gap-1.5 text-xs">
          <button
            type="button"
            onClick={() => setIntakeModalOpen(true)}
            className="flex items-center gap-1 px-2.5 py-1 border border-slate-300 bg-white hover:bg-slate-100 text-slate-800 rounded text-[11px] font-semibold transition-colors shadow-2xs cursor-pointer"
          >
            <MaterialIcon name="image" size="xs" />
            <span>{language === 'mr' ? 'कात्रण OCR अपलोड' : 'Upload Clipping (OCR)'}</span>
          </button>
        </div>
      </div>

      {/* District filter */}
      <div className="bg-slate-50 border-b border-slate-200 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 text-xs">
        {/* District Filter Scope Toggle */}
        <div className="flex items-center gap-1">
          <span className="text-[11px] text-slate-500 font-medium">{language === 'mr' ? 'व्याप्ती:' : 'Scope:'}</span>
          <button
            type="button"
            onClick={() => setFilterBySelectedDistrict(false)}
            className={`px-2 py-0.5 rounded text-[10px] font-semibold transition-colors cursor-pointer ${
              !filterBySelectedDistrict
                ? 'bg-gov-primary text-white'
                : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-100'
            }`}
          >
            {language === 'mr' ? `सर्व जिल्हे (${ocrFeed.length})` : `All Districts (${ocrFeed.length})`}
          </button>
          <button
            type="button"
            onClick={() => setFilterBySelectedDistrict(true)}
            className={`px-2 py-0.5 rounded text-[10px] font-semibold transition-colors cursor-pointer ${
              filterBySelectedDistrict
                ? 'bg-amber-600 text-white shadow-2xs'
                : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-100'
            }`}
          >
            {language === 'mr' ? `फक्त ${localizedDistrictName} (${districtItemCount})` : `${activeDistrictName} Only (${districtItemCount})`}
          </button>
        </div>

        {/* Quick District Selector Chips */}
        <div className="flex items-center gap-1 overflow-x-auto text-[10px]">
          {districts.map((d) => (
            <button
              key={d.id}
              type="button"
              onClick={() => setSelectedDistrictId(d.id)}
              className={`px-1.5 py-0.5 rounded border transition-colors cursor-pointer ${
                d.id === selectedDistrictId
                  ? 'bg-slate-800 text-amber-300 font-bold border-slate-900 shadow-2xs'
                  : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-100'
              }`}
            >
              {language === 'mr' ? (d.nameMr || getDistrictName(d.name, 'mr')) : d.name}
            </button>
          ))}
        </div>
      </div>

      <div className="p-3.5 flex flex-col gap-3 flex-1">
        {/* Sentiment Filter Pills */}
        <OCRFilterPills
          activeFilter={sentimentFilter}
          onFilterChange={setSentimentFilter}
        />

        {/* Feed List with smooth scrolling and high contrast */}
        <div className="divide-y divide-slate-100 border border-slate-200 rounded-lg overflow-y-auto max-h-[440px] bg-slate-50/30">
          {ocrFeed.length === 0 ? (
            <EmptyFeed source={ocrSource} />
          ) : filteredFeed.length === 0 ? (
            <div className="p-6 text-center text-xs text-slate-500 space-y-2">
              <MaterialIcon name="newspaper" size="md" className="mx-auto text-slate-400" />
              {language === 'mr' ? (
                <p><strong>{localizedDistrictName}</strong> साठी कोणतीही बातमी उपलब्ध नाही.</p>
              ) : (
                <p>No clippings matching filter for <strong>{activeDistrictName}</strong>.</p>
              )}
            </div>
          ) : (
            filteredFeed.map((item) => (
              <OCRFeedItem key={item.id} item={item} />
            ))
          )}
        </div>
      </div>

      {/* Footer Status */}
      <div className="px-4 py-2 bg-slate-50 border-t border-slate-200 text-[11px] text-slate-500 flex justify-between items-center">
        <span>{language === 'mr' ? `एकूण कात्रणे: ${ocrFeed.length}` : `Clippings: ${ocrFeed.length}`}</span>
      </div>

      <PrintClippingIntakeModal
        isOpen={intakeModalOpen}
        onClose={() => setIntakeModalOpen(false)}
      />
    </div>
  );
};
