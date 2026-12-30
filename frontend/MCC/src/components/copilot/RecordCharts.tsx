'use client';

import React, { useState } from 'react';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { DISTRICT_GEOMETRY, MAP_HEIGHT, MAP_WIDTH } from '@/data/maharashtraGeo.generated';
import { chartRows, heatLevel, labelsFor, mapEntries, type MapPlace } from '@/lib/copilotCharts';
import { BarChart, DataTable, LineChart, PieChart } from './OpenUILibrary';

const SHADES = ['#f1f5f9', '#fef3c7', '#fcd34d', '#f59e0b', '#b45309', '#78350f'];
const BUTTON =
  'text-xs font-semibold px-2.5 py-1 rounded-md border border-slate-200 bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors';

const ChartFrame: React.FC<{
  title: string;
  table: any;
  language: string;
  children: React.ReactNode;
}> = ({ title, table, language, children }) => {
  const [showTable, setShowTable] = useState(false);
  const text = labelsFor(language);
  return (
    <figure className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2" aria-label={title}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2 mb-3">
        <h4 className="text-xs font-bold text-slate-800">{title}</h4>
        <button type="button" onClick={() => setShowTable(!showTable)} className={BUTTON}>
          {showTable ? text.chart : text.table}
        </button>
      </div>
      {showTable ? <DataTable columns={table.columns} rows={table.rows} caption={table.caption} /> : children}
    </figure>
  );
};

const Legend: React.FC<{ max: number }> = ({ max }) => (
  <div className="flex items-center gap-1.5 text-[10px] text-slate-500 mt-2">
    <span>0</span>
    {SHADES.map((shade) => (
      <span key={shade} className="h-2.5 w-6 rounded-sm" style={{ backgroundColor: shade }} />
    ))}
    <span>{max}</span>
  </div>
);

