'use client';

import React from 'react';
import {
  DocumentTextIcon,
  ClockIcon,
  HeartIcon,
  ShieldCheckIcon,
  ArrowTrendingUpIcon,
  ArrowTrendingDownIcon,
} from '@heroicons/react/20/solid';
import { Card } from '@/components/ui/Card';
import { formatNumber, formatPercent } from '@/utils/formatters';
import type { Language } from '@/types/dashboard';

export interface KonkanKpiGridProps {
  language: Language;
  totalReleases?: number;
  avgTatMinutes?: number;
  netSentiment?: number;
  openTickets?: number;
  totalTickets?: number;
}

export const KonkanKpiGrid: React.FC<KonkanKpiGridProps> = ({
  language,
  totalReleases = 1482,
  avgTatMinutes = 46.6,
  netSentiment = 69.2,
  openTickets = 3,
  totalTickets = 44,
}) => (
  <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
    <Card padded className="space-y-1">
      <div className="flex items-center justify-between text-[var(--text-secondary)]">
        <span className="text-xs font-bold uppercase tracking-wider">
          {language === 'mr' ? 'एकूण प्रसिद्धीपत्रके' : 'Total Releases'}
        </span>
        <DocumentTextIcon className="w-4 h-4 text-[var(--gov-primary)]" aria-hidden="true" />
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-black text-[var(--text-primary)] font-mono">
          {formatNumber(totalReleases)}
        </span>
        <span className="text-xs font-semibold text-emerald-700 flex items-center gap-0.5">
          <ArrowTrendingUpIcon className="w-3.5 h-3.5" aria-hidden="true" />
          +18%
        </span>
      </div>
    </Card>

    <Card padded className="space-y-1">
      <div className="flex items-center justify-between text-[var(--text-secondary)]">
        <span className="text-xs font-bold uppercase tracking-wider">
          {language === 'mr' ? 'सरासरी वितरण वेळ (TAT)' : 'Division Avg TAT'}
        </span>
        <ClockIcon className="w-4 h-4 text-[var(--chart-neutral)]" aria-hidden="true" />
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-black text-[var(--text-primary)] font-mono">
          {avgTatMinutes}m
        </span>
        <span className="text-xs font-semibold text-emerald-700 flex items-center gap-0.5">
          <ArrowTrendingDownIcon className="w-3.5 h-3.5" aria-hidden="true" />
          -9%
        </span>
      </div>
    </Card>

    <Card padded className="space-y-1">
      <div className="flex items-center justify-between text-[var(--text-secondary)]">
        <span className="text-xs font-bold uppercase tracking-wider">
          {language === 'mr' ? 'निव्वळ जनमत भावना' : 'Net Sentiment Index'}
        </span>
        <HeartIcon className="w-4 h-4 text-[var(--chart-positive)]" aria-hidden="true" />
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-black text-[var(--text-primary)] font-mono">
          {formatPercent(netSentiment, 1)}
        </span>
        <span className="text-xs font-semibold text-emerald-700 flex items-center gap-0.5">
          <ArrowTrendingUpIcon className="w-3.5 h-3.5" aria-hidden="true" />
          +4.2%
        </span>
      </div>
    </Card>

    <Card padded className="space-y-1">
      <div className="flex items-center justify-between text-[var(--text-secondary)]">
        <span className="text-xs font-bold uppercase tracking-wider">
          {language === 'mr' ? 'गैरमाहिती प्रकरणे (SLA)' : 'Misinformation Tickets'}
        </span>
        <ShieldCheckIcon className="w-4 h-4 text-[var(--gov-accent)]" aria-hidden="true" />
      </div>
      <div className="flex items-baseline gap-2">
        <span className="text-2xl font-black text-[var(--text-primary)] font-mono">
          {openTickets} Open
        </span>
        <span className="text-xs font-semibold text-[var(--text-secondary)]">
          / {totalTickets} Total
        </span>
      </div>
    </Card>
  </div>
);
