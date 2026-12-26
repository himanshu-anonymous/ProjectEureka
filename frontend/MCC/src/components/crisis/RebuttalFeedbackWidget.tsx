'use client';

import React from 'react';
import {
  ArrowTrendingUpIcon,
  ArrowPathIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  LockClosedIcon,
} from '@heroicons/react/20/solid';
import { fetchRebuttalFeedbackLoop } from '@/lib/liveEndpoints';
import { useAsyncData } from '@/hooks/useAsyncData';
import { useDistrictScope } from '@/hooks/useDistrictScope';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge, type BadgeTone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { DataStateView } from '@/components/ui/DataStateView';
import {
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeaderCell,
} from '@/components/ui/Table';
import { formatDelta } from '@/utils/formatters';
import type { RebuttalWindowDelta } from '@/types/dashboard';

const PAGE_SIZE = 5;

const STATUS_TONE: Record<string, BadgeTone> = {
  improved: 'success',
  deteriorated: 'danger',
  stable: 'info',
};

export const RebuttalFeedbackWidget: React.FC = () => {
  const { scope, selectedDistrictCode, page, setPage, selectDistrictCode, authToken, language } =
    useDistrictScope(true);

  const { data: response, error, isLoading, refetch } = useAsyncData(
    async (signal) => {
      const res = await fetchRebuttalFeedbackLoop(
        { district_code: selectedDistrictCode || undefined, page, page_size: PAGE_SIZE },
        authToken,
        signal
      );
      if (!res.ok) {
        throw new Error(res.error || 'Unable to load post-rebuttal effectiveness metrics.');
      }
      return res.data ?? null;
    },
    [scope, selectedDistrictCode, page, authToken],
    { isEmpty: (d) => !d || (d.source_status !== 'unavailable' && d.items.length === 0) }
  );

  const formatDeltaCell = (win: RebuttalWindowDelta) => {
    if (win.sentiment_delta === null || win.sentiment_delta === undefined) {
      return (
        <span className="text-[var(--text-secondary)] font-mono">
          n/a ({win.before_count}/{win.after_count})
        </span>
      );
    }
    const tone =
      win.effectiveness_status === 'improved'
        ? 'text-emerald-700'
        : win.effectiveness_status === 'deteriorated'
        ? 'text-rose-700'
        : 'text-[var(--text-primary)]';
    return (
      <span className={`font-mono font-bold ${tone}`}>
        {formatDelta(win.sentiment_delta, 3)} ({win.before_count}→{win.after_count})
      </span>
    );
  };

  const isUnavailable = response?.source_status === 'unavailable';
  const data = isUnavailable ? null : response;
  const summary = data?.summary;

  return (
    <section
      aria-label={
        language === 'mr' ? 'खंडन प्रभावशीलता अभिप्राय' : 'Post-Rebuttal Effectiveness Widget'
      }
    >
      <Card accent="success">
        <CardHeader
          icon={<ArrowTrendingUpIcon className="w-4 h-4 text-emerald-600" aria-hidden="true" />}
          title={
            language === 'mr'
              ? 'खंडन पश्चात भावना सुधारणा (२४/७२ तास)'
              : 'Post-Rebuttal Effectiveness (24h / 72h)'
          }
          subtitle={
            language === 'mr'
              ? 'अधिकृत खंडनानंतरची जिल्हा भावना तफावत'
              : 'Hermes sentiment delta before vs. after FactCheckTicket sign-off'
          }
          actions={
            <>
              {scope.scopeType === 'district' ? (
                <Badge tone="neutral" mono>
                  <LockClosedIcon className="w-3 h-3" aria-hidden="true" />
                  <span>{scope.lockedDistrictCode}</span>
                </Badge>
              ) : (
                <select
                  aria-label="Filter rebuttal feedback by district"
                  value={selectedDistrictCode}
                  onChange={(e) => selectDistrictCode(e.target.value)}
                  className="text-xs border border-[var(--border-standard)] rounded-[var(--radius-sm)] px-2 py-1 bg-[var(--bg-surface)] text-[var(--text-primary)] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
                >
                  <option value="">All Scoped Districts</option>
                  {scope.permittedDistricts.map((d) => (
                    <option key={d.code} value={d.code}>
                      {d.code} · {language === 'mr' ? d.nameMr : d.name}
                    </option>
                  ))}
                </select>
              )}

              <Button
                variant="outline"
                size="xs"
                onClick={() => void refetch()}
                disabled={isLoading}
                leftIcon={
                  <ArrowPathIcon
                    className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`}
                    aria-hidden="true"
                  />
                }
              >
                {language === 'mr' ? 'ताजे करा' : 'Refresh'}
              </Button>
            </>
          }
        />

        {summary && (
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 p-3.5 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-secondary)]">
            <div className="p-2 rounded-[var(--radius-lg)] border border-emerald-200 bg-emerald-50/60">
              <span className="text-[10px] font-bold uppercase text-emerald-800 block">Improved</span>
              <span className="text-lg font-mono font-extrabold text-emerald-950">{summary.improved}</span>
            </div>
            <div className="p-2 rounded-[var(--radius-lg)] border border-blue-200 bg-blue-50/60">
              <span className="text-[10px] font-bold uppercase text-blue-800 block">Stable</span>
              <span className="text-lg font-mono font-extrabold text-blue-950">{summary.stable}</span>
            </div>
            <div className="p-2 rounded-[var(--radius-lg)] border border-rose-200 bg-rose-50/60">
              <span className="text-[10px] font-bold uppercase text-rose-800 block">Deteriorated</span>
              <span className="text-lg font-mono font-extrabold text-rose-950">
                {summary.deteriorated}
              </span>
            </div>
            <div className="p-2 rounded-[var(--radius-lg)] border border-[var(--border-subtle)] bg-[var(--bg-surface)]">
              <span className="text-[10px] font-bold uppercase text-[var(--text-secondary)] block">
                Insufficient
              </span>
              <span className="text-lg font-mono font-extrabold text-[var(--text-primary)]">
                {summary.insufficient_data}
              </span>
            </div>
          </div>
        )}

        <div className="p-3.5 space-y-2.5">
          {isUnavailable && !error && (
            <div className="p-2.5 rounded-[var(--radius-lg)] bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-center justify-between gap-2">
              <span>{response?.message || 'Hermes feedback-loop endpoint unavailable.'}</span>
              <Badge tone="warning" mono>
                unavailable
              </Badge>
            </div>
          )}

          <DataStateView
            loading={isLoading}
            error={error}
            empty={!isLoading && !error && !isUnavailable && (!data || data.items.length === 0)}
            loadingLabel={
              language === 'mr'
                ? 'खंडन परिणाम मोजत आहे…'
                : 'Computing 24h & 72h post-rebuttal deltas…'
            }
            emptyTitle={
              language === 'mr'
                ? 'अद्याप खंडित केलेल्या तिकिटांची नोंद उपलब्ध नाही.'
                : 'No refuted FactCheckTickets found for this RBAC scope yet.'
            }
            onRetry={() => void refetch()}
          >
            {data && data.items.length > 0 && (
              <TableContainer>
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>District</TableHeaderCell>
                      <TableHeaderCell>Status</TableHeaderCell>
                      <TableHeaderCell>24h Δ</TableHeaderCell>
                      <TableHeaderCell>72h Δ</TableHeaderCell>
                      <TableHeaderCell className="text-right">90m SLA</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {data.items.map((item) => (
                      <tr key={item.ticket_id} className="hover:bg-[var(--bg-hover)]">
                        <TableCell>
                          <span className="font-mono font-bold">{item.district_code}</span>{' '}
                          <span className="text-[var(--text-secondary)]">{item.district_name}</span>
                        </TableCell>
                        <TableCell>
                          <Badge
                            tone={STATUS_TONE[item.effectiveness_status] || 'neutral'}
                            className="uppercase"
                          >
                            {item.effectiveness_status}
                          </Badge>
                        </TableCell>
                        <TableCell>{formatDeltaCell(item.window_24h)}</TableCell>
                        <TableCell>{formatDeltaCell(item.window_72h)}</TableCell>
                        <TableCell className="text-right font-mono">
                          {item.refuted_within_sla_90m ? (
                            <span className="text-emerald-700 font-bold">MET</span>
                          ) : (
                            <span className="text-amber-700 font-bold">LATE</span>
                          )}
                        </TableCell>
                      </tr>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </DataStateView>
        </div>

        {data && data.total > PAGE_SIZE && (
          <div className="px-4 py-2 bg-[var(--bg-surface-secondary)] border-t border-[var(--border-subtle)] flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>
              Page {data.page} · {data.total} refuted tickets
            </span>
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="xs"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                aria-label="Previous feedback page"
              >
                <ChevronLeftIcon className="w-4 h-4" aria-hidden="true" />
              </Button>
              <Button
                variant="outline"
                size="xs"
                disabled={!data.has_next}
                onClick={() => setPage((p) => p + 1)}
                aria-label="Next feedback page"
              >
                <ChevronRightIcon className="w-4 h-4" aria-hidden="true" />
              </Button>
            </div>
          </div>
        )}
      </Card>
    </section>
  );
};
