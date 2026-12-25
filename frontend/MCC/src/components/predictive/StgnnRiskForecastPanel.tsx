'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  CpuChipIcon,
  ArrowPathIcon,
  LockClosedIcon,
  InformationCircleIcon,
} from '@heroicons/react/20/solid';
import { displayValue } from '@/lib/displayValue';
import { useDashboardStore } from '@/stores/dashboardStore';
import {
  fetchStgnnRiskForecast,
  filterStgnnMatrixByScope,
  resolveUserDistrictScope,
} from '@/lib/liveEndpoints';
import type { StgnnForecastResponse, StgnnRiskLevel } from '@/types/dashboard';

export const StgnnRiskForecastPanel: React.FC = () => {
  const { userRole, currentUser, authToken, language } = useDashboardStore();
  const scope = useMemo(
    () => resolveUserDistrictScope(userRole, currentUser?.division, currentUser?.district),
    [userRole, currentUser?.division, currentUser?.district]
  );

  const [tierFilter, setTierFilter] = useState<'ALL' | StgnnRiskLevel>('ALL');
  const [probeCode, setProbeCode] = useState<string>(
    scope.lockedDistrictCode || scope.permittedDistricts[0]?.code || 'MH-04'
  );
  const [loading, setLoading] = useState<boolean>(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [forecast, setForecast] = useState<StgnnForecastResponse | null>(null);

  const loadForecast = useCallback(
    async (withCopilotProbe = false) => {
      setLoading(true);
      setErrorMsg(null);

      const url = withCopilotProbe
        ? `/api/v1/predictive/stgnn?probe_copilot=1&district_code=${encodeURIComponent(probeCode)}`
        : undefined;

      if (url) {
        const res = await fetch(url, {
          headers: {
            Accept: 'application/json',
            ...(authToken ? { Authorization: `Bearer ${authToken}` } : {}),
          },
          credentials: 'same-origin',
          cache: 'no-store',
        });
        const body = await res.json().catch(() => ({}));
        if (!res.ok) {
          setErrorMsg(body?.detail || 'STGNN Copilot probe failed.');
        } else {
          setForecast(body as StgnnForecastResponse);
        }
        setLoading(false);
        return;
      }

      const res = await fetchStgnnRiskForecast(
        scope.lockedDistrictCode ? { district_code: scope.lockedDistrictCode } : {},
        authToken
      );

      if (!res.ok) {
        setErrorMsg(res.error || 'Unable to load STGNN risk forecast.');
        setForecast(null);
      } else if (res.data) {
        setForecast(res.data);
      }
      setLoading(false);
    },
    [authToken, probeCode, scope.lockedDistrictCode]
  );

  useEffect(() => {
    void loadForecast(false);
  }, [loadForecast]);

  const isUnavailable = forecast?.source_status === 'unavailable';

  const scopedRows = useMemo(() => {
    const base = isUnavailable ? [] : forecast?.district_risk_matrix || [];
    const rbacFiltered = filterStgnnMatrixByScope(base, scope);
    if (tierFilter === 'ALL') return rbacFiltered;
    return rbacFiltered.filter((row) => String(row.risk_level).toUpperCase() === tierFilter);
  }, [forecast?.district_risk_matrix, isUnavailable, scope, tierFilter]);

  const riskBadgeClass = (level: string) => {
    switch (level.toUpperCase()) {
      case 'CRITICAL':
        return 'bg-rose-600 text-white';
      case 'HIGH':
        return 'bg-amber-600 text-white';
      case 'MEDIUM':
        return 'bg-sky-600 text-white';
      default:
        return 'bg-emerald-600 text-white';
    }
  };

  const provenanceLabel = forecast?.provenance || 'unavailable';
  const provenanceTone =
    provenanceLabel === 'unavailable' || forecast?.source_status !== 'live'
      ? 'bg-amber-100 text-amber-900 border-amber-300'
      : provenanceLabel === 'local_onnx' || provenanceLabel === 'live_temporal_db'
      ? 'bg-emerald-100 text-emerald-900 border-emerald-300'
      : 'bg-blue-100 text-blue-900 border-blue-300';

  return (
    <section
      aria-label={language === 'mr' ? 'STGNN ३६-जिल्हा जोखीम अंदाज' : 'STGNN 36-District Risk Forecast'}
      className="bg-white border border-slate-200/90 border-t-2 border-t-indigo-600 rounded-xl shadow-2xs overflow-hidden flex flex-col"
    >
      <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <CpuChipIcon className="w-4 h-4 text-indigo-600 shrink-0" />
          <div>
            <h3 className="text-xs font-bold text-slate-900 uppercase tracking-wider">
              {language === 'mr'
                ? 'STGNN ३६-जिल्हा प्रसार जोखीम अंदाज (६ तास)'
                : 'STGNN 36-District Risk Forecast (6h Horizon)'}
            </h3>
            <p className="text-[11px] text-slate-500">
              Eureka-A3TGCN spatio-temporal diffusion matrix ·{' '}
              {scope.scopeType === 'district' ? (
                <span className="inline-flex items-center gap-0.5 font-mono">
                  <LockClosedIcon className="w-3 h-3 inline" /> {scope.lockedDistrictCode}
                </span>
              ) : scope.scopeType === 'division' ? (
                `${scope.division} Division`
              ) : (
                '36 Districts'
              )}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <span
            data-testid="stgnn-provenance-badge"
            className={`px-2 py-0.5 rounded border text-[11px] font-mono font-bold ${provenanceTone}`}
          >
            provenance: {provenanceLabel} · {forecast?.source_status || 'unavailable'}
          </span>

          <select
            aria-label="Filter STGNN risk tier"
            value={tierFilter}
            onChange={(e) => setTierFilter(e.target.value as 'ALL' | StgnnRiskLevel)}
            className="text-xs border border-slate-300 rounded px-2 py-1 bg-white text-slate-800"
          >
            <option value="ALL">All Tiers</option>
            <option value="CRITICAL">CRITICAL</option>
            <option value="HIGH">HIGH</option>
            <option value="MEDIUM">MEDIUM</option>
            <option value="LOW">LOW</option>
          </select>

          <button
            type="button"
            onClick={() => void loadForecast(false)}
            disabled={loading}
            className="inline-flex items-center gap-1 px-2 py-1 rounded border border-slate-300 bg-white hover:bg-slate-100 text-xs font-semibold text-slate-700 cursor-pointer disabled:opacity-50"
          >
            <ArrowPathIcon className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>{language === 'mr' ? 'ताजे करा' : 'Refresh'}</span>
          </button>
        </div>
      </div>

      {/* 5-Zone Summary Strip if returned by backend */}
      {!isUnavailable && forecast?.dgipr_5_zone_summary && (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 p-3 border-b border-slate-100 bg-slate-50/50">
          {Object.entries(forecast.dgipr_5_zone_summary).map(([zone, score]) => (
            <div key={zone} className="p-2 rounded-lg bg-white border border-slate-200 text-xs">
              <span className="text-[10px] font-bold text-slate-500 uppercase block truncate">{zone}</span>
              <span className="font-mono font-extrabold text-slate-900 text-sm">
                {(Number(score) * 100).toFixed(1)}%
              </span>
            </div>
          ))}
        </div>
      )}

      <div className="p-3.5 space-y-3">
        {errorMsg && (
          <div role="alert" className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 text-xs">
            {errorMsg}
          </div>
        )}

        {forecast?.rsi_gap && (
          <div className="p-3 rounded-lg bg-amber-50/90 border border-amber-200 text-amber-950 text-xs space-y-2">
            <div className="flex items-start gap-2">
              <InformationCircleIcon className="w-4 h-4 text-amber-700 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-semibold">
                  {forecast.source_status === 'unavailable'
                    ? '36-District REST STGNN Endpoint Unavailable (RSI Contract Gap)'
                    : 'Partial Forecast via Single-District Copilot Tool'}
                </p>
                <p className="text-[11px] text-amber-900">{forecast.rsi_gap}</p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2 pt-1">
              <select
                aria-label="Select district for live Copilot STGNN probe"
                value={scope.lockedDistrictCode || probeCode}
                disabled={scope.scopeType === 'district'}
                onChange={(e) => setProbeCode(e.target.value)}
                className="text-xs border border-amber-300 rounded px-2 py-1 bg-white text-slate-800 disabled:bg-amber-100"
              >
                {scope.permittedDistricts.map((d) => (
                  <option key={d.code} value={d.code}>
                    {d.code} · {language === 'mr' ? d.nameMr : d.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={loading}
                onClick={() => void loadForecast(true)}
                className="px-2.5 py-1 rounded bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold cursor-pointer disabled:opacity-50"
              >
                Probe Single-District Live Forecast (Copilot)
              </button>
            </div>
          </div>
        )}

        {!loading && isUnavailable && !forecast?.rsi_gap && (
          <p role="status" className="py-5 text-center text-xs text-slate-600">
            {language === 'mr' ? 'थेट अंदाज सध्या उपलब्ध नाही.' : 'No live forecast is available right now.'}
          </p>
        )}

        {loading && (
          <div className="py-5 text-center text-xs text-slate-500">
            {language === 'mr' ? 'STGNN अंदाज लोड होत आहे…' : 'Querying STGNN spatio-temporal risk forecast…'}
          </div>
        )}

        {!loading && scopedRows.length > 0 && (
          <div className="overflow-x-auto max-h-[300px] overflow-y-auto scrollbar-thin">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-[10px] uppercase tracking-wider text-slate-500">
                  <th scope="col" className="py-1.5 pr-2">Code</th>
                  <th scope="col" className="py-1.5 px-2">District</th>
                  <th scope="col" className="py-1.5 px-2">Division</th>
                  <th scope="col" className="py-1.5 px-2">Risk Tier</th>
                  <th scope="col" className="py-1.5 px-2">Risk Score</th>
                  <th scope="col" className="py-1.5 px-2">Vol (6h)</th>
                  <th scope="col" className="py-1.5 pl-2 text-right">Rumors (6h)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {scopedRows.map((row) => (
                  <tr key={row.district_code} className="hover:bg-slate-50">
                    <td className="py-1.5 pr-2 font-mono font-bold text-slate-800">{row.district_code}</td>
                    <td className="py-1.5 px-2 font-semibold text-slate-800">{row.district_name}</td>
                    <td className="py-1.5 px-2 text-slate-600">{row.division}</td>
                    <td className="py-1.5 px-2">
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] font-bold uppercase ${riskBadgeClass(
                          row.risk_level
                        )}`}
                      >
                        {row.risk_level}
                      </span>
                    </td>
                    <td className="py-1.5 px-2 font-mono font-bold text-slate-900">
                      {Number(row.risk_score).toFixed(3)}
                    </td>
                    <td className="py-1.5 px-2 font-mono text-slate-700">{displayValue(row.forecasted_volume_6h, language)}</td>
                    <td className="py-1.5 pl-2 text-right font-mono text-slate-700">
                      {displayValue(row.forecasted_rumors_6h, language)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  );
};
