'use client';

import React, { useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { axisMax as scoreAxisMax, labelsFor, toCsv } from '@/lib/copilotCharts';
import { useDashboardStore } from '@/stores/dashboardStore';

const ReactECharts = dynamic(() => import('echarts-for-react'), { ssr: false });

function parseSeriesValues(values: string | number[]): number[] {
  if (Array.isArray(values)) return values.map((v) => Number(v) || 0);
  if (typeof values === 'string') {
    try {
      const parsed = JSON.parse(values);
      if (Array.isArray(parsed)) return parsed.map((v) => Number(v) || 0);
    } catch {
      return values.split(',').map((v) => Number(v.trim()) || 0);
    }
  }
  return [];
}

function parseCategoryLabels(categories: string | string[]): string[] {
  if (Array.isArray(categories)) return categories.map(String);
  if (typeof categories === 'string') {
    try {
      const parsed = JSON.parse(categories);
      if (Array.isArray(parsed)) return parsed.map(String);
    } catch {
      return categories.split(',').map((c) => c.trim()).filter(Boolean);
    }
  }
  return [];
}

function normalizeChartData(
  xKey: string,
  yKey: string,
  categories?: string | string[],
  values?: string | number[],
  series?: Array<{ name: string; data: number[] }>,
  data?: string | Array<Record<string, any>>
): { rows: Array<Record<string, any>>; xCol: string; yCol: string } {
  let rawRows: Array<Record<string, any>> = [];
  if (categories && values) {
    const catList = parseCategoryLabels(categories);
    const valList = parseSeriesValues(values);
    rawRows = catList.map((cat, i) => ({
      [xKey]: cat,
      [yKey]: valList[i] ?? 0,
    }));
  } else if (categories && series && series.length > 0) {
    const catList = parseCategoryLabels(categories);
    const s0 = series[0];
    rawRows = catList.map((cat, i) => ({
      [xKey]: cat,
      [yKey]: s0.data?.[i] ?? 0,
      seriesName: s0.name,
    }));
  } else if (Array.isArray(data)) {
    rawRows = data;
  } else if (typeof data === 'string') {
    try {
      const parsed = JSON.parse(data);
      if (Array.isArray(parsed)) rawRows = parsed;
    } catch {
      rawRows = [];
    }
  }

  if (rawRows.length === 0) {
    return { rows: [], xCol: xKey, yCol: yKey };
  }

  const sample = rawRows[0] || {};
  const xFallbacks = [xKey, 'district', 'division', 'pillar', 'day', 'date', 'name', 'label', 'category', 'source', 'urgency'];
  const yFallbacks = [yKey, 'score', 'value', 'val', 'count', 'composite_index', 'avg_score', 'districts'];
  const resolvedX = sample[xKey] !== undefined ? xKey : (xFallbacks.find((k) => sample[k] !== undefined) || Object.keys(sample)[0] || xKey);
  const resolvedY = sample[yKey] !== undefined ? yKey : (yFallbacks.find((k) => sample[k] !== undefined && typeof sample[k] !== 'object') || Object.keys(sample)[1] || yKey);

  return { rows: rawRows, xCol: resolvedX, yCol: resolvedY };
}

export interface ComponentProps {
  [key: string]: any;
}

// 1. Stack Component
export const Stack: React.FC<{
  direction?: 'vertical' | 'horizontal';
  children: React.ReactNode;
  className?: string;
}> = ({ direction = 'vertical', children, className = '' }) => {
  return (
    <div
      className={`flex ${
        direction === 'horizontal' ? 'flex-row gap-3 flex-wrap' : 'flex-col gap-3'
      } ${className}`}
    >
      {children}
    </div>
  );
};

// 2. KpiCard Component with "Explain this number"
export const KpiCard: React.FC<{
  title: string;
  value: string | number;
  unit?: string;
  delta?: number;
  status?: 'positive' | 'negative' | 'neutral' | 'critical';
  caption?: string;
  onExplain?: () => void;
}> = ({ title, value, unit, delta, status = 'neutral', caption, onExplain }) => {
  const statusStyles = {
    positive: 'border-emerald-200 bg-emerald-50/50 text-emerald-900',
    negative: 'border-rose-200 bg-rose-50/50 text-rose-900',
    critical: 'border-red-300 bg-red-100/60 text-red-950 font-bold',
    neutral: 'border-slate-200 bg-white text-slate-800',
  }[status];

  return (
    <div className={`p-4 rounded-xl border shadow-sm transition-all flex flex-col justify-between ${statusStyles}`}>
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold text-slate-600 uppercase tracking-wider">{title}</span>
        {onExplain && (
          <button
            onClick={onExplain}
            title="Explain this number"
            className="text-slate-400 hover:text-amber-600 p-1 rounded transition-colors text-xs flex items-center gap-0.5"
            aria-label={`Explain value for ${title}`}
          >
            <MaterialIcon name="description" size="xs" />
          </button>
        )}
      </div>

      <div className="my-2 flex items-baseline gap-1.5">
        <span className="text-2xl font-black tracking-tight">{value}</span>
        {unit && <span className="text-xs font-medium text-slate-500">{unit}</span>}
      </div>

      <div className="flex items-center justify-between text-[11px] text-slate-500">
        {caption && <span>{caption}</span>}
        {delta !== undefined && (
          <span className={`font-semibold flex items-center gap-0.5 ${delta >= 0 ? 'text-emerald-600' : 'text-rose-600'}`}>
            <MaterialIcon name={delta >= 0 ? 'trending_up' : 'trending_down'} size="xs" />
            {delta > 0 ? `+${delta}` : delta}
          </span>
        )}
      </div>
    </div>
  );
};

// 3. DataTable Component
export const DataTable: React.FC<{
  columns: string | string[];
  rows: string | Array<Record<string, any>>;
  caption?: string;
}> = ({ columns, rows, caption }) => {
  const [showAllRows, setShowAllRows] = useState(false);
  const language = useDashboardStore((state) => state.language);
  const colList = Array.isArray(columns) ? columns : typeof columns === 'string' ? columns.split(',').map((c) => c.trim()) : [];
  let rowList: Array<Record<string, any>> = [];
  if (Array.isArray(rows)) {
    rowList = rows;
  } else if (typeof rows === 'string') {
    try {
      rowList = JSON.parse(rows);
    } catch {
      rowList = [];
    }
  }

  const MAX_INITIAL_ROWS = 8;
  const visibleRows = showAllRows || rowList.length <= MAX_INITIAL_ROWS ? rowList : rowList.slice(0, MAX_INITIAL_ROWS);

  const download = () => {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([toCsv(colList, rowList)], { type: 'text/csv;charset=utf-8' }));
    link.download = `${(caption || 'data').replace(/[\\/:*?"<>|]+/g, ' ').trim()}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  };

  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white shadow-sm my-2">
      {caption && (
        <div className="px-3.5 py-2 bg-slate-50 border-b border-slate-200 text-xs font-bold text-slate-700 flex items-center justify-between gap-2">
          <span>{caption}</span>
          {rowList.length > 0 && (
            <button
              type="button"
              onClick={download}
              className="ml-auto text-[11px] font-semibold text-amber-700 hover:text-amber-900 shrink-0 cursor-pointer"
            >
              {labelsFor(language).download}
            </button>
          )}
          {rowList.length > MAX_INITIAL_ROWS && (
            <button
              type="button"
              onClick={() => setShowAllRows(!showAllRows)}
              className="text-[11px] font-semibold text-amber-700 hover:text-amber-900 shrink-0 cursor-pointer"
            >
              {showAllRows ? `Show top ${MAX_INITIAL_ROWS}` : `Show all ${rowList.length} rows`}
            </button>
          )}
        </div>
      )}
      <table className="min-w-full divide-y divide-slate-200 text-left text-[11px]">
        <thead className="bg-slate-100/75 text-slate-700 font-semibold uppercase tracking-wider">
          <tr>
            {colList.map((col, idx) => (
              <th key={idx} scope="col" className="px-2.5 py-2 whitespace-normal break-words">
                {col}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 font-medium text-slate-700">
          {visibleRows.map((row, rIdx) => (
            <tr key={rIdx} className={rIdx % 2 === 0 ? 'bg-white' : 'bg-slate-50/50 hover:bg-slate-50'}>
              {colList.map((col, cIdx) => (
                <td key={cIdx} className="px-2.5 py-2 whitespace-normal break-words">
                  {row[col] !== undefined ? String(row[col]) : row[Object.keys(row)[cIdx]] !== undefined ? String(row[Object.keys(row)[cIdx]]) : '-'}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!caption && rowList.length > MAX_INITIAL_ROWS && (
        <div className="px-3 py-1.5 bg-slate-50 border-t border-slate-100 text-right">
          <button
            type="button"
            onClick={() => setShowAllRows(!showAllRows)}
            className="text-[11px] font-semibold text-amber-700 hover:text-amber-900 cursor-pointer"
          >
            {showAllRows ? `Show top ${MAX_INITIAL_ROWS}` : `Show all ${rowList.length} rows`}
          </button>
        </div>
      )}
    </div>
  );
};

// 4. BarChart Component with ECharts visualization & "View as Table" toggle
export const BarChart: React.FC<{
  title: string;
  xKey?: string;
  yKey?: string;
  categories?: string | string[];
  values?: string | number[];
  series?: Array<{ name: string; data: number[] }>;
  data?: string | Array<Record<string, any>>;
  children?: React.ReactNode;
  onExplain?: () => void;
}> = ({ title, xKey = 'x', yKey = 'y', categories, values, series, data, children, onExplain }) => {
  const [viewAsTable, setViewAsTable] = useState(false);

  const { rows: chartData, xCol, yCol } = normalizeChartData(xKey, yKey, categories, values, series, data);

  const chartOption = useMemo(() => {
    const labels = chartData.map((d) => String(d[xCol] || ''));
    const vals = chartData.map((d) => Number(d[yCol]) || 0);
    const isHorizontal = chartData.length > 6;
    const axisMax = scoreAxisMax(vals, yCol);

    if (isHorizontal) {
      return {
        grid: { top: 10, right: 36, bottom: 20, left: 10, containLabel: true },
        tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
        xAxis: {
          type: 'value',
          min: 0,
          max: axisMax,
          splitLine: { lineStyle: { color: '#f1f5f9', type: 'dashed' } },
          axisLabel: { color: '#64748b', fontSize: 10 },
        },
        yAxis: {
          type: 'category',
          inverse: true,
          data: labels,
          axisLine: { lineStyle: { color: '#e2e8f0' } },
          axisLabel: { color: '#334155', fontSize: 10, width: 110, overflow: 'truncate' },
        },
        series: [
          {
            name: yCol,
            type: 'bar',
            barMaxWidth: 14,
            data: vals,
            itemStyle: { color: '#d97706', borderRadius: [0, 4, 4, 0] },
            label: { show: true, position: 'right', fontSize: 10, fontWeight: 600, color: '#0f172a' },
          },
        ],
      };
    }

    return {
      grid: { top: 22, right: 14, bottom: 26, left: 14, containLabel: true },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      xAxis: {
        type: 'category',
        data: labels,
        axisLine: { lineStyle: { color: '#e2e8f0' } },
        axisLabel: { color: '#334155', fontSize: 10, interval: 0, width: 85, overflow: 'truncate' },
      },
      yAxis: {
        type: 'value',
        min: 0,
        max: axisMax,
        splitLine: { lineStyle: { color: '#f1f5f9', type: 'dashed' } },
        axisLabel: { color: '#64748b', fontSize: 10 },
      },
      series: [
        {
          name: yCol,
          type: 'bar',
          barMaxWidth: 36,
          data: vals,
          itemStyle: { color: '#d97706', borderRadius: [6, 6, 0, 0] },
          label: { show: true, position: 'top', fontSize: 10, fontWeight: 700, color: '#0f172a' },
        },
      ],
    };
  }, [chartData, xCol, yCol]);

  const chartHeight = chartData.length > 6 ? Math.min(400, Math.max(220, chartData.length * 24)) : 210;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
      <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-3">
        <div className="flex items-center gap-2">
          <MaterialIcon name="bar_chart" size="sm" className="text-amber-600" />
          <h4 className="text-xs font-bold text-slate-800">{title}</h4>
        </div>
        <div className="flex items-center gap-2">
          {onExplain && (
            <button
              onClick={onExplain}
              className="text-xs text-slate-500 hover:text-amber-600 flex items-center gap-1 border rounded px-2 py-0.5"
            >
              <MaterialIcon name="description" size="xs" /> Explain
            </button>
          )}
          <button
            onClick={() => setViewAsTable(!viewAsTable)}
            className="text-xs font-semibold px-2.5 py-1 rounded-md border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors flex items-center gap-1"
          >
            <MaterialIcon name={viewAsTable ? 'bar_chart' : 'checklist'} size="xs" />
            {viewAsTable ? 'View Chart' : 'View as Table'}
          </button>
        </div>
      </div>

      {viewAsTable ? (
        <DataTable
          columns={[xCol, yCol]}
          rows={chartData}
          caption={`${title} (Table View)`}
        />
      ) : chartData.length === 0 ? (
        <div className="py-4 text-center text-xs text-slate-400 italic">No chart series data available.</div>
      ) : (
        <div className="w-full">
          <ReactECharts option={chartOption} style={{ height: `${chartHeight}px`, width: '100%' }} opts={{ renderer: 'svg' }} />
        </div>
      )}

      {children && <div className="mt-2 text-xs text-slate-600 border-t border-slate-50 pt-2">{children}</div>}
    </div>
  );
};

// 5. LineChart Component with ECharts visualization & "View as Table" toggle
export const LineChart: React.FC<{
  title: string;
  xKey?: string;
  yKey?: string;
  categories?: string | string[];
  values?: string | number[];
  series?: Array<{ name: string; data: number[] }>;
  seriesKeys?: string[] | null;
  data?: string | Array<Record<string, any>>;
  children?: React.ReactNode;
  onExplain?: () => void;
}> = ({ title, xKey = 'day', yKey = 'value', categories, values, series, seriesKeys, data, children, onExplain }) => {
  const [viewAsTable, setViewAsTable] = useState(false);

  const { rows: chartData, xCol, yCol } = normalizeChartData(xKey, yKey, categories, values, series, data);

  const chartOption = useMemo(() => {
    const labels = chartData.map((d) => String(d[xCol] || ''));
    const vals = chartData.map((d) => Number(d[yCol]) || 0);
    const rawMin = vals.length > 0 ? Math.min(...vals) : 0;
    const rawMax = vals.length > 0 ? Math.max(...vals) : 100;
    const minVal = rawMin > 30 && rawMax - rawMin < 30 ? Math.max(0, Math.floor(rawMin - 3)) : Math.min(0, rawMin);
    const isScore = scoreAxisMax(vals, yCol) !== undefined;
    const maxVal = rawMax > 30 && rawMax - rawMin < 30 ? Math.min(100, Math.ceil(rawMax + 2)) : Math.max(10, rawMax);

    if (seriesKeys && seriesKeys.length > 1) {
      return {
        color: ['#2563eb', '#d97706', '#059669', '#7c3aed', '#db2777'],
        grid: { top: 32, right: 28, bottom: 26, left: 12, containLabel: true },
        legend: { top: 0, textStyle: { fontSize: 10, color: '#334155' } },
        tooltip: { trigger: 'axis' },
        xAxis: { type: 'category', boundaryGap: false, data: labels, axisLabel: { color: '#64748b', fontSize: 10 } },
        yAxis: { type: 'value', minInterval: 1, axisLabel: { color: '#64748b', fontSize: 10 } },
        series: seriesKeys.map((key) => ({
          name: key,
          type: 'line',
          symbolSize: 6,
          data: chartData.map((row) => Number(row[key]) || 0),
        })),
      };
    }

    return {
      grid: { top: 20, right: 28, bottom: 26, left: 12, containLabel: true },
      tooltip: { trigger: 'axis' },
      xAxis: {
        type: 'category',
        boundaryGap: false,
        data: labels,
        axisLine: { lineStyle: { color: '#e2e8f0' } },
        axisLabel: { color: '#64748b', fontSize: 10 },
      },
      yAxis: {
        type: 'value',
        min: isScore ? minVal : Math.min(0, rawMin),
        max: isScore ? maxVal : undefined,
        splitLine: { lineStyle: { color: '#f1f5f9', type: 'dashed' } },
        axisLabel: { color: '#64748b', fontSize: 10 },
      },
      series: [
        {
          name: yCol,
          type: 'line',
          smooth: true,
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: { width: 2.5, color: '#2563eb' },
          itemStyle: { color: '#2563eb', borderColor: '#ffffff', borderWidth: 1.5 },
          areaStyle: {
            color: {
              type: 'linear',
              x: 0,
              y: 0,
              x2: 0,
              y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(59, 130, 246, 0.25)' },
                { offset: 1, color: 'rgba(59, 130, 246, 0.02)' },
              ],
            },
          },
          data: vals,
        },
      ],
    };
  }, [chartData, xCol, yCol, seriesKeys]);

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
      <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-3">
        <div className="flex items-center gap-2">
          <MaterialIcon name="trending_up" size="sm" className="text-blue-600" />
          <h4 className="text-xs font-bold text-slate-800">{title}</h4>
        </div>
        <div className="flex items-center gap-2">
          {onExplain && (
            <button
              onClick={onExplain}
              className="text-xs text-slate-500 hover:text-blue-600 flex items-center gap-1 border rounded px-2 py-0.5"
            >
              <MaterialIcon name="description" size="xs" /> Explain
            </button>
          )}
          <button
            onClick={() => setViewAsTable(!viewAsTable)}
            className="text-xs font-semibold px-2.5 py-1 rounded-md border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors flex items-center gap-1"
          >
            <MaterialIcon name={viewAsTable ? 'trending_up' : 'checklist'} size="xs" />
            {viewAsTable ? 'View Trend Line' : 'View as Table'}
          </button>
        </div>
      </div>

      {viewAsTable ? (
        <DataTable columns={[xCol, ...(seriesKeys?.length ? seriesKeys : [yCol])]} rows={chartData} caption={title} />
      ) : chartData.length === 0 ? (
        <div className="py-4 text-center text-xs text-slate-400 italic">No trend points available.</div>
      ) : (
        <div className="w-full">
          <ReactECharts option={chartOption} style={{ height: '210px', width: '100%' }} opts={{ renderer: 'svg' }} />
        </div>
      )}

      {children && <div className="mt-2 text-xs text-slate-600 border-t border-slate-50 pt-2">{children}</div>}
    </div>
  );
};

// 5b. PieChart & DonutChart Component with "View as Table" toggle
export const PieChart: React.FC<{
  title: string;
  categories?: string | string[];
  values?: string | number[];
  variant?: 'pie' | 'donut';
  data?: string | Array<Record<string, any>>;
  xKey?: string;
  yKey?: string;
  children?: React.ReactNode;
  onExplain?: () => void;
}> = ({
  title,
  categories,
  values,
  variant = 'donut',
  data,
  xKey = 'name',
  yKey = 'value',
  children,
  onExplain,
}) => {
  const [viewAsTable, setViewAsTable] = useState(false);

  const SLICE_COLORS = [
    '#f59e0b',
    '#3b82f6',
    '#10b981',
    '#8b5cf6',
    '#ec4899',
    '#06b6d4',
    '#f97316',
    '#64748b',
  ];

  let parsedItems: Array<{ label: string; value: number; color: string }> = [];

  if (categories && values) {
    const catList = parseCategoryLabels(categories);
    const valList = parseSeriesValues(values);

    parsedItems = catList.map((cat, i) => ({
      label: cat,
      value: valList[i] ?? 0,
      color: SLICE_COLORS[i % SLICE_COLORS.length],
    }));
  } else if (Array.isArray(data)) {
    parsedItems = data.map((d, i) => {
      const label = String(d[xKey] ?? d.name ?? d.label ?? d.category ?? `Item ${i + 1}`);
      const val = Number(d[yKey] ?? d.value ?? d.val ?? d.count ?? 0);
      return {
        label,
        value: val,
        color: d.fill || d.color || SLICE_COLORS[i % SLICE_COLORS.length],
      };
    });
  } else if (typeof data === 'string') {
    try {
      const arr = JSON.parse(data);
      if (Array.isArray(arr)) {
        parsedItems = arr.map((d, i) => {
          const label = String(d[xKey] ?? d.name ?? d.label ?? d.category ?? `Item ${i + 1}`);
          const val = Number(d[yKey] ?? d.value ?? d.val ?? d.count ?? 0);
          return {
            label,
            value: val,
            color: d.fill || d.color || SLICE_COLORS[i % SLICE_COLORS.length],
          };
        });
      }
    } catch {
      parsedItems = [];
    }
  }

  if (parsedItems.length === 0) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
        <div className="text-xs font-bold text-slate-800 border-b border-slate-100 pb-2 mb-2">{title}</div>
        <div className="py-4 text-center text-xs text-slate-400 italic">No distribution slices available.</div>
      </div>
    );
  }

  const total = parsedItems.reduce((acc, item) => acc + (item.value || 0), 0);
  const slices = parsedItems.map((item, idx) => {
    const fraction = total > 0 ? item.value / total : 0;
    const percentage = total > 0 ? Math.round(fraction * 100) : 0;
    return { ...item, percentage, idx };
  });

  const pieOption = {
    tooltip: { trigger: 'item', formatter: '{b}: {c} ({d}%)' },
    legend: {
      bottom: 0,
      left: 'center',
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { fontSize: 10, color: '#334155' },
    },
    series: [
      {
        name: title,
        type: 'pie',
        radius: variant === 'donut' ? ['44%', '72%'] : '70%',
        center: ['50%', '43%'],
        itemStyle: { borderRadius: 4, borderColor: '#ffffff', borderWidth: 2 },
        label: { show: false },
        data: parsedItems.map((it) => ({
          name: it.label,
          value: it.value,
          itemStyle: { color: it.color },
        })),
      },
    ],
  };

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
      <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-3">
        <div className="flex items-center gap-2">
          <svg className="w-4 h-4 text-amber-600 fill-current" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 2.07c3.61.45 6.48 3.33 6.93 6.93H13V4.07zM4 12c0-4.07 3.06-7.44 7-7.93v15.87c-3.94-.5-7-3.87-7-7.94zm9 7.93V13h6.93c-.45 3.61-3.32 6.48-6.93 6.93z" />
          </svg>
          <h4 className="text-xs font-bold text-slate-800">{title}</h4>
        </div>
        <div className="flex items-center gap-2">
          {onExplain && (
            <button
              onClick={onExplain}
              className="text-xs text-slate-500 hover:text-amber-600 flex items-center gap-1 border rounded px-2 py-0.5"
            >
              <MaterialIcon name="description" size="xs" /> Explain
            </button>
          )}
          <button
            onClick={() => setViewAsTable(!viewAsTable)}
            className="text-xs font-semibold px-2.5 py-1 rounded-md border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors flex items-center gap-1"
          >
            <MaterialIcon name={viewAsTable ? 'bar_chart' : 'checklist'} size="xs" />
            {viewAsTable ? 'View Chart' : 'View as Table'}
          </button>
        </div>
      </div>

      {viewAsTable ? (
        <DataTable
          columns={['Category', 'Value', 'Share (%)']}
          rows={slices.map((s) => ({
            Category: s.label,
            Value: s.value,
            'Share (%)': `${s.percentage}%`,
          }))}
          caption={`${title} (Distribution Table)`}
        />
      ) : (
        <div className="w-full">
          <ReactECharts option={pieOption} style={{ height: '245px', width: '100%' }} opts={{ renderer: 'svg' }} />
        </div>
      )}

      {children && <div className="mt-2 text-xs text-slate-600 border-t border-slate-50 pt-2">{children}</div>}
    </div>
  );
};

// 6. GraphView Component (Capped at 200 nodes) with Interactive SVG Network & "View as Table"
export const GraphView: React.FC<{
  title: string;
  nodes?: string | Array<Record<string, any>>;
  edges?: string | Array<Record<string, any>>;
  children?: React.ReactNode;
}> = ({ title, nodes, edges, children }) => {
  const [viewAsTable, setViewAsTable] = useState(false);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);

  let nodeList: Array<Record<string, any>> = [];
  if (Array.isArray(nodes)) nodeList = nodes.slice(0, 200);
  else if (typeof nodes === 'string') {
    try {
      nodeList = JSON.parse(nodes).slice(0, 200);
    } catch {
      nodeList = [];
    }
  }

  let edgeList: Array<Record<string, any>> = [];
  if (Array.isArray(edges)) edgeList = edges.slice(0, 300);
  else if (typeof edges === 'string') {
    try {
      edgeList = JSON.parse(edges).slice(0, 300);
    } catch {
      edgeList = [];
    }
  }

  const visibleNodes = nodeList.slice(0, 24);
  const width = 380;
  const height = 220;
  const cx = width / 2;
  const cy = height / 2;

  const targetNode = visibleNodes.find((n) => n.type === 'target') || visibleNodes[0];
  const hop1Nodes = visibleNodes.filter((n) => n !== targetNode && n.type !== 'neighbor_2');
  const hop2Nodes = visibleNodes.filter((n) => n !== targetNode && n.type === 'neighbor_2');

  const positions: Record<string, { x: number; y: number; label: string; type: string }> = {};
  if (targetNode) {
    const tId = String(targetNode.id);
    positions[tId] = { x: cx, y: cy, label: String(targetNode.label || tId), type: String(targetNode.type || 'target') };
  }
  hop1Nodes.forEach((n, idx) => {
    const angle = (idx / Math.max(1, hop1Nodes.length)) * 2 * Math.PI - Math.PI / 2;
    const r = hop2Nodes.length > 0 ? 64 : 78;
    const id = String(n.id);
    positions[id] = {
      x: cx + r * Math.cos(angle),
      y: cy + r * Math.sin(angle),
      label: String(n.label || id),
      type: String(n.type || 'neighbor_1'),
    };
  });
  hop2Nodes.forEach((n, idx) => {
    const angle = (idx / Math.max(1, hop2Nodes.length)) * 2 * Math.PI - Math.PI / 4;
    const r = 98;
    const id = String(n.id);
    positions[id] = {
      x: cx + r * Math.cos(angle),
      y: cy + r * Math.sin(angle),
      label: String(n.label || id),
      type: 'neighbor_2',
    };
  });

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
      <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-3">
        <div className="flex items-center gap-2">
          <MaterialIcon name="alt_route" size="sm" className="text-purple-600" />
          <h4 className="text-xs font-bold text-slate-800">{title}</h4>
        </div>
        <button
          onClick={() => setViewAsTable(!viewAsTable)}
          className="text-xs font-semibold px-2.5 py-1 rounded-md border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors flex items-center gap-1"
        >
          <MaterialIcon name={viewAsTable ? 'alt_route' : 'checklist'} size="xs" />
          {viewAsTable ? 'View Network' : 'View as Table'}
        </button>
      </div>

      {viewAsTable ? (
        <DataTable
          columns={['From', 'Relation', 'To']}
          rows={edgeList.map((e) => ({
            From: e.from,
            Relation: e.relation || 'CONNECTED',
            To: e.to,
          }))}
          caption={`${title} (Edge List)`}
        />
      ) : (
        <div className="p-3 bg-slate-50/70 rounded-lg border border-slate-100 space-y-2.5">
          <div className="text-[11px] font-semibold text-slate-500 flex items-center justify-between">
            <span>Network Topology ({nodeList.length} Nodes, {edgeList.length} Links)</span>
            {nodeList.length > 24 && <span className="text-[10px] text-slate-400">Showing top 24 nodes</span>}
          </div>

          {visibleNodes.length > 0 ? (
            <svg viewBox={`0 0 ${width} ${height}`} className="w-full h-52 bg-white rounded-lg border border-slate-200/70">
              {edgeList.map((e, idx) => {
                const p1 = positions[String(e.from)];
                const p2 = positions[String(e.to)];
                if (!p1 || !p2) return null;
                const isLit = hoveredNodeId === String(e.from) || hoveredNodeId === String(e.to);
                const mx = (p1.x + p2.x) / 2;
                const my = (p1.y + p2.y) / 2;
                return (
                  <g key={idx}>
                    <line
                      x1={p1.x}
                      y1={p1.y}
                      x2={p2.x}
                      y2={p2.y}
                      stroke={isLit ? '#7c3aed' : '#cbd5e1'}
                      strokeWidth={isLit ? 2.2 : 1.4}
                      strokeDasharray={e.relation === 'RISK_SPREAD' ? '4 3' : undefined}
                    />
                    {isLit && e.relation && (
                      <text x={mx} y={my - 3} textAnchor="middle" fontSize="7.5" fill="#6d28d9" fontWeight="bold">
                        {String(e.relation)}
                      </text>
                    )}
                  </g>
                );
              })}

              {visibleNodes.map((n) => {
                const id = String(n.id);
                const pos = positions[id];
                if (!pos) return null;
                const isTarget = pos.type === 'target';
                const isHop2 = pos.type === 'neighbor_2';
                const isHovered = hoveredNodeId === id;
                const fill = isTarget ? '#f59e0b' : isHop2 ? '#3b82f6' : '#8b5cf6';
                const radius = isTarget ? 15 : isHop2 ? 10 : 12;
                return (
                  <g
                    key={id}
                    className="cursor-pointer"
                    onMouseEnter={() => setHoveredNodeId(id)}
                    onMouseLeave={() => setHoveredNodeId(null)}
                  >
                    <circle
                      cx={pos.x}
                      cy={pos.y}
                      r={isHovered ? radius + 2 : radius}
                      fill={fill}
                      stroke="#ffffff"
                      strokeWidth="2"
                    />
                    <text
                      x={pos.x}
                      y={pos.y + radius + 11}
                      textAnchor="middle"
                      fontSize="8.5"
                      fontWeight={isTarget || isHovered ? 'bold' : '600'}
                      fill="#1e293b"
                    >
                      {pos.label.length > 16 ? `${pos.label.slice(0, 14)}…` : pos.label}
                    </text>
                  </g>
                );
              })}
            </svg>
          ) : (
            <div className="py-4 text-center text-xs text-slate-400 italic">No graph nodes available.</div>
          )}

          <div className="flex flex-wrap gap-1.5">
            {nodeList.map((n, idx) => (
              <span
                key={idx}
                onMouseEnter={() => setHoveredNodeId(String(n.id))}
                onMouseLeave={() => setHoveredNodeId(null)}
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold border cursor-pointer transition-colors ${
                  hoveredNodeId === String(n.id)
                    ? 'bg-purple-200 text-purple-950 border-purple-400'
                    : n.type === 'target'
                    ? 'bg-amber-50 text-amber-900 border-amber-300'
                    : 'bg-purple-50 text-purple-900 border-purple-200'
                }`}
              >
                <span className={`w-1.5 h-1.5 rounded-full ${n.type === 'target' ? 'bg-amber-600' : 'bg-purple-600'}`} />
                {n.label || n.id}
              </span>
            ))}
          </div>
        </div>
      )}

      {children && <div className="mt-2 text-xs text-slate-600">{children}</div>}
    </div>
  );
};

