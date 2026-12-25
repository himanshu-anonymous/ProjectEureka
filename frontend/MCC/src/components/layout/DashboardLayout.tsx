'use client';

import React, { useEffect, useRef } from 'react';
import { useRouter, usePathname } from 'next/navigation';
import { Header } from './Header';
import { Sidebar } from './Sidebar';
import { DashboardToolbar } from './DashboardToolbar';
import { SampleDataNotice } from '@/components/shared/SampleDataNotice';
import { useDashboardStore } from '@/stores/dashboardStore';
import { MaterialIcon } from '@/components/shared/MaterialIcon';
import { CopilotDrawer } from '@/components/copilot/CopilotDrawer';

// Precision Skeletons for Route-Aware Initial Load
import { DashboardPageSkeleton } from '@/components/skeletons/DashboardPageSkeleton';
import { CrisisPageSkeleton } from '@/components/skeletons/CrisisPageSkeleton';
import { DistrictsPageSkeleton } from '@/components/skeletons/DistrictsPageSkeleton';
import { CommandCenterSkeleton } from '@/components/skeletons/CommandCenterSkeleton';
import { PipelineFlowSkeleton } from '@/components/skeletons/PipelineFlowSkeleton';
import { RawIngestionSkeleton } from '@/components/skeletons/RawIngestionSkeleton';
import { SystemMonitoringSkeleton } from '@/components/skeletons/SystemMonitoringSkeleton';
import { PressReleasesSkeleton } from '@/components/skeletons/PressReleasesSkeleton';
import { ActivitiesSkeleton } from '@/components/skeletons/ActivitiesSkeleton';
import { ReportsSkeleton } from '@/components/skeletons/ReportsSkeleton';
import { MediaMonitoringSkeleton } from '@/components/skeletons/MediaMonitoringSkeleton';
import { NotificationsSkeleton } from '@/components/skeletons/NotificationsSkeleton';
import { ProfileSkeleton } from '@/components/skeletons/ProfileSkeleton';

/** Pages whose content is still built in, not read from the backend. */
const SAMPLE_DATA_ROUTES = [
  '/activities',
  '/advertisements',
  '/attendance',
  '/command-center/pipeline-flow',
  '/command-center/raw-ingestion',
  '/fact-check',
  '/live-events',
  '/live-news',
  '/media',
  '/media-intelligence',
  '/newspaper',
  '/notifications',
  '/press-releases',
  '/publications',
  '/reports',
  '/system-monitoring',
];

interface DashboardLayoutProps {
  children: React.ReactNode;
}

/**
 * Safeguard #2: Map pathname to the exact component-wise skeleton
 * so that hard refreshing or loading any route produces zero CLS.
 */
function getRouteSkeleton(pathname: string) {
  if (pathname.startsWith('/crisis')) return <CrisisPageSkeleton />;
  if (pathname.startsWith('/districts')) return <DistrictsPageSkeleton />;
  if (pathname.startsWith('/publications')) return <ActivitiesSkeleton />;
  if (pathname.startsWith('/attendance')) return <DistrictsPageSkeleton />;
  if (pathname.startsWith('/live-events')) return <CommandCenterSkeleton />;
  if (pathname.startsWith('/advertisements')) return <PressReleasesSkeleton />;
  if (pathname === '/command-center/pipeline-flow' || pathname === '/system-monitoring/pipeline-flow') {
    return <PipelineFlowSkeleton />;
  }
  if (pathname === '/command-center/raw-ingestion' || pathname === '/system-monitoring/raw-ingestion') {
    return <RawIngestionSkeleton />;
  }
  if (pathname.startsWith('/command-center')) return <CommandCenterSkeleton />;
  if (pathname.startsWith('/system-monitoring')) return <SystemMonitoringSkeleton />;
  if (pathname.startsWith('/press-releases')) return <PressReleasesSkeleton />;
  if (pathname.startsWith('/activities')) return <ActivitiesSkeleton />;
  if (pathname.startsWith('/reports')) return <ReportsSkeleton />;
  if (pathname.startsWith('/media')) return <MediaMonitoringSkeleton />;
  if (pathname.startsWith('/notifications')) return <NotificationsSkeleton />;
  if (pathname.startsWith('/profile')) return <ProfileSkeleton />;
  return <DashboardPageSkeleton />;
}

