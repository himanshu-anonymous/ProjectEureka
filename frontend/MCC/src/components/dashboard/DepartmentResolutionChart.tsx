'use client';

import React, { useMemo } from 'react';
import { SourceNote } from '@/components/shared/SourceNote';
import { ChartContainer } from '@/components/ui/ChartContainer';
import { usePublicRecords } from '@/hooks/usePublicRecords';
import { periodOf } from '@/lib/publicRecords';
import { useDashboardStore } from '@/stores/dashboardStore';

const SHOWN = 10;
const count = (value: number) => value.toLocaleString('en-IN');

/** Pending citizen complaints by department, from the state grievance portal. */
export const DepartmentResolutionChart: React.FC = () => {
  const { language } = useDashboardStore();
  const { records, status } = usePublicRecords();
  const departments = records?.departments;

  const option = useMemo(() => {
    const rows = [...(departments?.rows ?? [])].sort((a, b) => b.pending - a.pending).slice(0, SHOWN).reverse();
    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: ([{ dataIndex }]: Array<{ dataIndex: number }>) => {
          const row = rows[dataIndex];
          return `<strong>${row.department}</strong><br/>${language === 'mr' ? 'प्रलंबित' : 'Pending'}: ${count(row.pending)}<br/>${language === 'mr' ? 'निकाली' : 'Resolved'}: ${count(row.resolved)}`;
        },
      },
      grid: { left: 4, right: 56, top: 4, bottom: 4, containLabel: true },
      xAxis: { type: 'value', show: false },
      yAxis: {
        type: 'category',
        data: rows.map((row) => row.department),
        axisTick: { show: false },
        axisLine: { lineStyle: { color: '#CBD5E1' } },
        axisLabel: { color: '#1E293B', fontSize: 11, width: 170, overflow: 'truncate' },
      },
      series: [{
        type: 'bar',
        data: rows.map((row) => row.pending),
        barWidth: 12,
        itemStyle: { color: '#D97706', borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: 'right', color: '#1E293B', fontSize: 11, formatter: ({ value }: { value: number }) => count(value) },
      }],
    };
  }, [departments, language]);

  return (
    <ChartContainer
      className="shrink-0"
      title={language === 'mr' ? 'विभागनिहाय प्रलंबित तक्रारी (राज्य)' : 'Pending complaints by department (state)'}
      indicatorColorClass="bg-amber-600"
      option={option}
      heightClass="h-72"
      loading={!departments && status !== 'unavailable'}
      error={!departments && status === 'unavailable' ? (language === 'mr' ? 'तक्रारींची आकडेवारी उपलब्ध नाही.' : 'Grievance figures are unavailable.') : null}
      footer={departments && (
        <div className="space-y-1">
          <p className="text-xs text-slate-800">
            {language === 'mr'
              ? `एकूण ${count(departments.total.total)} तक्रारी: ${count(departments.total.resolved)} निकाली, ${count(departments.total.pending)} प्रलंबित`
              : `${count(departments.total.total)} complaints in all: ${count(departments.total.resolved)} resolved, ${count(departments.total.pending)} pending`}
          </p>
          <SourceNote source={departments.source} url={departments.source_url} period={periodOf(departments, language)} collected={departments.collected} language={language} />
        </div>
      )}
    />
  );
};

export default DepartmentResolutionChart;
