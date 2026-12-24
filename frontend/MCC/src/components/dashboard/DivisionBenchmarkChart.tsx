'use client';

import React, { useMemo } from 'react';
import { ChartContainer, DEFAULT_CHART_TOOLTIP } from '@/components/ui/ChartContainer';
import { useDashboardStore } from '@/stores/dashboardStore';
import { formatFixed } from '@/utils/formatters';

export const DivisionBenchmarkChart: React.FC = () => {
  const { districts, language } = useDashboardStore();

  const divisionData = useMemo(() => {
    const divisionMap: Record<string, { totalCpi: number; count: number }> = {};

    districts.forEach((d) => {
      const div = d.division || 'Other';
      if (!divisionMap[div]) {
        divisionMap[div] = { totalCpi: 0, count: 0 };
      }
      divisionMap[div].totalCpi += d.cpi;
      divisionMap[div].count += 1;
    });

    return Object.entries(divisionMap)
      .map(([name, val]) => ({
        name,
        avgCpi: Number(formatFixed(val.totalCpi / val.count, 1, '0')),
      }))
      .sort((a, b) => b.avgCpi - a.avgCpi);
  }, [districts]);

  const divisionOption = useMemo(() => {
    const categories = divisionData.map((d) => d.name);
    const scores = divisionData.map((d) => d.avgCpi);

    return {
      tooltip: {
        ...DEFAULT_CHART_TOOLTIP,
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: Array<{ name: string; value: number }>) => {
          const item = params[0];
          return `<div style="padding:2px 4px;">
            <div style="font-weight:bold; margin-bottom:2px;">${item.name} Division</div>
            <div style="color:#20A765;">Avg CPI Score: <strong>${item.value} / 100</strong></div>
          </div>`;
        },
      },
      grid: { top: 10, right: 36, bottom: 20, left: 12, containLabel: true },
      xAxis: {
        type: 'value',
        min: 70,
        max: 100,
        splitLine: { lineStyle: { color: '#F1F5F9' } },
        axisLabel: { color: '#475569', fontSize: 10 },
      },
      yAxis: {
        type: 'category',
        data: categories,
        axisLine: { lineStyle: { color: '#CBD5E1' } },
        axisLabel: { color: '#1E293B', fontSize: 10, fontWeight: 600 },
      },
      series: [
        {
          type: 'bar',
          data: scores,
          barWidth: '44%',
          itemStyle: {
            borderRadius: [0, 4, 4, 0],
            color: (params: { dataIndex: number }) => {
              const palette = ['#20A765', '#0284C7', '#D97706', '#F2994A', '#1B2A4A', '#64748B'];
              return palette[params.dataIndex % palette.length];
            },
          },
          label: {
            show: true,
            position: 'right',
            formatter: '{c}',
            fontSize: 10,
            color: '#1E293B',
            fontWeight: 700,
          },
        },
      ],
    };
  }, [divisionData]);

  return (
    <ChartContainer
      title={language === 'mr' ? 'विभागीय सीपीआय कामगिरी' : 'Division CPI Benchmark'}
      indicatorColorClass="bg-[var(--chart-neutral)]"
      badge={
        <span className="text-[10px] font-mono text-[var(--text-secondary)] bg-[var(--bg-surface-secondary)] border border-[var(--border-subtle)] px-2 py-0.5 rounded">
          {divisionData.length} Divisions
        </span>
      }
      option={divisionOption}
      empty={divisionData.length === 0}
      emptyTitle="No division metrics available."
      heightClass="h-48"
    />
  );
};

export default DivisionBenchmarkChart;
