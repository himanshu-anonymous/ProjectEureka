'use client';

import { displayValue } from '@/lib/displayValue';

import React, { useMemo, useState } from 'react';
import {
  CpuChipIcon,
  ArrowPathIcon,
  LockClosedIcon,
  InformationCircleIcon,
} from '@heroicons/react/20/solid';
import { fetchStgnnRiskForecast, filterStgnnMatrixByScope } from '@/lib/liveEndpoints';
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
import { formatFixed, formatPercent } from '@/utils/formatters';
import type { StgnnRiskLevel } from '@/types/dashboard';

const RISK_TONE: Record<string, BadgeTone> = {
  CRITICAL: 'solid-danger',
  HIGH: 'solid-warning',
  MEDIUM: 'solid-info',
  LOW: 'solid-success',
};

export const StgnnRiskForecastPanel: React.FC = () => {
  const { scope, authToken, language } = useDistrictScope(false);

  const [tierFilter, setTierFilter] = useState<'ALL' | StgnnRiskLevel>('ALL');
  const [probeCode, setProbeCode] = useState<string>(
    scope.lockedDistrictCode || scope.permittedDistricts[0]?.code || 'MH-04'
  );
  const [probeNonce, setProbeNonce] = useState<number>(0);

  const { data: forecast, error, isLoading, refetch } = useAsyncData(
    async (signal) => {
      const withProbe = probeNonce > 0;
      const res = await fetchStgnnRiskForecast(
        withProbe
          ? { probe_copilot: 1, district_code: probeCode }
          : scope.lockedDistrictCode
          ? { district_code: scope.lockedDistrictCode }
          : {},
        authToken,
        signal
      );
      if (!res.ok) {
        throw new Error(
          res.error ||
            (withProbe ? 'STGNN Copilot probe failed.' : 'Unable to load STGNN risk forecast.')
        );
      }
      return res.data ?? null;
    },
    [authToken, scope.lockedDistrictCode, probeCode, probeNonce]
  );

  const isUnavailable = forecast?.source_status === 'unavailable';
  const scopedRows = useMemo(() => {
    const base = isUnavailable ? [] : forecast?.district_risk_matrix || [];
    const rbacFiltered = filterStgnnMatrixByScope(base, scope);
    if (tierFilter === 'ALL') return rbacFiltered;
    return rbacFiltered.filter((row) => String(row.risk_level).toUpperCase() === tierFilter);
  }, [forecast?.district_risk_matrix, isUnavailable, scope, tierFilter]);

  const provenanceLabel = forecast?.provenance || 'unavailable';
  const provenanceTone: BadgeTone =
    provenanceLabel === 'unavailable' || forecast?.source_status !== 'live'
      ? 'warning'
      : provenanceLabel === 'local_onnx' || provenanceLabel === 'live_temporal_db'
      ? 'success'
      : 'info';

  return (
    <section
      aria-label={
        language === 'mr' ? 'STGNN ३६-जिल्हा जोखीम अंदाज' : 'STGNN 36-District Risk Forecast'
      }
    >
      <Card accent="indigo">
        <CardHeader
          icon={<CpuChipIcon className="w-4 h-4 text-indigo-600" aria-hidden="true" />}
          title={
            language === 'mr'
              ? 'STGNN ३६-जिल्हा प्रसार जोखीम अंदाज (६ तास)'
              : 'STGNN 36-District Risk Forecast (6h Horizon)'
          }
          subtitle={
            <>
              Eureka-A3TGCN spatio-temporal diffusion matrix ·{' '}
              {scope.scopeType === 'district' ? (
                <span className="inline-flex items-center gap-0.5 font-mono">
                  <LockClosedIcon className="w-3 h-3 inline" aria-hidden="true" />{' '}
                  {scope.lockedDistrictCode}
                </span>
              ) : scope.scopeType === 'division' ? (
                `${scope.division} Division`
              ) : (
                '36 Districts'
              )}
            </>
          }
          actions={
            <>
              <Badge data-testid="stgnn-provenance-badge" tone={provenanceTone} mono>
                provenance: {provenanceLabel} · {forecast?.source_status || 'unavailable'}
              </Badge>

              <select
                aria-label="Filter STGNN risk tier"
                value={tierFilter}
                onChange={(e) => setTierFilter(e.target.value as 'ALL' | StgnnRiskLevel)}
                className="text-xs border border-[var(--border-standard)] rounded-[var(--radius-sm)] px-2 py-1 bg-[var(--bg-surface)] text-[var(--text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
              >
                <option value="ALL">All Tiers</option>
                <option value="CRITICAL">CRITICAL</option>
                <option value="HIGH">HIGH</option>
                <option value="MEDIUM">MEDIUM</option>
                <option value="LOW">LOW</option>
              </select>

              <Button
                variant="outline"
                size="xs"
                onClick={() => {
                  setProbeNonce(0);
                  void refetch();
                }}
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

        {!isUnavailable && forecast?.dgipr_5_zone_summary && (
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 p-3 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-secondary)]">
            {Object.entries(forecast.dgipr_5_zone_summary).map(([zone, score]) => (
              <div
                key={zone}
                className="p-2 rounded-[var(--radius-lg)] bg-[var(--bg-surface)] border border-[var(--border-subtle)] text-xs"
              >
                <span className="text-[10px] font-bold text-[var(--text-secondary)] uppercase block truncate">
                  {zone}
                </span>
                <span className="font-mono font-extrabold text-[var(--text-primary)] text-sm">
                  {formatPercent(Number(score), 1, { isRatio: true })}
                </span>
              </div>
            ))}
          </div>
        )}

        <div className="p-3.5 space-y-3">
          {forecast?.rsi_gap && (
            <div className="p-3 rounded-[var(--radius-lg)] bg-amber-50/90 border border-amber-200 text-amber-950 text-xs space-y-2">
              <div className="flex items-start gap-2">
                <InformationCircleIcon
                  className="w-4 h-4 text-amber-700 shrink-0 mt-0.5"
                  aria-hidden="true"
                />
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
                  className="text-xs border border-amber-300 rounded-[var(--radius-sm)] px-2 py-1 bg-white text-[var(--text-primary)] disabled:bg-amber-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)]"
                >
                  {scope.permittedDistricts.map((d) => (
                    <option key={d.code} value={d.code}>
                      {d.code} · {language === 'mr' ? d.nameMr : d.name}
                    </option>
                  ))}
                </select>
                <Button
                  variant="primary"
                  size="xs"
                  loading={isLoading}
                  onClick={() => setProbeNonce((n) => n + 1)}
                  className="bg-indigo-700 hover:bg-indigo-800"
                >
                  Probe Single-District Live Forecast (Copilot)
                </Button>
              </div>
            </div>
          )}

          <DataStateView
            loading={isLoading}
            error={error}
            empty={!isLoading && !error && !forecast?.rsi_gap && scopedRows.length === 0}
            loadingLabel={
              language === 'mr'
                ? 'STGNN अंदाज लोड होत आहे…'
                : 'Querying STGNN spatio-temporal risk forecast…'
            }
            emptyTitle={isUnavailable ? (language === 'mr' ? 'थेट अंदाज सध्या उपलब्ध नाही.' : 'No live forecast is available right now.') : 'No district risk forecast rows match the active filter.'}
            onRetry={() => void refetch()}
          >
            {scopedRows.length > 0 && (
              <TableContainer maxHeightClass="max-h-[300px]">
                <Table>
                  <TableHead>
                    <tr>
                      <TableHeaderCell>Code</TableHeaderCell>
                      <TableHeaderCell>District</TableHeaderCell>
                      <TableHeaderCell>Division</TableHeaderCell>
                      <TableHeaderCell>Risk Tier</TableHeaderCell>
                      <TableHeaderCell>Risk Score</TableHeaderCell>
                      <TableHeaderCell>Vol (6h)</TableHeaderCell>
                      <TableHeaderCell className="text-right">Rumors (6h)</TableHeaderCell>
                    </tr>
                  </TableHead>
                  <TableBody>
                    {scopedRows.map((row) => (
                      <tr key={row.district_code} className="hover:bg-[var(--bg-hover)]">
                        <TableCell className="font-mono font-bold">{row.district_code}</TableCell>
                        <TableCell className="font-semibold">{row.district_name}</TableCell>
                        <TableCell className="text-[var(--text-secondary)]">
                          {row.division}
                        </TableCell>
                        <TableCell>
                          <Badge
                            tone={RISK_TONE[row.risk_level.toUpperCase()] || 'solid-success'}
                            className="uppercase"
                          >
                            {row.risk_level}
                          </Badge>
                        </TableCell>
                        <TableCell className="font-mono font-bold">
                          {formatFixed(Number(row.risk_score), 3)}
                        </TableCell>
                        <TableCell className="font-mono">{displayValue(row.forecasted_volume_6h, language)}</TableCell>
                        <TableCell className="text-right font-mono">
                          {displayValue(row.forecasted_rumors_6h, language)}
                        </TableCell>
                      </tr>
                    ))}
                  </TableBody>
                </Table>
              </TableContainer>
            )}
          </DataStateView>
        </div>
      </Card>
    </section>
  );
};
