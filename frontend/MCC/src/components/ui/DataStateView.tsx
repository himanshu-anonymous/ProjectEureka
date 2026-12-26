'use client';

import React from 'react';
import { ExclamationTriangleIcon, InboxIcon, ArrowPathIcon } from '@heroicons/react/20/solid';
import { cn } from '@/utils/cn';
import { Button } from './Button';

export interface DataStateViewProps {
  loading?: boolean;
  error?: string | null;
  empty?: boolean;
  loadingLabel?: string;
  emptyTitle?: string;
  emptyDescription?: string;
  retryLabel?: string;
  onRetry?: () => void;
  skeleton?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}

/**
 * Unified handler for all 4 async UI states: Loading, Error (+Retry), Empty, and Success.
 */
export const DataStateView: React.FC<DataStateViewProps> = ({
  loading = false,
  error = null,
  empty = false,
  loadingLabel = 'Loading data…',
  emptyTitle = 'No data available',
  emptyDescription,
  retryLabel = 'Retry',
  onRetry,
  skeleton,
  className,
  children,
}) => {
  if (loading) {
    if (skeleton) return <>{skeleton}</>;
    return (
      <div
        role="status"
        aria-live="polite"
        className={cn(
          'py-6 px-4 flex flex-col items-center justify-center gap-2 text-xs text-[var(--text-secondary)]',
          className
        )}
      >
        <div
          aria-hidden="true"
          className="w-5 h-5 border-2 border-[var(--gov-primary)] border-t-transparent rounded-full animate-spin"
        />
        <span>{loadingLabel}</span>
      </div>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className={cn(
          'p-3 rounded-[var(--radius-lg)] bg-[var(--alert-bg)] border border-[var(--alert-border)] text-[var(--alert-text)] text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-2.5',
          className
        )}
      >
        <div className="flex items-start gap-2 min-w-0">
          <ExclamationTriangleIcon className="w-4 h-4 shrink-0 mt-0.5" aria-hidden="true" />
          <span className="break-words">{error}</span>
        </div>
        {onRetry && (
          <Button
            variant="outline"
            size="xs"
            onClick={onRetry}
            leftIcon={<ArrowPathIcon className="w-3.5 h-3.5" aria-hidden="true" />}
            className="border-rose-300 text-rose-900 hover:bg-rose-100 shrink-0"
          >
            {retryLabel}
          </Button>
        )}
      </div>
    );
  }

  if (empty) {
    return (
      <div
        className={cn(
          'py-6 px-4 text-center rounded-[var(--radius-lg)] bg-[var(--bg-surface-secondary)] border border-[var(--border-subtle)] flex flex-col items-center justify-center gap-1.5',
          className
        )}
      >
        <InboxIcon className="w-5 h-5 text-[var(--text-secondary)] opacity-70" aria-hidden="true" />
        <p className="text-xs font-semibold text-[var(--text-primary)]">{emptyTitle}</p>
        {emptyDescription && (
          <p className="text-[11px] text-[var(--text-secondary)] max-w-sm">{emptyDescription}</p>
        )}
        {onRetry && (
          <Button variant="ghost" size="xs" onClick={onRetry} className="mt-1">
            {retryLabel}
          </Button>
        )}
      </div>
    );
  }

  return <>{children}</>;
};
