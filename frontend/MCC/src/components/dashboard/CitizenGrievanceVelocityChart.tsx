'use client';

import React, { useMemo } from 'react';
import { SourceNote } from '@/components/shared/SourceNote';
import { ChartContainer } from '@/components/ui/ChartContainer';
import { usePublicRecords } from '@/hooks/usePublicRecords';
import { districtOfCode } from '@/lib/activity';
import { codeOfDistrict, pendingByDistrict, periodOf, type GrievanceOffice } from '@/lib/publicRecords';
import { useDashboardStore } from '@/stores/dashboardStore';

const SHOWN = 10;
const OFFICES: Record<GrievanceOffice, { en: string; mr: string }> = {
  collector: { en: 'Collector', mr: 'जिल्हाधिकारी' },
  zilla_parishad: { en: 'Zilla Parishad', mr: 'जिल्हा परिषद' },
  police: { en: 'Police', mr: 'पोलीस' },
};
const count = (value: number) => value.toLocaleString('en-IN');

/** Complaints pending in the chosen district by office, or the ten districts with the most pending. */
export const CitizenGrievanceVelocityChart: React.FC = () => {
  const { language, selectedDistrictId } = useDashboardStore();
  const { records, status } = usePublicRecords();
  const figures = records?.district_grievances;
  const district = districtOfCode(codeOfDistrict(selectedDistrictId) ?? null);

  const bars = useMemo(() => {
    const rows = figures?.rows ?? [];
    if (district) {
      return rows.filter((row) => row.district_code === district.code).map((row) => ({ ...row, name: OFFICES[row.office][language === 'mr' ? 'mr' : 'en'] })).reverse();
    }
    return pendingByDistrict(rows).slice(0, SHOWN).reverse().map((row) => {
      const place = districtOfCode(row.district_code);
      return { ...row, name: (language === 'mr' ? place?.nameMr : place?.name) ?? row.district_code };
    });
  }, [figures, district, language]);

  const option = useMemo(() => ({
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: ([{ dataIndex }]: Array<{ dataIndex: number }>) => {
        const bar = bars[dataIndex];
        return `<strong>${bar.name}</strong><br/>${language === 'mr' ? 'प्रलंबित' : 'Pending'}: ${count(bar.pending)} / ${count(bar.total)}`;
      },
    },
    grid: { left: 4, right: 72, top: 4, bottom: 4, containLabel: true },
    xAxis: { type: 'value', show: false },
    yAxis: {
      type: 'category',
      data: bars.map((bar) => bar.name),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: '#CBD5E1' } },
      axisLabel: { color: '#1E293B', fontSize: 11 },
    },
    series: [{
      type: 'bar',
      data: bars.map((bar) => bar.pending),
      barMaxWidth: 14,
      itemStyle: { color: '#2563EB', borderRadius: [0, 4, 4, 0] },
      label: { show: true, position: 'right', color: '#1E293B', fontSize: 11, formatter: ({ value }: { value: number }) => count(value) },
    }],
  }), [bars, language]);

  const place = district && (language === 'mr' ? district.nameMr : district.name);
  return (
    <ChartContainer
      className="shrink-0"
      title={
        place
          ? (language === 'mr' ? `${place}: प्रलंबित तक्रारी` : `Pending complaints: ${place}`)
          : (language === 'mr' ? 'सर्वाधिक प्रलंबित तक्रारींचे जिल्हे' : 'Districts with the most pending complaints')
      }
      badge={figures && <span className="text-[11px] font-semibold text-slate-700">{periodOf(figures, language)}</span>}
      indicatorColorClass="bg-blue-600"
      option={option}
      renderer="svg"
      heightClass={district ? 'h-28' : 'h-56'}
      loading={!figures && status !== 'unavailable'}
      error={!figures && status === 'unavailable' ? (language === 'mr' ? 'तक्रारींची आकडेवारी उपलब्ध नाही.' : 'Grievance figures are unavailable.') : null}
      empty={Boolean(figures) && !bars.length}
      emptyTitle={language === 'mr' ? 'या जिल्ह्याची आकडेवारी प्रकाशित नाही' : 'No figures are published for this district'}
      footer={figures && <SourceNote source={figures.source} url={figures.source_url} period={periodOf(figures, language)} collected={figures.collected} language={language} />}
    />
  );
};

export default CitizenGrievanceVelocityChart;
