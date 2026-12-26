'use client';

import React from 'react';
import {
  BellAlertIcon,
  ArrowPathIcon,
  LockClosedIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
} from '@heroicons/react/20/solid';
import { fetchActiveAlerts } from '@/lib/liveEndpoints';
import { useAsyncData } from '@/hooks/useAsyncData';
import { useDistrictScope } from '@/hooks/useDistrictScope';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { DataStateView } from '@/components/ui/DataStateView';
import { formatDateTime } from '@/utils/formatters';
import type { ActiveAlertItem } from '@/types/dashboard';

export interface ActiveAlertsPanelProps {
  compact?: boolean;
}

const PAGE_SIZE = 6;

export const ActiveAlertsPanel: React.FC<ActiveAlertsPanelProps> = ({ compact = false }) => {
  const { scope, selectedDistrictCode, page, setPage, selectDistrictCode, authToken, language } =
    useDistrictScope(true);

  const { data: response, error, isLoading, refetch } = useAsyncData(
    async (signal) => {
      const res = await fetchActiveAlerts(
        { district_code: selectedDistrictCode || undefined, page, page_size: PAGE_SIZE },
        authToken,
        signal
      );
      if (!res.ok) throw new Error(res.error || 'Unable to load active alerts.');
      return res.data ?? null;
    },
    [scope, selectedDistrictCode, page, authToken],
    { isEmpty: (d) => !d || (d.source_status !== 'unavailable' && d.items.length === 0) }
  );

  const formatRuleLabel = (ruleId: string) => {
    if (ruleId === 'negative_sentiment_spike') {
      return language === 'mr' ? 'नकारात्मक भावना वाढ' : 'Sentiment Spike';
    }
    if (ruleId === 'rumor_sla_breach_risk') {
      return language === 'mr' ? '९०-मिनिट SLA धोका' : '90m SLA Breach Risk';
    }
    return ruleId;
  };

  const renderStatusBadge = (item: ActiveAlertItem) => {
    if (item.rule_id === 'rumor_sla_breach_risk') {
      return item.sla_breached ? (
        <Badge tone="danger">{language === 'mr' ? 'SLA भंग' : 'SLA BREACHED'}</Badge>
      ) : (
        <Badge tone="warning">{language === 'mr' ? 'सक्रिय इशारा' : 'ACTIVE WATCH'}</Badge>
      );
    }
    return <Badge tone="neutral">{language === 'mr' ? 'सक्रिय' : 'ACTIVE'}</Badge>;
  };

  const isUnavailable = response?.source_status === 'unavailable';
  const data = isUnavailable ? null : response;
  const scopeLabel =
    scope.scopeType === 'district'
      ? `${scope.lockedDistrictCode} ${language === 'mr' ? 'जिल्हा मर्यादित' : 'District RBAC Scope'}`
      : scope.scopeType === 'division'
      ? `${scope.division} ${language === 'mr' ? 'विभाग मर्यादित' : 'Division RBAC Scope'}`
      : language === 'mr'
      ? 'सर्व ३६ जिल्हे राज्य व्याप्ती'
      : 'Statewide 36-District RBAC Scope';

  return (
    <section aria-label={language === 'mr' ? 'सक्रिय संकट सूचना कक्ष' : 'Active Crisis Alerts Panel'}>
      <Card accent="danger">
        <CardHeader
          icon={<BellAlertIcon className="w-4 h-4 text-rose-600" aria-hidden="true" />}
          title={language === 'mr' ? 'सक्रिय संकट सूचना (Active Alerts)' : 'Active Crisis Alerts'}
          subtitle={scopeLabel}
          actions={
            <>
              {data && (
                <div className="flex items-center gap-1.5">
                  <Badge tone="danger" mono>
                    {data.critical_count} Critical
                  </Badge>
                  <Badge tone="warning" mono>
                    {data.high_count} High
                  </Badge>
                </div>
              )}

              {scope.scopeType === 'district' ? (
                <Badge tone="neutral" mono>
                  <LockClosedIcon className="w-3 h-3" aria-hidden="true" />
                  <span>{scope.lockedDistrictCode}</span>
                </Badge>
              ) : (
                <select
                  aria-label="Filter active alerts by district"
                  value={selectedDistrictCode}
                  onChange={(e) => selectDistrictCode(e.target.value)}
                  className="text-xs border border-[var(--border-standard)] rounded-[var(--radius-sm)] px-2 py-1 bg-[var(--bg-surface)] text-[var(--text-primary)] font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
                >
                  <option value="">
                    {scope.scopeType === 'division'
                      ? `All ${scope.division} (${scope.permittedDistricts.length})`
                      : 'All 36 Districts'}
                  </option>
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

        <div className={`p-3.5 space-y-2.5 ${compact ? 'max-h-[320px] overflow-y-auto scrollbar-thin' : ''}`}>
          {isUnavailable && !error && (
            <div className="p-2.5 rounded-[var(--radius-lg)] bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-center justify-between gap-2">
              <span>
                {response?.message || 'Live alerts endpoint unavailable. No synthetic alerts fabricated.'}
              </span>
              <Badge tone="warning" mono>
                unavailable
              </Badge>
            </div>
          )}

          <DataStateView
            loading={isLoading}
            error={error}
            empty={!isLoading && !error && !isUnavailable && (!data || data.items.length === 0)}
            loadingLabel={language === 'mr' ? 'सक्रिय सूचना तपासत आहे…' : 'Evaluating live governance alert rules…'}
            emptyTitle={
              language === 'mr'
                ? `मागील ${data?.lookback_hours ?? 24} तासांत कोणताही सक्रिय संकट इशारा नाही.`
                : `No active governance alerts triggered in the last ${data?.lookback_hours ?? 24}h window.`
            }
            onRetry={() => void refetch()}
          >
            {data && data.items.length > 0 && (
              <div className="space-y-2">
                {data.items.map((item) => {
                  const isCritical = item.severity.toLowerCase() === 'critical';
                  return (
                    <div
                      key={item.alert_id}
                      className={`p-3 rounded-[var(--radius-lg)] border text-xs space-y-1.5 ${
                        isCritical
                          ? 'bg-rose-50/40 border-rose-200'
                          : 'bg-amber-50/30 border-amber-200'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 flex-wrap">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          <Badge tone={isCritical ? 'solid-danger' : 'solid-warning'} className="uppercase">
                            {item.severity}
                          </Badge>
                          <span className="font-mono font-bold text-[var(--text-primary)]">
                            {item.district_code}
                          </span>
                          <span className="font-semibold text-[var(--text-secondary)]">
                            {item.district_name}
                          </span>
                          <Badge tone="neutral">{formatRuleLabel(item.rule_id)}</Badge>
                          {renderStatusBadge(item)}
                        </div>
                        <span className="font-mono text-[10px] text-[var(--text-secondary)]">
                          {formatDateTime(item.triggered_at)}
                        </span>
                      </div>

                      <p className="font-semibold text-[var(--text-primary)]">{item.title}</p>

                      <div className="flex flex-wrap items-center gap-3 text-[11px] text-[var(--text-secondary)] font-mono">
                        <span>
                          Metric: <strong>{item.metric_value}</strong> (Threshold: {item.threshold})
                        </span>
                        {typeof item.event_count === 'number' && (
                          <span>
                            Events: {item.negative_count ?? 0}/{item.event_count} neg
                          </span>
                        )}
                        {typeof item.avg_polarity === 'number' && (
                          <span>Avg Polarity: {item.avg_polarity}</span>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </DataStateView>
        </div>

        {data && data.total > PAGE_SIZE && (
          <div className="px-4 py-2 bg-[var(--bg-surface-secondary)] border-t border-[var(--border-subtle)] flex items-center justify-between text-xs text-[var(--text-secondary)]">
            <span>
              Page {data.page} · {data.total} total alerts
            </span>
            <div className="flex items-center gap-1">
              <Button
                variant="outline"
                size="xs"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                aria-label="Previous alerts page"
              >
                <ChevronLeftIcon className="w-4 h-4" aria-hidden="true" />
              </Button>
              <Button
                variant="outline"
                size="xs"
                disabled={!data.has_next}
                onClick={() => setPage((p) => p + 1)}
                aria-label="Next alerts page"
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
