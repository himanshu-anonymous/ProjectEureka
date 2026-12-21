'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowTrendingUpIcon,
  ArrowPathIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  LockClosedIcon,
} from '@heroicons/react/20/solid';
import { useDashboardStore } from '@/stores/dashboardStore';
import { fetchRebuttalFeedbackLoop, resolveUserDistrictScope } from '@/lib/liveEndpoints';
import type { RebuttalFeedbackResponse, RebuttalWindowDelta } from '@/types/dashboard';

const PAGE_SIZE = 5;

export const RebuttalFeedbackWidget: React.FC = () => {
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
  const [data, setData] = useState<RebuttalFeedbackResponse | null>(null);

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

  const loadFeedback = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    const res = await fetchRebuttalFeedbackLoop(
      {
        district_code: selectedDistrictCode || undefined,
        page,
        page_size: PAGE_SIZE,
      },
      authToken
    );

    if (!res.ok) {
      setErrorMsg(res.error || 'Unable to load post-rebuttal effectiveness metrics.');
      setData(null);
    } else if (res.data) {
      setData(res.data);
    }
    setLoading(false);
  }, [selectedDistrictCode, page, authToken]);

  useEffect(() => {
    void loadFeedback();
  }, [loadFeedback]);

  const statusBadge = (status: string) => {
    switch (status) {
      case 'improved':
        return 'bg-emerald-100 text-emerald-800 border-emerald-300';
      case 'deteriorated':
        return 'bg-rose-100 text-rose-800 border-rose-300';
      case 'stable':
        return 'bg-blue-100 text-blue-800 border-blue-300';
      default:
        return 'bg-slate-100 text-slate-700 border-slate-300';
    }
  };

  const formatDeltaCell = (win: RebuttalWindowDelta) => {
    if (win.sentiment_delta === null || win.sentiment_delta === undefined) {
      return <span className="text-slate-400 font-mono">n/a ({win.before_count}/{win.after_count})</span>;
    }
    const sign = win.sentiment_delta > 0 ? '+' : '';
    const tone =
      win.effectiveness_status === 'improved'
        ? 'text-emerald-700'
        : win.effectiveness_status === 'deteriorated'
        ? 'text-rose-700'
        : 'text-slate-700';
    return (
      <span className={`font-mono font-bold ${tone}`}>
        {sign}
        {win.sentiment_delta.toFixed(3)} ({win.before_count}→{win.after_count})
      </span>
    );
  };

  const summary = data?.summary || { improved: 0, stable: 0, deteriorated: 0, insufficient_data: 0 };
  const isUnavailable = data?.source_status === 'unavailable';

  return (
    <section
      aria-label={language === 'mr' ? 'खंडन प्रभावशीलता अभिप्राय' : 'Post-Rebuttal Effectiveness Widget'}
      className="bg-white border border-slate-200/90 border-t-2 border-t-emerald-600 rounded-xl shadow-2xs overflow-hidden flex flex-col"
    >
      <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <ArrowTrendingUpIcon className="w-4 h-4 text-emerald-600 shrink-0" />
          <div>
            <h3 className="text-xs font-bold text-slate-900 uppercase tracking-wider">
              {language === 'mr'
                ? 'खंडन पश्चात भावना सुधारणा (२४/७२ तास)'
                : 'Post-Rebuttal Effectiveness (24h / 72h)'}
            </h3>
            <p className="text-[11px] text-slate-500">
              {language === 'mr'
                ? 'अधिकृत खंडनानंतरची जिल्हा भावना तफावत'
                : 'Hermes sentiment delta before vs. after FactCheckTicket sign-off'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {scope.scopeType === 'district' ? (
            <span className="inline-flex items-center gap-1 px-2 py-1 rounded bg-slate-100 border border-slate-200 text-[11px] font-mono font-semibold text-slate-700">
              <LockClosedIcon className="w-3 h-3 text-slate-500" />
              <span>{scope.lockedDistrictCode}</span>
            </span>
          ) : (
            <select
              aria-label="Filter rebuttal feedback by district"
              value={selectedDistrictCode}
              onChange={(e) => {
                setSelectedDistrictCode(e.target.value);
                setPage(1);
              }}
              className="text-xs border border-slate-300 rounded px-2 py-1 bg-white text-slate-800 font-medium"
            >
              <option value="">All Scoped Districts</option>
              {scope.permittedDistricts.map((d) => (
                <option key={d.code} value={d.code}>
                  {d.code} · {language === 'mr' ? d.nameMr : d.name}
                </option>
              ))}
            </select>
          )}

          <button
            type="button"
            onClick={() => void loadFeedback()}
            disabled={loading}
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
          >
            <ArrowPathIcon className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{language === 'mr' ? 'ताजे करा' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      {/* 4 Summary Tiles */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 p-3.5 border-b border-slate-100 bg-slate-50/40">
        <div className="p-2 rounded-lg border border-emerald-200 bg-emerald-50/60">
          <span className="text-[10px] font-bold uppercase text-emerald-700 block">Improved</span>
          <span className="text-lg font-mono font-extrabold text-emerald-900">{summary.improved}</span>
        </div>
        <div className="p-2 rounded-lg border border-blue-200 bg-blue-50/60">
          <span className="text-[10px] font-bold uppercase text-blue-700 block">Stable</span>
          <span className="text-lg font-mono font-extrabold text-blue-900">{summary.stable}</span>
        </div>
        <div className="p-2 rounded-lg border border-rose-200 bg-rose-50/60">
          <span className="text-[10px] font-bold uppercase text-rose-700 block">Deteriorated</span>
          <span className="text-lg font-mono font-extrabold text-rose-900">{summary.deteriorated}</span>
        </div>
        <div className="p-2 rounded-lg border border-slate-200 bg-white">
          <span className="text-[10px] font-bold uppercase text-slate-500 block">Insufficient</span>
          <span className="text-lg font-mono font-extrabold text-slate-700">{summary.insufficient_data}</span>
        </div>
      </div>

      <div className="p-3.5 space-y-2.5">
        {errorMsg && (
          <div role="alert" className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">
            {errorMsg}
          </div>
        )}

        {isUnavailable && !errorMsg && (
          <div className="p-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-center justify-between gap-2">
            <span>{data?.message || 'Hermes feedback-loop endpoint unavailable.'}</span>
            <span className="font-mono text-[10px] px-1.5 py-0.5 rounded bg-amber-100 border border-amber-300">
              unavailable
            </span>
          </div>
        )}

        {loading && (
          <div className="py-5 text-center text-xs text-slate-500">
            {language === 'mr' ? 'खंडन परिणाम मोजत आहे…' : 'Computing 24h & 72h post-rebuttal deltas…'}
          </div>
        )}

        {!loading && !errorMsg && data && data.items.length === 0 && !isUnavailable && (
          <div className="py-5 text-center text-xs text-slate-500 bg-slate-50 rounded-lg border border-slate-200">
            {language === 'mr'
              ? 'अद्याप खंडित केलेल्या तिकिटांची नोंद उपलब्ध नाही.'
              : 'No refuted FactCheckTickets found for this RBAC scope yet.'}
          </div>
        )}

        {!loading && data && data.items.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-[10px] uppercase tracking-wider text-slate-500">
                  <th scope="col" className="py-1.5 pr-2">District</th>
                  <th scope="col" className="py-1.5 px-2">Status</th>
                  <th scope="col" className="py-1.5 px-2">24h Δ</th>
                  <th scope="col" className="py-1.5 px-2">72h Δ</th>
                  <th scope="col" className="py-1.5 pl-2 text-right">90m SLA</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.items.map((item) => (
                  <tr key={item.ticket_id} className="hover:bg-slate-50">
                    <td className="py-2 pr-2">
                      <span className="font-mono font-bold text-slate-800">{item.district_code}</span>{' '}
                      <span className="text-slate-600">{item.district_name}</span>
                    </td>
                    <td className="py-2 px-2">
                      <span
                        className={`px-1.5 py-0.5 rounded border text-[10px] font-bold uppercase ${statusBadge(
                          item.effectiveness_status
                        )}`}
                      >
                        {item.effectiveness_status}
                      </span>
                    </td>
                    <td className="py-2 px-2">{formatDeltaCell(item.window_24h)}</td>
                    <td className="py-2 px-2">{formatDeltaCell(item.window_72h)}</td>
                    <td className="py-2 pl-2 text-right font-mono">
                      {item.refuted_within_sla_90m ? (
                        <span className="text-emerald-700 font-bold">MET</span>
                      ) : (
                        <span className="text-amber-700 font-bold">LATE</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {data && data.total > PAGE_SIZE && (
        <div className="px-4 py-2 bg-slate-50 border-t border-slate-200 flex items-center justify-between text-xs text-slate-600">
          <span>
            Page {data.page} · {data.total} refuted tickets
          </span>
          <div className="flex items-center gap-1">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="p-1 rounded border border-slate-300 bg-white disabled:opacity-40 cursor-pointer"
              aria-label="Previous feedback page"
            >
              <ChevronLeftIcon className="w-4 h-4" />
            </button>
            <button
              type="button"
              disabled={!data.has_next}
              onClick={() => setPage((p) => p + 1)}
              className="p-1 rounded border border-slate-300 bg-white disabled:opacity-40 cursor-pointer"
              aria-label="Next feedback page"
            >
              <ChevronRightIcon className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}
    </section>
  );
};
