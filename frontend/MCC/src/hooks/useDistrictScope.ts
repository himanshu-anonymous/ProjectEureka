'use client';

import { useMemo, useState } from 'react';
import { useDashboardStore } from '@/stores/dashboardStore';
import { resolveDistrictCode, resolveUserDistrictScope, type UserDistrictScope } from '@/lib/liveEndpoints';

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

  const globalId = syncWithGlobalSelection ? selectedDistrictId : null;
  const globalCode = resolveDistrictCode(globalId);
  const defaultCode = scope.lockedDistrictCode ??
    scope.permittedDistricts.find((d) => d.code === globalCode)?.code ?? '';
  const [previous, setPrevious] = useState({ scope, globalId });
  const [selectedDistrictCode, setSelectedDistrictCode] = useState(defaultCode);
  const [page, setPage] = useState<number>(1);

  if (scope !== previous.scope || globalId !== previous.globalId) {
    setPrevious({ scope, globalId });
    setSelectedDistrictCode(defaultCode);
    setPage(1);
  }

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
