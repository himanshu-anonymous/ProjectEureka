'use client';

import React, { useMemo } from 'react';
import { EmptyFeed } from '@/components/shared/EmptyFeed';
import { ChartContainer, DEFAULT_CHART_TOOLTIP } from '@/components/ui/ChartContainer';
import { useDashboardStore } from '@/stores/dashboardStore';
import { useActivity } from '@/hooks/useActivity';
import { districtId } from '@/lib/activity';
import { formatPercent } from '@/utils/formatters';

export const SentimentAssessmentChart: React.FC = () => {
  const { selectedDistrictId, language } = useDashboardStore();
  const { activity, status } = useActivity();

  const sentimentStats = useMemo(() => {
    const row = selectedDistrictId && selectedDistrictId !== 'all'
      ? activity?.districts.find((district) => districtId(district.name) === districtId(selectedDistrictId))
      : undefined;
    const counts = row
      ? { positive: row.positive, critical: row.negative, total: row.news }
      : { positive: activity?.tone.positive ?? 0, critical: activity?.tone.negative ?? 0, total: activity?.news ?? 0 };
    const share = (count: number) => (counts.total ? Math.round((count / counts.total) * 100) : 0);
    const positive = share(counts.positive);
    const critical = share(counts.critical);

    return { positive, neutral: Math.max(0, 100 - positive - critical), critical, total: counts.total };
  }, [activity, selectedDistrictId]);

  const sentimentOption = useMemo(
    () => ({
      animation: false,
      tooltip: {
        ...DEFAULT_CHART_TOOLTIP,
        trigger: 'item',
        formatter: '{b}: <strong>{d}%</strong>',
      },
      legend: { show: false },
      series: [
        {
          name: 'Sentiment Assessment',
          type: 'pie',
          radius: ['48%', '76%'],
          center: ['50%', '50%'],
          avoidLabelOverlap: false,
          label: {
            show: true,
            position: 'center',
            formatter: `${sentimentStats.positive}%\n${language === 'mr' ? 'सकारात्मक' : 'POSITIVE'}`,
            fontSize: 11,
            fontWeight: 'bold',
            color: '#0F172A',
            lineHeight: 14,
          },
          emphasis: { scale: false },
          data: [
            {
              value: sentimentStats.positive,
              name: language === 'mr' ? 'सकारात्मक सूर' : 'Positive',
              itemStyle: { color: '#20A765' },
            },
            {
              value: sentimentStats.neutral,
              name: language === 'mr' ? 'तटस्थ / सामान्य' : 'Neutral',
              itemStyle: { color: '#0284C7' },
            },
            {
              value: sentimentStats.critical,
              name: language === 'mr' ? 'नकारात्मक' : 'Negative',
              itemStyle: { color: '#E94B4B' },
            },
          ],
        },
      ],
    }),
    [sentimentStats, language]
  );

  const breakdownItems = [
    {
      label: language === 'mr' ? 'सकारात्मक' : 'Positive',
      value: sentimentStats.positive,
      dotClass: 'bg-[var(--chart-positive)]',
      barClass: 'bg-[var(--chart-positive)]',
      cardClass: 'bg-emerald-50/70 border-emerald-200',
      trackClass: 'bg-emerald-200/70',
      textClass: 'text-emerald-900',
    },
    {
      label: language === 'mr' ? 'तटस्थ' : 'Neutral',
      value: sentimentStats.neutral,
      dotClass: 'bg-[var(--chart-neutral)]',
      barClass: 'bg-[var(--chart-neutral)]',
      cardClass: 'bg-blue-50/70 border-blue-200',
      trackClass: 'bg-blue-200/70',
      textClass: 'text-blue-900',
    },
    {
      label: language === 'mr' ? 'नकारात्मक' : 'Negative',
      value: sentimentStats.critical,
      dotClass: 'bg-[var(--chart-critical)]',
      barClass: 'bg-[var(--chart-critical)]',
      cardClass: 'bg-rose-50/70 border-rose-200',
      trackClass: 'bg-rose-200/70',
      textClass: 'text-rose-900',
    },
  ];

  return (
    <div className="bg-[var(--bg-surface)] p-2.5 flex flex-col justify-between h-full flex-1 min-h-0 overflow-hidden">
      <div className="flex items-center justify-between pb-1.5 mb-1 border-b border-[var(--border-subtle)] shrink-0 gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          <span className="w-2 h-2 rounded-full bg-[var(--chart-positive)] shrink-0" aria-hidden="true" />
          <h4 className="text-xs font-bold text-[var(--text-primary)] tracking-tight leading-none truncate">
            {language === 'mr' ? 'बातम्यांचा सूर' : 'Tone of the news'}
          </h4>
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <span className="text-[10px] font-mono text-emerald-800 bg-emerald-50 border border-emerald-200 px-1.5 py-0.5 rounded font-bold leading-none whitespace-nowrap">
            {language === 'mr' ? `३० दिवस · ${sentimentStats.total} बातम्या` : `30 days · ${sentimentStats.total} headlines`}
          </span>
        </div>
      </div>

      {sentimentStats.total === 0 ? (
        status !== 'loading' && status !== 'idle' && <EmptyFeed source={status === 'unavailable' ? 'unavailable' : 'live_backend'} />
      ) : (
      <div className="flex-1 min-h-[110px] grid grid-cols-1 sm:grid-cols-2 items-center gap-2 overflow-hidden">
        <ChartContainer
          option={sentimentOption}
          renderer="svg"
          heightClass="h-full min-h-[108px] max-h-[155px]"
          ariaLabel="Sentiment assessment donut chart"
          className="border-0 shadow-none p-0 bg-transparent h-full"
        />

        <div className="w-full flex flex-col justify-center gap-1.5 shrink-0 text-xs min-w-0">
          {breakdownItems.map((item) => (
            <div
              key={item.label}
              className={`p-1.5 rounded-[var(--radius-md)] border flex flex-col gap-0.5 ${item.cardClass}`}
            >
              <div className="flex items-center justify-between gap-1">
                <div className="flex items-center gap-1 min-w-0">
                  <span className={`w-1.5 h-1.5 rounded-full shrink-0 ${item.dotClass}`} aria-hidden="true" />
                  <span className="text-[10px] font-bold text-[var(--text-primary)] truncate">
                    {item.label}
                  </span>
                </div>
                <span className={`text-[11px] font-mono font-bold shrink-0 ${item.textClass}`}>
                  {formatPercent(item.value, 0)}
                </span>
              </div>
              <div className={`w-full h-1 rounded-full overflow-hidden ${item.trackClass}`}>
                <div
                  className={`h-full rounded-full transition-all duration-500 ${item.barClass}`}
                  style={{ width: `${item.value}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      </div>
      )}
    </div>
  );
};

export default SentimentAssessmentChart;
