'use client';

import React, { useState } from 'react';
import dynamic from 'next/dynamic';
import { KPIRibbon } from '@/components/zones/KPIRibbon/KPIRibbon';
import { EnhancedMaharashtraGISMap } from '@/components/dashboard/EnhancedMaharashtraGISMap';
import { BreakingNewsTicker } from '@/components/dashboard/BreakingNewsTicker';
import { KeyMetricsTrends } from '@/components/dashboard/KeyMetricsTrends';
import { TopLowerMatrix } from '@/components/leadership/TopLowerMatrix/TopLowerMatrix';
import { EmergencyAlert } from '@/components/zones/EmergencyAlert/EmergencyAlert';
import { SentimentAssessmentChart } from '@/components/dashboard/SentimentAssessmentChart';
import { Skeleton } from '@/components/shared/Skeleton';
import {
  DashboardWorkspaceHeader,
  type DashboardWorkspaceView,
} from '@/features/dashboard/DashboardWorkspaceHeader';
import { CenterDeckCard, type CenterDeckTab } from '@/features/dashboard/CenterDeckCard';
import { LiveMediaConsole, type MediaConsoleTab } from '@/features/dashboard/LiveMediaConsole';
import { useDashboardStore } from '@/stores/dashboardStore';

const SectionSkeleton = () => (
  <div className="p-3 bg-[var(--bg-surface)] rounded-[var(--radius-xl)] border border-[var(--border-subtle)] space-y-2">
    <Skeleton className="h-5 w-44 rounded" />
    <Skeleton className="h-36 w-full rounded-lg" />
  </div>
);

const DistrictLeaderboard = dynamic(
  () => import('@/components/zones/DistrictLeaderboard/DistrictLeaderboard').then((m) => m.DistrictLeaderboard),
  { ssr: false, loading: SectionSkeleton }
);
const ScoreDecomposition = dynamic(
  () => import('@/components/zones/ScoreDecomposition/ScoreDecomposition').then((m) => m.ScoreDecomposition),
  { ssr: false, loading: SectionSkeleton }
);
const SocialMediaAnalysis = dynamic(
  () => import('@/components/leadership/SocialMediaAnalysis/SocialMediaAnalysis').then((m) => m.SocialMediaAnalysis),
  { ssr: false, loading: SectionSkeleton }
);
const LiveNewsQueue = dynamic(
  () => import('@/components/dashboard/LiveNewsQueue').then((m) => m.LiveNewsQueue),
  { ssr: false, loading: SectionSkeleton }
);
const LiveStreaming = dynamic(
  () => import('@/components/leadership/LiveStreaming/LiveStreaming').then((m) => m.LiveStreaming),
  { ssr: false, loading: SectionSkeleton }
);
const DivisionBenchmarkChart = dynamic(
  () => import('@/components/dashboard/DivisionBenchmarkChart').then((m) => m.DivisionBenchmarkChart),
  { ssr: false, loading: SectionSkeleton }
);
const CitizenGrievanceVelocityChart = dynamic(
  () => import('@/components/dashboard/CitizenGrievanceVelocityChart').then((m) => m.CitizenGrievanceVelocityChart),
  { ssr: false, loading: SectionSkeleton }
);
const ActiveAlertsPanel = dynamic(
  () => import('@/components/crisis/ActiveAlertsPanel').then((m) => m.ActiveAlertsPanel),
  { ssr: false, loading: SectionSkeleton }
);
const RebuttalFeedbackWidget = dynamic(
  () => import('@/components/crisis/RebuttalFeedbackWidget').then((m) => m.RebuttalFeedbackWidget),
  { ssr: false, loading: SectionSkeleton }
);
const StgnnRiskForecastPanel = dynamic(
  () => import('@/components/predictive/StgnnRiskForecastPanel').then((m) => m.StgnnRiskForecastPanel),
  { ssr: false, loading: SectionSkeleton }
);

