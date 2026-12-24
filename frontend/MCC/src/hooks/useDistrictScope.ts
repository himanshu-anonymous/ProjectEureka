'use client';

import { useEffect, useMemo, useState } from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { resolveUserDistrictScope, type UserDistrictScope } from '@/lib/liveEndpoints';

export interface UseDistrictScopeResult {
  scope: UserDistrictScope;
  selectedDistrictCode: string;
  setSelectedDistrictCode: (code: string) => void;
  page: number;
  setPage: React.Dispatch<React.SetStateAction<number>>;
  selectDistrictCode: (code: string) => void;
  authToken: string | null;
  language: 'en' | 'mr';
}

/**
 * Shared RBAC district scoping + pagination hook used by crisis & predictive panels.
 */
export function useDistrictScope(syncWithGlobalSelection = true): UseDistrictScopeResult {
  const { userRole, currentUser, authToken, language, selectedDistrictId } = useDashboardStore();

  const scope = useMemo(
    () => resolveUserDistrictScope(userRole, currentUser?.division, currentUser?.district),
    [userRole, currentUser?.division, currentUser?.district]
  );

  const [selectedDistrictCode, setSelectedDistrictCode] = useState<string>(
    scope.lockedDistrictCode || ''
  );
  const [page, setPage] = useState<number>(1);

  useEffect(() => {
    if (scope.lockedDistrictCode) {
      setSelectedDistrictCode(scope.lockedDistrictCode);
      setPage(1);
    } else if (syncWithGlobalSelection && selectedDistrictId && selectedDistrictId !== 'all') {
      const matched = scope.permittedDistricts.find(
        (d) => d.name.toLowerCase().replace(/\s+/g, '-') === selectedDistrictId.toLowerCase()
      );
      if (matched) {
        setSelectedDistrictCode(matched.code);
        setPage(1);
      }
    }
  }, [scope.lockedDistrictCode, scope.permittedDistricts, selectedDistrictId, syncWithGlobalSelection]);

  const selectDistrictCode = (code: string) => {
    setSelectedDistrictCode(code);
    setPage(1);
  };

  return {
    scope,
    selectedDistrictCode,
    setSelectedDistrictCode,
    page,
    setPage,
    selectDistrictCode,
    authToken,
    language,
  };
}
