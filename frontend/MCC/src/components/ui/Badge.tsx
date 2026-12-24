import React from 'react';
import { cn } from '@/utils/cn';

export type BadgeTone = 'neutral' | 'primary' | 'success' | 'warning' | 'danger' | 'info' | 'solid-danger' | 'solid-success' | 'solid-warning' | 'solid-info';

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
  mono?: boolean;
}

const toneClasses: Record<BadgeTone, string> = {
  neutral: 'bg-[var(--bg-surface-secondary)] text-[var(--text-secondary)] border-[var(--border-standard)]',
  primary: 'bg-[var(--primary-soft)] text-[var(--gov-primary)] border-blue-200',
  success: 'bg-[var(--status-success-bg)] text-[var(--status-success)] border-emerald-300',
  warning: 'bg-[var(--status-warning-bg)] text-[var(--status-warning)] border-amber-300',
  danger: 'bg-[var(--status-danger-bg)] text-[var(--status-danger-dark)] border-rose-300',
  info: 'bg-[var(--status-info-bg)] text-[var(--status-info)] border-blue-300',
  'solid-danger': 'bg-rose-700 text-white border-rose-700',
  'solid-success': 'bg-emerald-700 text-white border-emerald-700',
  'solid-warning': 'bg-amber-700 text-white border-amber-700',
  'solid-info': 'bg-sky-700 text-white border-sky-700',
};

export const Badge: React.FC<BadgeProps> = ({
  tone = 'neutral',
  mono = false,
  className,
  children,
  ...props
}) => (
  <span
    className={cn(
      'inline-flex items-center gap-1 px-1.5 py-0.5 rounded-[var(--radius-sm)] border text-[10px] font-bold leading-tight whitespace-nowrap',
      mono && 'font-mono',
      toneClasses[tone],
      className
    )}
    {...props}
  >
    {children}
  </span>
);