export const ThreeColumnDashboard: React.FC = () => {
  const { language, selectedDistrictId, setSelectedDistrictId, setSearchDistrict } =
    useDashboardStore();
  const [activeView, setActiveView] = useState<DashboardWorkspaceView>('overview');
  const [mediaTab, setMediaTab] = useState<MediaConsoleTab>('stream');
  const [centerTab, setCenterTab] = useState<CenterDeckTab>('map');

  return (
    <div className="w-full h-full max-w-[1860px] mx-auto flex flex-col gap-1 p-1 bg-[#f4f6fa] select-none overflow-y-auto xl:overflow-hidden">
      {/* 0. Single Prominent Top Headline Ticker */}
      <div className="w-full shrink-0">
        <BreakingNewsTicker speedSeconds={85} />
      </div>

      {/* 1. Perspective Switcher Bar */}
      <DashboardWorkspaceHeader
        language={language}
        selectedDistrictId={selectedDistrictId}
        activeView={activeView}
        onSelectView={setActiveView}
        onResetDistrict={() => {
          setSelectedDistrictId('all');
          setSearchDistrict('');
        }}
      />

      {/* 2. Full-Width KPI Ribbon */}
      <section className="w-full">
        <KPIRibbon layout="ribbon" />
      </section>

      {/* 3. Dynamic Focused Workspace */}
      {(activeView === 'overview' || activeView === 'all') && (
        <div className="w-full flex-1 min-h-0 flex flex-col gap-1 xl:overflow-hidden">
          <div className="grid grid-cols-1 md:grid-cols-12 lg:grid-cols-12 xl:[grid-template-rows:minmax(0,1fr)] gap-1.5 items-stretch w-full flex-1 min-h-0 xl:overflow-hidden">
            {/* Column 1 — Comparative Analytics & KRA Governance (3/12 on XL) */}
            <div className="md:col-span-12 lg:col-span-7 xl:col-span-3 flex flex-col gap-1 min-w-0 xl:h-full [&>*]:flex-1 [&>*]:h-full [&>*]:min-h-[240px] xl:[&>*]:min-h-0">
              <div className="flex flex-col min-h-0 overflow-hidden bg-[var(--bg-surface)] rounded-[var(--radius-lg)] border border-[var(--border-subtle)] border-t-2 border-t-indigo-600 shadow-[var(--shadow-2xs)] hover:shadow-md transition-shadow">
                <TopLowerMatrix />
              </div>
              <div className="flex flex-col min-h-0 overflow-hidden bg-[var(--bg-surface)] rounded-[var(--radius-lg)] border border-[var(--border-subtle)] border-t-2 border-t-emerald-600 shadow-[var(--shadow-2xs)] hover:shadow-md transition-shadow">
                <KeyMetricsTrends />
              </div>
            </div>

            {/* Column 2 — Interactive 36-District GIS Map & Multi-Deck Switcher (5/12 on XL) */}
            <div className="md:col-span-12 lg:col-span-5 xl:col-span-5 flex flex-col gap-1 min-w-0 min-h-[380px] xl:min-h-0 xl:h-full">
              <CenterDeckCard
                language={language}
                centerTab={centerTab}
                onSelectTab={setCenterTab}
                onDistrictSelect={(d) => {
                  setSelectedDistrictId(d.id);
                  setSearchDistrict(d.name);
                }}
              />
            </div>

            {/* Column 3 — Alerts, Live Media Console & Sentiment Donut (4/12 on XL) */}
            <div className="md:col-span-12 lg:col-span-12 xl:col-span-4 flex flex-col gap-1 min-w-0 xl:h-full">
              <div className="shrink-0">
                <EmergencyAlert />
              </div>

              <LiveMediaConsole
                language={language}
                mediaTab={mediaTab}
                onSelectTab={setMediaTab}
              />

              <div className="overflow-hidden flex flex-col bg-[var(--bg-surface)] rounded-[var(--radius-lg)] border border-[var(--border-subtle)] border-t-2 border-t-emerald-600 shadow-[var(--shadow-2xs)] hover:shadow-md transition-shadow flex-[1_1_45%] min-h-[160px] xl:min-h-0">
                <SentimentAssessmentChart />
              </div>
            </div>
          </div>

          {activeView === 'all' && (
            <div className="w-full mt-2 bg-[var(--bg-surface)] rounded-[var(--radius-xl)] border border-[var(--border-subtle)] shadow-[var(--shadow-2xs)] overflow-hidden shrink-0">
              <DistrictLeaderboard showChart={false} />
            </div>
          )}
        </div>
      )}

      {activeView === 'performance' && (
        <div className="flex-1 min-h-0 w-full overflow-y-auto xl:overflow-hidden flex flex-col">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-2 items-stretch w-full h-full min-h-0">
            <div className="lg:col-span-7 flex flex-col gap-2 min-w-0 h-full min-h-0 overflow-y-auto scrollbar-thin">
              <DistrictLeaderboard showChart={true} />
              <TopLowerMatrix />
            </div>
            <div className="lg:col-span-5 flex flex-col gap-2 min-w-0 h-full min-h-0 overflow-y-auto scrollbar-thin">
              <ScoreDecomposition />
              <KeyMetricsTrends />
              <DivisionBenchmarkChart />
            </div>
          </div>
        </div>
      )}

      {activeView === 'media' && (
        <div className="flex-1 min-h-0 w-full overflow-y-auto xl:overflow-hidden flex flex-col">
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-2 items-stretch w-full h-full min-h-0">
            <div className="lg:col-span-6 flex flex-col gap-2 min-w-0 h-full min-h-0 overflow-y-auto scrollbar-thin">
              <LiveStreaming />
            </div>
            <div className="lg:col-span-6 flex flex-col gap-2 min-w-0 h-full min-h-0 overflow-y-auto scrollbar-thin">
              <SocialMediaAnalysis />
              <LiveNewsQueue />
            </div>
          </div>
        </div>
      )}

      {activeView === 'crisis' && (
        <div className="flex-1 min-h-0 w-full overflow-y-auto scrollbar-thin flex flex-col gap-2">
          <div className="shrink-0">
            <EmergencyAlert />
          </div>
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-2 items-stretch w-full min-h-0">
            <div className="lg:col-span-7 flex flex-col gap-2 min-w-0">
              <EnhancedMaharashtraGISMap initialMetric="crisis" className="min-h-[380px] w-full shadow-sm" />
              <StgnnRiskForecastPanel />
            </div>
            <div className="lg:col-span-5 flex flex-col gap-2 min-w-0">
              <ActiveAlertsPanel compact />
              <RebuttalFeedbackWidget />
              <LiveNewsQueue />
              <CitizenGrievanceVelocityChart />
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ThreeColumnDashboard;
