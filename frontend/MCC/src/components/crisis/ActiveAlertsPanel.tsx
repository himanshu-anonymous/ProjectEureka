'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  BellAlertIcon,
  ArrowPathIcon,
  LockClosedIcon,
  ExclamationTriangleIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
} from '@heroicons/react/20/solid';
import { useDashboardStore } from '@/stores/dashboardStore';
import { fetchActiveAlerts, resolveUserDistrictScope } from '@/lib/liveEndpoints';
import type { ActiveAlertItem, ActiveAlertsResponse } from '@/types/dashboard';

export interface ActiveAlertsPanelProps {
  compact?: boolean;
}

const PAGE_SIZE = 6;

export const ActiveAlertsPanel: React.FC<ActiveAlertsPanelProps> = ({ compact = false }) => {
  const { userRole, currentUser, authToken, language, selectedDistrictId } = useDashboardStore();
  const scope = useMemo(
    () => resolveUserDistrictScope(userRole, currentUser?.division, currentUser?.district),
    [userRole, currentUser?.division, currentUser?.district]
  );

  const [selectedDistrictCode, setSelectedDistrictCode] = useState<string>(
    scope.lockedDistrictCode || ''
  );
  const [page, setPage] = useState<number>(1);
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [data, setData] = useState<ActiveAlertsResponse | null>(null);

  useEffect(() => {
    if (scope.lockedDistrictCode) {
      setSelectedDistrictCode(scope.lockedDistrictCode);
      setPage(1);
    } else if (selectedDistrictId && selectedDistrictId !== 'all') {
      const matched = scope.permittedDistricts.find(
        (d) => d.name.toLowerCase().replace(/\s+/g, '-') === selectedDistrictId.toLowerCase()
      );
      if (matched) {
        setSelectedDistrictCode(matched.code);
        setPage(1);
      }
    }
  }, [scope.lockedDistrictCode, scope.permittedDistricts, selectedDistrictId]);

  const loadAlerts = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    const res = await fetchActiveAlerts(
      {
        district_code: selectedDistrictCode || undefined,
        page,
        page_size: PAGE_SIZE,
      },
      authToken
    );

    if (!res.ok) {
      setErrorMsg(res.error || 'Unable to load active alerts.');
      setData(null);
    } else if (res.data) {
      setData(res.data);
    }
    setLoading(false);
  }, [selectedDistrictCode, page, authToken]);

  useEffect(() => {
    void loadAlerts();
  }, [loadAlerts]);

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
        <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-rose-100 text-rose-800 border border-rose-300">
          {language === 'mr' ? 'SLA भंग' : 'SLA BREACHED'}
        </span>
      ) : (
        <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-amber-100 text-amber-800 border border-amber-300">
          {language === 'mr' ? 'सक्रिय इशारा' : 'ACTIVE WATCH'}
        </span>
      );
    }
    return (
      <span className="px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-100 text-slate-700 border border-slate-300">
        {language === 'mr' ? 'सक्रिय' : 'ACTIVE'}
      </span>
    );
  };

  const isUnavailable = data?.source_status === 'unavailable';

  return (
    <section
      aria-label={language === 'mr' ? 'सक्रिय संकट सूचना कक्ष' : 'Active Crisis Alerts Panel'}
      className="bg-white border border-slate-200/90 border-t-2 border-t-rose-600 rounded-xl shadow-2xs overflow-hidden flex flex-col"
    >
      <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <BellAlertIcon className="w-4 h-4 text-rose-600 shrink-0" />
          <div className="min-w-0">
            <h3 className="text-xs font-bold text-slate-900 uppercase tracking-wider truncate">
              {language === 'mr' ? 'सक्रिय संकट सूचना (Active Alerts)' : 'Active Crisis Alerts'}
            </h3>
            <p className="text-[11px] text-slate-500">
              {scope.scopeType === 'district'
                ? `${scope.lockedDistrictCode} ${language === 'mr' ? 'जिल्हा मर्यादित' : 'District RBAC Scope'}`
                : scope.scopeType === 'division'
                ? `${scope.division} ${language === 'mr' ? 'विभाग मर्यादित' : 'Division RBAC Scope'}`
                : language === 'mr'
                ? 'सर्व ३६ जिल्हे राज्य व्याप्ती'
                : 'Statewide 36-District RBAC Scope'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {data && (
            <div className="flex items-center gap-1.5 text-[11px] font-mono">
              <span className="px-2 py-0.5 rounded bg-rose-50 text-rose-800 border border-rose-200 font-bold">
                {data.critical_count} Critical
              </span>
              <span className="px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200 font-bold">
                {data.high_count} High
              </span>
            </div>
          )}

          {scope.scopeType === 'district' ? (
            <span className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-100 border border-slate-200 text-[11px] font-mono font-semibold text-slate-700">
              <LockClosedIcon className="w-3 h-3 text-slate-500" />
              <span>{scope.lockedDistrictCode}</span>
            </span>
          ) : (
            <select
              aria-label="Filter active alerts by district"
              value={selectedDistrictCode}
              onChange={(e) => {
                setSelectedDistrictCode(e.target.value);
                setPage(1);
              }}
              className="text-xs border border-slate-300 rounded px-2 py-1 bg-white text-slate-800 font-medium"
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

          <button
            type="button"
            onClick={() => void loadAlerts()}
            disabled={loading}
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
          >
            <ArrowPathIcon className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{language === 'mr' ? 'ताजे करा' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      <div className={`p-3.5 space-y-2.5 ${compact ? 'max-h-[320px] overflow-y-auto scrollbar-thin' : ''}`}>
        {errorMsg && (
          <div
            role="alert"
            className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs flex items-center gap-2"
          >
            <ExclamationTriangleIcon className="w-4 h-4 shrink-0" />
            <span>{errorMsg}</span>
          </div>
        )}

        {isUnavailable && !errorMsg && (
          <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-center justify-between gap-2">
            <span>
              {data?.message || 'Live alerts endpoint unavailable. No synthetic alerts fabricated.'}
            </span>
            <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-amber-100 border border-amber-300 shrink-0">
              unavailable
            </span>
          </div>
        )}

        {loading && (
          <div className="py-6 text-center text-xs text-slate-500">
            {language === 'mr' ? 'सक्रिय सूचना तपासत आहे…' : 'Evaluating live governance alert rules…'}
          </div>
        )}

        {!loading && !errorMsg && data && data.items.length === 0 && !isUnavailable && (
          <div className="py-5 text-center text-xs text-slate-500 bg-slate-50 rounded-lg border border-slate-200">
            {language === 'mr'
              ? `मागील ${data.lookback_hours} तासांत कोणताही सक्रिय संकट इशारा नाही.`
              : `No active governance alerts triggered in the last ${data.lookback_hours}h window.`}
          </div>
        )}

        {!loading && data && data.items.length > 0 && (
          <div className="space-y-2">
            {data.items.map((item) => {
              const isCritical = item.severity.toLowerCase() === 'critical';
              return (
                <div
                  key={item.alert_id}
                  className={`p-3 rounded-lg border text-xs space-y-1.5 ${
                    isCritical
                      ? 'bg-rose-50/40 border-rose-200'
                      : 'bg-amber-50/30 border-amber-200'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-1.5 flex-wrap">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold uppercase ${
                          isCritical ? 'bg-rose-600 text-white' : 'bg-amber-600 text-white'
                        }`}
                      >
                        {item.severity}
                      </span>
                      <span className="font-mono font-bold text-slate-800">{item.district_code}</span>
                      <span className="font-semibold text-slate-700">{item.district_name}</span>
                      <span className="px-1.5 py-0.5 rounded bg-white border border-slate-200 text-[10px] font-semibold text-slate-700">
                        {formatRuleLabel(item.rule_id)}
                      </span>
                      {renderStatusBadge(item)}
                    </div>
                    <span className="font-mono text-[10px] text-slate-500">
                      {new Date(item.triggered_at).toLocaleString()}
                    </span>
                  </div>

                  <p className="font-semibold text-slate-900">{item.title}</p>

                  <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-600 font-mono">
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
      </div>

      {data && data.total > PAGE_SIZE && (
        <div className="px-4 py-2 bg-slate-50 border-t border-slate-200 flex items-center justify-between text-xs text-slate-600">
          <span>
            Page {data.page} · {data.total} total alerts
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="p-1 rounded border border-slate-300 bg-white disabled:opacity-40 cursor-pointer"
              aria-label="Previous alerts page"
            >
              <ChevronLeftIcon className="w-4 h-4" />
            </button>
            <button
              type="button"
              disabled={!data.has_next}
              onClick={() => setPage((p) => p + 1)}
              className="p-1 rounded border border-slate-300 bg-white disabled:opacity-40 cursor-pointer"
              aria-label="Next alerts page"
            >
              <ChevronRightIcon className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}
    </section>
  );
};
