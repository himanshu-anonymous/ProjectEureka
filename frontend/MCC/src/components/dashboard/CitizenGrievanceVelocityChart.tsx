'use client';

import React, { useMemo } from 'react';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { ChartContainer, DEFAULT_CHART_TOOLTIP } from '@/components/ui/ChartContainer';
import { useDashboardStore } from '@/stores/dashboardStore';
import { formatNumber, formatPercent } from '@/utils/formatters';

interface IntakeChannelMetric {
  channelEn: string;
  channelMr: string;
  volume: number;
  resolvedPct: number;
  avgTatHours: number;
  color: string;
}

const INTAKE_CHANNELS: IntakeChannelMetric[] = [
  {
    channelEn: 'Aaple Sarkar Portal',
    channelMr: 'आपले सरकार पोर्टल',
    volume: 14250,
    resolvedPct: 97.4,
    avgTatHours: 18,
    color: '#0284C7',
  },
  {
    channelEn: 'CM Helpline 1800',
    channelMr: 'मुख्यमंत्री हेल्पलाईन १८००',
    volume: 8920,
    resolvedPct: 98.6,
    avgTatHours: 6,
    color: '#20A765',
  },
  {
    channelEn: 'WhatsApp Citizen Bot',
    channelMr: 'व्हॉट्सॲप बॉट',
    volume: 19840,
    resolvedPct: 96.2,
    avgTatHours: 2,
    color: '#15803D',
  },
  {
    channelEn: 'Social Media Desk',
    channelMr: 'सोशल मीडिया डेस्क',
    volume: 6410,
    resolvedPct: 95.8,
    avgTatHours: 4,
    color: '#D97706',
  },
  {
    channelEn: 'CM Relief & Jan Samvaad',
    channelMr: 'जनसंवाद व सहाय्यता',
    volume: 4320,
    resolvedPct: 99.2,
    avgTatHours: 12,
    color: '#7C3AED',
  },
];

export const CitizenGrievanceVelocityChart: React.FC = () => {
  const { language } = useDashboardStore();

  const avgResolved = useMemo(
    () => INTAKE_CHANNELS.reduce((acc, c) => acc + c.resolvedPct, 0) / INTAKE_CHANNELS.length,
    []
  );

  const chartOption = useMemo(() => {
    const categories = INTAKE_CHANNELS.map((d) =>
      language === 'mr' ? d.channelMr : d.channelEn
    ).reverse();
    const resolvedData = INTAKE_CHANNELS.map((d) => d.resolvedPct).reverse();
    const tatData = INTAKE_CHANNELS.map((d) => d.avgTatHours).reverse();
    const colors = INTAKE_CHANNELS.map((d) => d.color).reverse();

    return {
      tooltip: {
        ...DEFAULT_CHART_TOOLTIP,
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: Array<{ name: string; value: number; dataIndex: number }>) => {
          const item = params[0];
          const tat = tatData[item.dataIndex];
          return `<div style="padding:2px 4px;">
            <div style="font-weight:bold; margin-bottom:2px;">${item.name}</div>
            <div style="color:#20A765;">Resolution Rate: <strong>${item.value}%</strong></div>
            <div style="color:#CBD5E1; font-size:10px;">Avg Response TAT: <strong>${tat} hrs</strong></div>
          </div>`;
        },
      },
      grid: { left: '2%', right: '14%', top: '6%', bottom: '3%', containLabel: true },
      xAxis: {
        type: 'value',
        min: 90,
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
          name: 'Resolution Rate',
          type: 'bar',
          data: resolvedData,
          barWidth: 10,
          itemStyle: {
            borderRadius: [0, 4, 4, 0],
            color: (params: { dataIndex: number }) => colors[params.dataIndex],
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
      title={language === 'mr' ? 'नागरी तक्रार निवारण व चॅनेल वेग' : 'Citizen Grievance & Intake Velocity'}
      indicatorColorClass="bg-emerald-600"
      badge={<><SampleDataBadge />
        <span className="text-[10px] font-mono font-semibold px-2 py-0.5 rounded bg-emerald-50 text-emerald-800 border border-emerald-200">
          {formatPercent(avgResolved, 1)} Avg
        </span>
      </>}
      option={chartOption}
      renderer="svg"
      heightClass="h-44"
      footer={
        <div className="flex items-center justify-between gap-2 text-[10px] text-[var(--text-secondary)] font-medium flex-wrap">
          <span>
            {language === 'mr'
              ? 'विहित वेळेत निवारण उद्दिष्ट: ९५%'
              : 'Target Mandate: ≥95% within SLA'}
          </span>
          <span className="text-[var(--text-primary)] font-bold font-mono">
            {formatNumber(53740)} / {formatNumber(55180)} Closed
          </span>
        </div>
      }
    />
  );
};

export default CitizenGrievanceVelocityChart;
