'use client';

import React from 'react';
import { MaterialIcon, MaterialIconName } from '@/components/shared/MaterialIcon';
import { MetricHoverDetail } from '@/components/shared/MetricHoverDetail';
import { DASHBOARD_METRIC_METHODOLOGIES } from '@/lib/sentimentEngine';
import { useDashboardStore } from '@/stores/dashboardStore';

export interface KPICardProps {
  icon: MaterialIconName;
  title: string;
  marathiTitle?: string;
  value: string | number;
  unit?: string;
  targetText: string;
  methodologyKey?: keyof typeof DASHBOARD_METRIC_METHODOLOGIES;
  chartType?: 'bullet';
  progressPercent?: number | null;
  targetPercent?: number;
}

export const KPICard: React.FC<KPICardProps> = ({
  icon,
  title,
  marathiTitle,
  value,
  unit,
  targetText,
  methodologyKey,
  chartType,
  progressPercent,
  targetPercent,
}) => {
  const { language } = useDashboardStore();

  return (
    <MetricHoverDetail
      methodologyKey={methodologyKey}
      currentValue={value}
      unit={unit}
      targetText={targetText}
      position="bottom"
      className="w-full h-full"
    >
      <div className="bg-white border border-slate-200/90 rounded-md p-1.5 flex flex-col justify-between shadow-2xs hover:border-slate-300 hover:shadow-xs transition-all h-full min-h-[44px] group">
        {/* 1. Header: Icon + Title */}
        <div className="flex items-center justify-between mb-0.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <div className="p-0.5 rounded bg-slate-100 group-hover:bg-blue-50 text-slate-600 group-hover:text-gov-primary transition-colors shrink-0">
              <MaterialIcon name={icon} size="xs" />
            </div>
            <div className="min-w-0">
              <h4 className="text-xs sm:text-[13px] font-bold text-slate-900 leading-tight truncate group-hover:text-gov-primary transition-colors">
                {language === 'mr' && marathiTitle ? marathiTitle : title}
              </h4>
            </div>
          </div>
          <span className="text-[10px] text-slate-400 group-hover:text-amber-600 font-bold transition-colors">
            ⓘ
          </span>
        </div>

        {/* 2. Primary Metric + Micro-Chart */}
        <div className="flex-1 flex flex-col justify-between my-0.5">
          <div className="flex items-center justify-between gap-1">
            <div className="flex items-baseline gap-1 text-base sm:text-lg font-black font-mono tracking-tight text-slate-900 leading-none">
              <span>{value}</span>
              {unit && <span className="text-xs font-semibold font-sans text-slate-500">{unit}</span>}
            </div>

            {/* Micro-Visualizations */}
            {chartType === 'bullet' && typeof progressPercent === 'number' && targetPercent !== undefined && (
              <div className="w-14 sm:w-16 shrink-0 flex flex-col gap-0.2" title={`Actual: ${progressPercent}% vs Target: ${targetPercent}%`}>
                <span className="text-[8.5px] font-mono font-semibold text-slate-600 leading-none">Tgt {targetPercent}%</span>
                <div className="relative w-full h-1 bg-slate-100 rounded-full overflow-hidden border border-slate-200">
                  <div
                    className={`h-full rounded-full transition-all ${progressPercent >= targetPercent ? 'bg-[#20A765]' : 'bg-[#F2994A]'}`}
                    style={{ width: `${Math.min(100, progressPercent)}%` }}
                  />
                  <div className="absolute top-0 bottom-0 w-0.5 bg-slate-900 z-10" style={{ left: `${targetPercent}%` }} />
                </div>
              </div>
            )}
          </div>
        </div>

        {/* 3. Supporting Context Footer */}
        <div className="flex items-center justify-between text-xs mt-0.5 pt-0.5 border-t border-slate-100">
          <span className="font-semibold text-[10.5px] sm:text-xs truncate text-slate-600" title={targetText}>
            {targetText}
          </span>
        </div>
      </div>
    </MetricHoverDetail>
  );
};
