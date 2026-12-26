'use client';

import React, { useMemo } from 'react';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { ChartContainer, DEFAULT_CHART_TOOLTIP } from '@/components/ui/ChartContainer';
import { useDashboardStore } from '@/stores/dashboardStore';
import { formatPercent } from '@/utils/formatters';

interface DepartmentMetric {
  nameEn: string;
  nameMr: string;
  slaRate: number;
  avgTatMin: number;
}

const DEPARTMENT_METRICS: DepartmentMetric[] = [
  { nameEn: 'Public Health', nameMr: 'सार्वजनिक आरोग्य', slaRate: 98.4, avgTatMin: 24 },
  { nameEn: 'Home / Police', nameMr: 'गृह व पोलीस', slaRate: 97.8, avgTatMin: 28 },
  { nameEn: 'Urban Dev', nameMr: 'नगर विकास', slaRate: 96.5, avgTatMin: 32 },
  { nameEn: 'Revenue', nameMr: 'महसूल विभाग', slaRate: 95.2, avgTatMin: 38 },
  { nameEn: 'Agriculture', nameMr: 'कृषी विभाग', slaRate: 94.6, avgTatMin: 42 },
  { nameEn: 'Public Works', nameMr: 'सार्वजनिक बांधकाम', slaRate: 93.8, avgTatMin: 46 },
];

export const DepartmentResolutionChart: React.FC = () => {
  const { language } = useDashboardStore();

  const avgSla = useMemo(
    () =>
      DEPARTMENT_METRICS.reduce((acc, d) => acc + d.slaRate, 0) / DEPARTMENT_METRICS.length,
    []
  );

  const chartOption = useMemo(() => {
    const categories = DEPARTMENT_METRICS.map((d) =>
      language === 'mr' ? d.nameMr : d.nameEn
    ).reverse();
    const values = DEPARTMENT_METRICS.map((d) => d.slaRate).reverse();
    const tats = DEPARTMENT_METRICS.map((d) => d.avgTatMin).reverse();

    return {
      tooltip: {
        ...DEFAULT_CHART_TOOLTIP,
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: Array<{ name: string; value: number; dataIndex: number }>) => {
          const item = params[0];
          const tat = tats[item.dataIndex];
          return `<div style="padding:2px 4px;">
            <div style="font-weight:bold; margin-bottom:2px;">${item.name}</div>
            <div style="color:#20A765;">SLA Compliance: <strong>${item.value}%</strong></div>
            <div style="color:#CBD5E1; font-size:10px;">Avg Response TAT: <strong>${tat} mins</strong></div>
          </div>`;
        },
      },
      grid: { left: '2%', right: '14%', top: '6%', bottom: '3%', containLabel: true },
      xAxis: {
        type: 'value',
        min: 85,
        max: 100,
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { lineStyle: { color: '#F1F5F9', type: 'dashed' } },
        axisLabel: { color: '#475569', fontSize: 9, formatter: '{value}%' },
      },
      yAxis: {
        type: 'category',
        data: categories,
        axisLine: { lineStyle: { color: '#CBD5E1' } },
        axisTick: { show: false },
        axisLabel: { color: '#1E293B', fontSize: 10, fontWeight: 600 },
      },
      series: [
        {
          name: 'SLA Rate',
          type: 'bar',
          data: values,
          barWidth: 10,
          itemStyle: {
            borderRadius: [0, 4, 4, 0],
            color: (params: { dataIndex: number }) => {
              const palette = ['#0284C7', '#20A765', '#7C3AED', '#D97706', '#15803D', '#1B2A4A'];
              return palette[params.dataIndex % palette.length];
            },
          },
          label: {
            show: true,
            position: 'right',
            formatter: '{c}%',
            fontSize: 10,
            color: '#1E293B',
            fontWeight: 700,
          },
        },
      ],
    };
  }, [language]);

  return (
    <ChartContainer
      className="shrink-0"
      title={language === 'mr' ? 'विभागीय निवारण व एसएलए कामगिरी' : 'Departmental SLA & Resolution'}
      indicatorColorClass="bg-[var(--chart-purple)]"
      badge={<><SampleDataBadge />
        <span className="text-[10px] font-mono text-purple-800 bg-purple-50 border border-purple-200 px-2 py-0.5 rounded font-bold">
          Avg {formatPercent(avgSla, 1)} SLA
        </span>
      </>}
      option={chartOption}
      heightClass="h-48"
    />
  );
};

export default DepartmentResolutionChart;
