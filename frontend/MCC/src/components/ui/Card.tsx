import React from 'react';
import { cn } from '@/utils/cn';

export type CardAccent = 'none' | 'primary' | 'accent' | 'info' | 'success' | 'danger' | 'indigo';

export interface CardProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  accent?: CardAccent;
  padded?: boolean;
}

const accentBorder: Record<CardAccent, string> = {
  none: '',
  primary: 'border-t-2 border-t-[var(--gov-primary)]',
  accent: 'border-t-2 border-t-[var(--gov-accent)]',
  info: 'border-t-2 border-t-[var(--chart-neutral)]',
  success: 'border-t-2 border-t-[var(--status-success)]',
  danger: 'border-t-2 border-t-[var(--status-danger)]',
  indigo: 'border-t-2 border-t-indigo-600',
};

export const Card: React.FC<CardProps> = ({
  accent = 'none',
  padded = false,
  className,
  children,
  ...props
}) => (
  <div
    className={cn(
      'bg-[var(--bg-surface)] border border-[var(--border-subtle)] rounded-[var(--radius-xl)] shadow-[var(--shadow-card)] flex flex-col overflow-hidden',
      accentBorder[accent],
      padded && 'p-4',
      className
    )}
    {...props}
  >
    {children}
  </div>
);

export interface CardHeaderProps extends Omit<React.HTMLAttributes<HTMLDivElement>, 'title'> {
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  icon?: React.ReactNode;
  actions?: React.ReactNode;
}

export const CardHeader: React.FC<CardHeaderProps> = ({
  title,
  subtitle,
  icon,
  actions,
  className,
  ...props
}) => (
  <div
    className={cn(
      'px-3.5 py-2.5 bg-[var(--bg-surface-secondary)] border-b border-[var(--border-subtle)] flex flex-wrap items-center justify-between gap-2 shrink-0',
      className
    )}
    {...props}
  >
    <div className="flex items-center gap-2 min-w-0">
      {icon && <span className="shrink-0">{icon}</span>}
      <div className="min-w-0">
        <h3 className="text-xs font-bold text-[var(--text-primary)] uppercase tracking-wider truncate">
          {title}
        </h3>
        {subtitle && (
          <p className="text-[11px] text-[var(--text-secondary)] truncate mt-0.5">{subtitle}</p>
        )}
      </div>
    </div>
    {actions && <div className="flex items-center gap-2 flex-wrap shrink-0">{actions}</div>}
  </div>
);