// 7. Callout Component
export const Callout: React.FC<{
  type?: 'info' | 'warning' | 'success' | 'critical';
  message: string;
}> = ({ type = 'info', message }) => {
  const styles = {
    info: 'bg-blue-50 border-blue-200 text-blue-900',
    warning: 'bg-amber-50 border-amber-200 text-amber-900',
    success: 'bg-emerald-50 border-emerald-200 text-emerald-900',
    critical: 'bg-rose-50 border-rose-300 text-rose-950 font-medium',
  }[type];

  const iconName: any = {
    info: 'description',
    warning: 'warning',
    success: 'check_circle',
    critical: 'error',
  }[type];

  return (
    <div className={`p-3 rounded-lg border flex items-start gap-2.5 text-xs ${styles} my-2`}>
      <MaterialIcon name={iconName} size="sm" className="shrink-0 mt-0.5" />
      <span className="leading-relaxed">{message}</span>
    </div>
  );
};

// 8. Heading Component
export const Heading: React.FC<{
  level?: number;
  text: string;
}> = ({ level = 2, text }) => {
  const sizeClasses = {
    1: 'text-lg font-black tracking-tight text-slate-900',
    2: 'text-sm font-bold text-slate-800',
    3: 'text-xs font-bold text-slate-700 uppercase tracking-wider',
    4: 'text-xs font-semibold text-slate-600',
  }[level] || 'text-sm font-bold';

  if (level === 1) return <h1 className={`${sizeClasses} my-1.5`}>{text}</h1>;
  if (level === 3) return <h3 className={`${sizeClasses} my-1.5`}>{text}</h3>;
  if (level === 4) return <h4 className={`${sizeClasses} my-1.5`}>{text}</h4>;
  return <h2 className={`${sizeClasses} my-1.5`}>{text}</h2>;
};

// 9. Text Component
export const Text: React.FC<{ content: string }> = ({ content }) => {
  return <p className="text-xs text-slate-700 leading-relaxed my-1">{content}</p>;
};