export const DashboardLayout: React.FC<DashboardLayoutProps> = ({ children }) => {
  const router = useRouter();
  const pathname = usePathname();
  const isDashboardRoute = pathname === '/' || pathname === '/dashboard';
  const {
    isAuthenticated,
    authInitialized,
    checkAuth,
    isLoadingData,
    toast,
    setToast,
    isBigScreen,
    setIsBigScreen,
  } = useDashboardStore();

  const isToolbarVisible =
    !isDashboardRoute &&
    !isBigScreen &&
    !pathname?.startsWith('/command-center') &&
    !pathname?.startsWith('/profile') &&
    !pathname?.startsWith('/system-monitoring');

  useEffect(() => {
    const handleFullscreenChange = () => {
      const isFull = Boolean(document.fullscreenElement);
      if (isFull !== useDashboardStore.getState().isBigScreen) {
        setIsBigScreen(isFull);
      }
    };
    document.addEventListener('fullscreenchange', handleFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', handleFullscreenChange);
  }, [setIsBigScreen]);

  const hasRedirectedRef = useRef(false);

  useEffect(() => {
    if (pathname === '/login') return;
    if (!authInitialized) {
      checkAuth();
    }
  }, [authInitialized, checkAuth, pathname]);

  useEffect(() => {
    if (pathname === '/login') return;
    if (isAuthenticated) {
      hasRedirectedRef.current = false;
      return;
    }
    if (authInitialized && !isAuthenticated && !hasRedirectedRef.current) {
      const timer = setTimeout(() => {
        hasRedirectedRef.current = true;
        router.replace('/login');
      }, 0);
      return () => clearTimeout(timer);
    }
  }, [authInitialized, isAuthenticated, pathname, router]);

  // Dismiss toast after 4 seconds
  useEffect(() => {
    if (toast) {
      const timer = setTimeout(() => setToast(null), 4000);
      return () => clearTimeout(timer);
    }
  }, [toast, setToast]);

  const showProgressBar = !authInitialized || isLoadingData;
  const isVerifyingAuth = !authInitialized;

  return (
    <div className="h-screen h-[100dvh] w-full overflow-hidden flex flex-col bg-[#F8FAFC]">
      {/* 1. Top Command Header (Permanently Mounted — Never Hidden) */}
      <Header />

      {/* 2. Lower Workspace Wrapper (Sidebar + Right Content Area) */}
      <div className="flex-1 flex min-h-0 w-full overflow-hidden relative">
        {/* Left Sidebar (Permanently Mounted — Never Unmounts or Hides) */}
        <Sidebar />

        {/* Right Column Wrapper (The ONLY Scrollable Region) */}
        <div className="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden relative">
          {/* Stationary White Sub-Header Bar */}
          {isToolbarVisible && <DashboardToolbar />}

          {/* 2px Saffron Shimmer Progress Bar (Active when verifying or filtering) */}
          {showProgressBar && (
            <div className="absolute top-0 left-0 right-0 z-40 h-0.5 w-full bg-gradient-to-r from-amber-500 via-amber-300 to-amber-600 animate-shimmer-amber shadow-xs" />
          )}

          {/* Scrollable workspace for dashboard & subpages */}
          <main
            className={`flex-1 relative min-h-0 ${
              isDashboardRoute
                ? 'overflow-y-auto overflow-x-hidden xl:overflow-hidden p-0.5 sm:p-1 flex flex-col'
                : 'overflow-y-auto overflow-x-hidden p-2 sm:p-3 xl:p-4 pb-6 sm:pb-8'
            }`}
          >
            {SAMPLE_DATA_ROUTES.some((route) => pathname?.startsWith(route)) && <SampleDataNotice className="mb-2" />}
            {isVerifyingAuth || !isAuthenticated ? getRouteSkeleton(pathname || '/') : children}
          </main>
        </div>

        {/* Floating Operational Toast Feedback */}
        {toast && (
          <div
            role="status"
            aria-live="polite"
            className="fixed bottom-5 right-5 z-50 flex items-center gap-2.5 px-4 py-3 rounded-lg shadow-lg border text-xs font-semibold animate-in fade-in slide-in-from-bottom-2 bg-slate-900 text-white border-slate-700"
          >
            <MaterialIcon
              name={toast.type === 'error' ? 'warning' : 'check_circle'}
              size="sm"
              className={
                toast.type === 'success'
                  ? 'text-emerald-400'
                  : toast.type === 'error'
                  ? 'text-rose-400'
                  : 'text-amber-400'
              }
            />
            <span>{toast.message}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              aria-label="Dismiss notification"
              className="ml-2 text-slate-400 hover:text-white cursor-pointer"
            >
              <MaterialIcon name="close" size="xs" />
            </button>
          </div>
        )}

        {/* Nirdeshak AI Copilot Drawer (strictly gated behind process.env.NEXT_PUBLIC_COPILOT_ENABLED) */}
        {process.env.NEXT_PUBLIC_COPILOT_ENABLED !== 'false' && <CopilotDrawer />}
      </div>
    </div>
  );
};