export const MapView: React.FC<{
  title: string;
  valueLabel: string;
  data: MapPlace[];
  table: any;
  language: string;
  onSelect?: (place: MapPlace) => void;
}> = ({ title, valueLabel, data, table, language, onSelect }) => {
  const [active, setActive] = useState<MapPlace | null>(null);
  const places = mapEntries(data);
  const max = Math.max(1, ...data.map((place) => place.value));
  return (
    <ChartFrame title={title} table={table} language={language}>
      <svg viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`} className="w-full h-auto" role="group" aria-label={title}>
        {DISTRICT_GEOMETRY.map((shape) => {
          const place = places.get(shape.id);
          const label = place ? `${place.name}: ${place.value} ${valueLabel}` : shape.name;
          const choose = place && onSelect ? () => onSelect(place) : undefined;
          return (
            <path
              key={shape.id}
              d={shape.path}
              fill={place ? SHADES[heatLevel(place.value, max, SHADES.length - 1)] : '#ffffff'}
              stroke={active && active === place ? '#0f172a' : '#94a3b8'}
              strokeWidth={active && active === place ? 2.5 : 0.8}
              className={choose ? 'cursor-pointer focus:outline-none' : undefined}
              role={choose ? 'button' : 'img'}
              tabIndex={choose ? 0 : undefined}
              aria-label={label}
              onMouseEnter={() => setActive(place ?? null)}
              onMouseLeave={() => setActive(null)}
              onFocus={() => setActive(place ?? null)}
              onBlur={() => setActive(null)}
              onClick={choose}
              onKeyDown={(event) => {
                if (choose && (event.key === 'Enter' || event.key === ' ')) {
                  event.preventDefault();
                  choose();
                }
              }}
            >
              <title>{label}</title>
            </path>
          );
        })}
      </svg>
      <div className="flex items-end justify-between gap-3">
        <Legend max={max} />
        <span className="text-[11px] font-semibold text-slate-700" aria-live="polite">
          {active ? `${active.name}: ${active.value}` : onSelect ? labelsFor(language).choose : ''}
        </span>
      </div>
    </ChartFrame>
  );
};

export const Heatmap: React.FC<{
  title: string;
  columns: string[];
  rows: string[];
  values: number[][];
  table: any;
  language: string;
}> = ({ title, columns, rows, values, table, language }) => {
  const max = Math.max(1, ...values.flat());
  return (
    <ChartFrame title={title} table={table} language={language}>
      <div className="overflow-x-auto">
        <table className="text-[10px] border-separate border-spacing-0.5">
          <thead>
            <tr>
              <th />
              {columns.map((column) => (
                <th key={column} scope="col" className="font-medium text-slate-500 px-0.5 whitespace-nowrap">
                  {column.replace(/^20(\d\d)-(\d\d)$/, '$2/$1')}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={row}>
                <th scope="row" className="pr-2 text-left font-medium text-slate-700 whitespace-nowrap sticky left-0 bg-white">
                  {row}
                </th>
                {values[rowIndex].map((value, columnIndex) => {
                  const level = heatLevel(value, max, SHADES.length - 1);
                  return (
                    <td
                      key={columns[columnIndex]}
                      title={`${row}, ${columns[columnIndex]}: ${value}`}
                      className={`h-6 min-w-6 text-center rounded-sm ${level > 3 ? 'text-white' : 'text-slate-800'}`}
                      style={{ backgroundColor: SHADES[level] }}
                    >
                      {value || ''}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Legend max={max} />
    </ChartFrame>
  );
};

export const RecordList: React.FC<{
  title: string;
  items: Array<{ title: string; date: string; place: string; url?: string | null; note?: string | null; detail?: string | null }>;
}> = ({ title, items }) => (
  <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm my-2">
    <h4 className="text-xs font-bold text-slate-800 border-b border-slate-100 pb-2 mb-2">{title}</h4>
    <ol className="border-l-2 border-amber-200 ml-1 space-y-2.5">
      {items.map((item, index) => (
        <li key={`${item.url ?? item.title}-${index}`} className="pl-3 text-xs">
          <div className="text-[10px] text-slate-500">
            {[item.date, item.place].filter(Boolean).join(' · ')}
            {item.note && <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 font-semibold text-amber-900">{item.note}</span>}
          </div>
          {item.url?.startsWith('https://') ? (
            <a
              href={item.url}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-slate-800 hover:text-amber-700 underline decoration-slate-300 underline-offset-2"
            >
              {item.title}
              <MaterialIcon name="open_in_new" size="xs" className="inline ml-1" />
            </a>
          ) : (
            <span className="font-medium text-slate-800">{item.title}</span>
          )}
          {item.detail && <p className="mt-0.5 text-slate-600 line-clamp-3">{item.detail}</p>}
        </li>
      ))}
    </ol>
  </section>
);

type ChartKind = 'BarChart' | 'LineChart' | 'PieChart';

/** Bar, line or pie for one set of figures, with buttons to change between them. */
export const SwitchableChart: React.FC<{ spec: any; language: string; onExplain: (tool: string) => void; children?: React.ReactNode }> = ({
  spec,
  language,
  onExplain,
  children,
}) => {
  const [kind, setKind] = useState<ChartKind>(spec.component);
  const { rows, xKey, yKey } = chartRows(spec);
  const text = labelsFor(language);
  const names: Record<ChartKind, string> = { BarChart: text.bar, LineChart: text.line, PieChart: text.pie };
  const kinds = (Object.keys(names) as ChartKind[]).filter((option) => option !== 'PieChart' || rows.length <= 8);
  const canSwitch = rows.length > 1 && !spec.series && !spec.series_keys;
  const shared = { title: spec.title, onExplain: () => onExplain(kind) };
  return (
    <div>
      {canSwitch && (
        <div className="flex justify-end gap-1" role="group" aria-label={text.chart}>
          {kinds.map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={kind === option}
              onClick={() => setKind(option)}
              className={`${BUTTON} ${kind === option ? 'border-amber-400 bg-amber-50' : ''}`}
            >
              {names[option]}
            </button>
          ))}
        </div>
      )}
      {kind === 'PieChart' && (
        <PieChart {...shared} data={rows} xKey={xKey} yKey={yKey} variant={spec.variant || 'donut'}>{children}</PieChart>
      )}
      {kind === 'BarChart' && <BarChart {...shared} data={rows} xKey={xKey} yKey={yKey} series={spec.series}>{children}</BarChart>}
      {kind === 'LineChart' && (
        <LineChart {...shared} data={rows} xKey={xKey} yKey={yKey} series={spec.series} seriesKeys={spec.series_keys}>
          {children}
        </LineChart>
      )}
    </div>
  );
};
