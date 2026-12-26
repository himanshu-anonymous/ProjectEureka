'use client';

import React, { useMemo } from 'react';
import dynamic from 'next/dynamic';
import { cn } from '@/utils/cn';
import { DataStateView } from './DataStateView';

const ReactECharts = dynamic(() => import('echarts-for-react'), {
  ssr: false,
  loading: () => (
    <div
      role="status"
      aria-label="Loading chart"
      className="w-full h-full min-h-[120px] rounded-[var(--radius-md)] animate-shimmer bg-slate-200/70"
    />
  ),
});

export const CHART_THEME_COLORS = [
  '#1B2A4A', // gov-primary
  '#20A765', // chart-positive
  '#0284C7', // chart-neutral
  '#D97706', // gov-accent
  '#7C3AED', // chart-purple
  '#E94B4B', // chart-critical
  '#64748B', // chart-5
] as const;

export const DEFAULT_CHART_TOOLTIP = {
  backgroundColor: '#0F172A',
  borderColor: '#334155',
  borderWidth: 1,
  textStyle: { color: '#F8FAFC', fontSize: 11 },
};

export interface ChartContainerProps {
  title?: React.ReactNode;
  badge?: React.ReactNode;
  indicatorColorClass?: string;
  footer?: React.ReactNode;
  option: Record<string, unknown>;
  renderer?: 'canvas' | 'svg';
  heightClass?: string;
  minHeight?: string;
  ariaLabel?: string;
  loading?: boolean;
  error?: string | null;
  empty?: boolean;
  emptyTitle?: string;
  onRetry?: () => void;
  onEvents?: Record<string, (params: unknown) => void>;
  className?: string;
  bodyClassName?: string;
}

/**
 * Reusable responsive ECharts wrapper enforcing consistent colors, tooltips,
 * legends, accessible labels, and loading/error/empty states.
 */
export const ChartContainer: React.FC<ChartContainerProps> = ({
  title,
  badge,
  indicatorColorClass = 'bg-[var(--gov-primary)]',
  footer,
  option,
  renderer = 'canvas',
  heightClass = 'h-48',
  minHeight,
  ariaLabel,
  loading = false,
  error = null,
  empty = false,
  emptyTitle = 'No chart data available',
  onRetry,
  onEvents,
  className,
  bodyClassName,
}) => {
  const mergedOption = useMemo(() => {
    const rawTooltip =
      option.tooltip && typeof option.tooltip === 'object'
        ? (option.tooltip as Record<string, unknown>)
        : {};
    return {
      color: CHART_THEME_COLORS,
      ...option,
      tooltip: {
        ...DEFAULT_CHART_TOOLTIP,
        ...rawTooltip,
      },
    };
  }, [option]);

  return (
    <div
      className={cn(
        'bg-[var(--bg-surface)] rounded-[var(--radius-xl)] border border-[var(--border-subtle)] shadow-[var(--shadow-xs)] flex flex-col justify-between overflow-hidden',
        title ? 'p-3.5' : 'p-2',
        className
      )}
    >
      {title && (
        <div className="flex items-center justify-between gap-2 pb-2 border-b border-[var(--border-subtle)] shrink-0">
          <div className="flex items-center gap-2 min-w-0">
            <span className={cn('w-2.5 h-2.5 rounded-full shrink-0', indicatorColorClass)} aria-hidden="true" />
            <h4 className="text-xs font-bold text-[var(--text-primary)] tracking-tight truncate">
              {title}
            </h4>
          </div>
          {badge && <div className="shrink-0">{badge}</div>}
        </div>
      )}

      <div
        className={cn('w-full min-w-0', title && 'pt-2', heightClass, bodyClassName)}
        role="img"
        aria-label={ariaLabel || (typeof title === 'string' ? title : 'Data visualization chart')}
      >
        <DataStateView
          loading={loading}
          error={error}
          empty={empty}
          emptyTitle={emptyTitle}
          onRetry={onRetry}
          className="h-full"
        >
          <ReactECharts
            option={mergedOption}
            style={{ height: '100%', width: '100%', ...(minHeight ? { minHeight } : {}) }}
            opts={{ renderer }}
            onEvents={onEvents}
          />
        </DataStateView>
      </div>

      {footer && (
        <div className="pt-2 border-t border-[var(--border-subtle)] shrink-0">{footer}</div>
      )}
    </div>
  );
};
