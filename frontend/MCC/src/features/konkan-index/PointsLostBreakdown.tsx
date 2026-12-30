'use client';

import React from 'react';
import { ExclamationTriangleIcon } from '@heroicons/react/20/solid';
import { Card, CardHeader } from '@/components/ui/Card';
import { Badge } from '@/components/ui/Badge';
import { DataStateView } from '@/components/ui/DataStateView';
import { formatFixed } from '@/utils/formatters';
import type { Language } from '@/types/dashboard';
import type { PointsLostItem } from '@/types/api';

export interface PointsLostBreakdownProps {
  items: PointsLostItem[];
  language: Language;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

export const PointsLostBreakdown: React.FC<PointsLostBreakdownProps> = ({
  items,
  language,
  loading,
  error,
  onRetry,
}) => {
  const biggestGap = items.reduce<PointsLostItem | null>(
    (acc, cur) => (!acc || cur.volumeLost > acc.volumeLost ? cur : acc),
    null
  );

  return (
    <Card>
      <CardHeader
        title={
          language === 'mr'
            ? 'घटकनिहाय गमावलेले गुण (Points Lost per Pillar)'
            : 'Pillar Score Decomposition · Points Lost per Pillar'
        }
        subtitle={
          language === 'mr'
            ? '२५ पैकी गमावलेले गुण — त्रुटी शोध व सुधारात्मक उपाययोजना'
            : 'Deductions from the 25-point benchmark per pillar across pilot districts'
        }
        actions={
          biggestGap && biggestGap.volumeLost > 0 ? (
            <Badge tone="danger" mono>
              <ExclamationTriangleIcon className="w-3.5 h-3.5" aria-hidden="true" />
              {biggestGap.district} Volume Gap: -{formatFixed(biggestGap.volumeLost, 2)} pts
            </Badge>
          ) : undefined
        }
      />

      <div className="p-4">
        <DataStateView
          loading={loading}
          error={error}
          empty={!loading && !error && items.length === 0}
          loadingLabel={language === 'mr' ? 'त्रुटी विश्लेषण लोड होत आहे…' : 'Loading pillar deductions…'}
          emptyTitle={language === 'mr' ? 'गमावलेल्या गुणांची नोंद नाही' : 'No deduction metrics available'}
          onRetry={onRetry}
        >
          <div className="space-y-3">
            {items.map((item) => (
              <div key={item.district} className="space-y-1">
                <div className="flex flex-wrap items-center justify-between gap-1 text-xs">
                  <span className="font-bold text-[var(--text-primary)]">
                    {language === 'mr' ? item.districtMr : item.district}
                  </span>
                  <span className="font-mono text-[var(--text-secondary)]">
                    Total Lost:{' '}
                    <span className="font-bold text-rose-700">
                      -{formatFixed(item.totalLost, 2)} pts
                    </span>{' '}
                    / Final CPI: {formatFixed(item.totalScore, 2)}
                  </span>
                </div>

                <div className="h-6 w-full bg-slate-100 rounded-md overflow-hidden flex text-[10px] font-mono text-white font-bold items-center">
                  {item.volumeLost > 0 && (
                    <div
                      style={{ width: `${Math.min(100, (item.volumeLost / 16) * 100)}%` }}
                      className="bg-rose-600 h-full flex items-center justify-center px-1 whitespace-nowrap overflow-hidden"
                      title={`Volume Lost: -${item.volumeLost}`}
                    >
                      V: -{item.volumeLost}
                    </div>
                  )}
                  {item.speedLost > 0 && (
                    <div
                      style={{ width: `${Math.min(100, (item.speedLost / 16) * 100)}%` }}
                      className="bg-amber-600 h-full flex items-center justify-center px-1 whitespace-nowrap overflow-hidden"
                      title={`Speed Lost: -${item.speedLost}`}
                    >
                      T: -{item.speedLost}
                    </div>
                  )}
                  {item.sentimentLost > 0 && (
                    <div
                      style={{ width: `${Math.min(100, (item.sentimentLost / 16) * 100)}%` }}
                      className="bg-blue-600 h-full flex items-center justify-center px-1 whitespace-nowrap overflow-hidden"
                      title={`Sentiment Lost: -${item.sentimentLost}`}
                    >
                      S: -{item.sentimentLost}
                    </div>
                  )}
                  {item.crisisLost > 0 && (
                    <div
                      style={{ width: `${Math.min(100, (item.crisisLost / 16) * 100)}%` }}
                      className="bg-purple-700 h-full flex items-center justify-center px-1 whitespace-nowrap overflow-hidden"
                      title={`Crisis SLA Lost: -${item.crisisLost}`}
                    >
                      C: -{item.crisisLost}
                    </div>
                  )}
                </div>
              </div>
            ))}
          </div>
        </DataStateView>
      </div>
    </Card>
  );
};
