'use client';

import { SampleDataBadge } from '@/components/shared/SampleDataBadge';

import React, { useCallback } from 'react';
import { getDistrictPointsLost } from '@/api/endpoints';
import { useAsyncData } from '@/hooks/useAsyncData';
import { CoreOperationalSwitchDeck } from '@/components/commandCenter/CoreOperationalSwitchDeck';
import { EmergencyAlert } from '@/components/zones/EmergencyAlert/EmergencyAlert';
import { OCRFeed } from '@/components/zones/OCRFeed/OCRFeed';
import { EnhancedMaharashtraGISMap } from '@/components/dashboard/EnhancedMaharashtraGISMap';
import { useDashboardStore } from '@/stores/dashboardStore';
import { KONKAN_PILOT_DISTRICTS, type KonkanPilotDistrict } from '@/features/konkan-index/konkanData';
import { KonkanKpiGrid } from '@/features/konkan-index/KonkanKpiGrid';
import { KonkanLeaderboardTable } from '@/features/konkan-index/KonkanLeaderboardTable';
import { PointsLostBreakdown } from '@/features/konkan-index/PointsLostBreakdown';

export const KonkanIndexScreen: React.FC = () => {
  const { language, selectedDistrictId, setSelectedDistrictId, setSearchDistrict } =
    useDashboardStore();

  const {
    data: pointsLostResponse,
    isLoading,
    error,
    refetch,
  } = useAsyncData(
    (signal) => getDistrictPointsLost(signal),
    [],
    {
      isEmpty: (res) => !res?.data || res.data.length === 0,
    }
  );

  const handleSelectDistrict = useCallback(
    (dist: KonkanPilotDistrict) => {
      setSelectedDistrictId(dist.id);
      setSearchDistrict(dist.name);
    },
    [setSelectedDistrictId, setSearchDistrict]
  );

  const pointsLostItems = pointsLostResponse?.data ?? [];

  return (
    <div className="p-3 sm:p-5 max-w-[1780px] w-full mx-auto space-y-5">
      <CoreOperationalSwitchDeck currentActive="konkan-index" />

      <SampleDataBadge size="sm" />
      <KonkanKpiGrid language={language} />

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <div className="lg:col-span-8 space-y-5 min-w-0">
          <KonkanLeaderboardTable
            districts={KONKAN_PILOT_DISTRICTS}
            selectedDistrictId={selectedDistrictId}
            language={language}
            onSelectDistrict={handleSelectDistrict}
          />

          <PointsLostBreakdown
            items={pointsLostItems}
            language={language}
            loading={isLoading}
            error={error}
            onRetry={() => void refetch()}
          />
        </div>

        <div className="lg:col-span-4 space-y-5 min-w-0">
          <EnhancedMaharashtraGISMap
            initialDivisionFilter="konkan"
            className="min-h-[420px] shadow-sm"
          />
          <EmergencyAlert />
          <OCRFeed />
        </div>
      </div>
    </div>
  );
};

export default KonkanIndexScreen;
