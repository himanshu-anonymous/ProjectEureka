'use client';

import React from 'react';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
} from '@/components/ui/Table';
import { formatFixed, formatNumber, formatPercent } from '@/utils/formatters';
import type { Language } from '@/types/dashboard';
import type { KonkanPilotDistrict } from './konkanData';

export interface KonkanLeaderboardTableProps {
  districts: KonkanPilotDistrict[];
  selectedDistrictId: string;
  language: Language;
  onSelectDistrict: (district: KonkanPilotDistrict) => void;
}

export const KonkanLeaderboardTable: React.FC<KonkanLeaderboardTableProps> = ({
  districts,
  selectedDistrictId,
  language,
  onSelectDistrict,
}) => (
  <Card>
    <CardHeader
      title={
        language === 'mr'
          ? 'कोकण विभाग • १००-गुणांक गुणवत्ता निर्देशांक (CPI)'
          : 'Konkan Division · 100-Point Performance Index (CPI Leaderboard)'
      }
      subtitle={
        language === 'mr'
          ? '४ घटक: खंड (२५) • वेग (२५) • भावना (२५) • आपत्कालीन एसएलए (२५)'
          : '4 Pillars: Volume (25) + Speed/TAT (25) + Sentiment (25) + Crisis SLA (25)'
      }
      actions={
        <Badge tone="warning" mono>
          Pilot · {districts.length} Districts
        </Badge>
      }
    />

    <TableContainer>
      <Table className="min-w-[740px]">
        <TableHead>
          <tr>
            <TableHeaderCell>#</TableHeaderCell>
            <TableHeaderCell>{language === 'mr' ? 'जिल्हा' : 'District'}</TableHeaderCell>
            <TableHeaderCell className="text-right">
              {language === 'mr' ? 'प्रसिद्धी' : 'Releases'}
            </TableHeaderCell>
            <TableHeaderCell className="text-right">
              {language === 'mr' ? 'TAT' : 'Avg TAT'}
            </TableHeaderCell>
            <TableHeaderCell className="text-right">
              {language === 'mr' ? 'भावना' : 'Sentiment'}
            </TableHeaderCell>
            <TableHeaderCell className="text-right">
              {language === 'mr' ? 'संकट SLA' : 'Crisis SLA'}
            </TableHeaderCell>
            <TableHeaderCell className="w-48">
              {language === 'mr' ? '४-घटक विभागणी' : '4-Pillar Score Bar'}
            </TableHeaderCell>
            <TableHeaderCell className="text-right">
              {language === 'mr' ? 'गुण (१००)' : 'Index'}
            </TableHeaderCell>
            <TableHeaderCell className="text-center">
              {language === 'mr' ? 'तपशील' : 'Drill'}
            </TableHeaderCell>
          </tr>
        </TableHead>
        <TableBody>
          {districts.map((dist) => {
            const isSelected = selectedDistrictId === dist.id;
            return (
              <tr
                key={dist.id}
                className={
                  isSelected
                    ? 'bg-amber-50/70 font-semibold transition-colors'
                    : 'hover:bg-[var(--bg-hover)] transition-colors'
                }
              >
                <TableCell className="font-mono font-bold text-[var(--text-secondary)]">
                  #{dist.rank}
                </TableCell>
                <TableCell>
                  <div className="font-bold text-[var(--text-primary)]">
                    {language === 'mr' ? dist.nameMr : dist.name}
                  </div>
                  {dist.highlight && (
                    <span className="text-[10px] text-rose-700 font-medium">{dist.highlight}</span>
                  )}
                </TableCell>
                <TableCell className="text-right font-mono font-medium">
                  {formatNumber(dist.releases)}
                </TableCell>
                <TableCell className="text-right font-mono">{dist.tat}m</TableCell>
                <TableCell className="text-right font-mono">
                  {formatPercent(dist.sentiment, 0)}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {formatPercent(dist.crisisSLA, 0)}
                </TableCell>
                <TableCell>
                  <div
                    className="h-3.5 w-full bg-slate-100 rounded overflow-hidden flex"
                    aria-label={`Volume ${dist.scores.volume}, Speed ${dist.scores.speed}, Sentiment ${dist.scores.sentiment}, Crisis ${dist.scores.crisis}`}
                  >
                    <div
                      style={{ width: `${(dist.scores.volume / 25) * 25}%` }}
                      className="bg-blue-600 h-full"
                    />
                    <div
                      style={{ width: `${(dist.scores.speed / 25) * 25}%` }}
                      className="bg-cyan-500 h-full"
                    />
                    <div
                      style={{ width: `${(dist.scores.sentiment / 25) * 25}%` }}
                      className="bg-emerald-500 h-full"
                    />
                    <div
                      style={{ width: `${(dist.scores.crisis / 25) * 25}%` }}
                      className="bg-purple-600 h-full"
                    />
                  </div>
                  <div className="flex justify-between text-[10px] font-mono text-[var(--text-secondary)] mt-0.5">
                    <span>V:{dist.scores.volume}</span>
                    <span>T:{dist.scores.speed}</span>
                    <span>S:{dist.scores.sentiment}</span>
                    <span>C:{dist.scores.crisis}</span>
                  </div>
                </TableCell>
                <TableCell className="text-right font-black text-sm font-mono">
                  {formatFixed(dist.cpi, 2)}
                </TableCell>
                <TableCell className="text-center">
                  <Button
                    variant={isSelected ? 'primary' : 'secondary'}
                    size="xs"
                    onClick={() => onSelectDistrict(dist)}
                  >
                    {language === 'mr' ? 'पहा' : 'Inspect'}
                  </Button>
                </TableCell>
              </tr>
            );
          })}
        </TableBody>
      </Table>
    </TableContainer>

    <div className="p-3 bg-[var(--bg-surface-secondary)] border-t border-[var(--border-subtle)] flex items-center justify-between text-[11px] text-[var(--text-secondary)] flex-wrap gap-2">
      <div className="flex items-center gap-4 flex-wrap">
        <span className="flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-sm bg-blue-600" aria-hidden="true" />
          Volume (25)
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-sm bg-cyan-500" aria-hidden="true" />
          Speed/TAT (25)
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-sm bg-emerald-500" aria-hidden="true" />
          Sentiment (25)
        </span>
        <span className="flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-sm bg-purple-600" aria-hidden="true" />
          Crisis SLA (25)
        </span>
      </div>
      <span className="font-mono">Max Index: 100.00 Pts</span>
    </div>
  </Card>
);
