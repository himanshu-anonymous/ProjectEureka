'use client';

import React from 'react';
import dynamic from 'next/dynamic';
import { LiveStreaming } from '@/components/leadership/LiveStreaming/LiveStreaming';
import { Skeleton } from '@/components/shared/Skeleton';
import type { Language } from '@/types/dashboard';

export type MediaConsoleTab = 'stream' | 'queue' | 'social' | 'all';

const MediaTabSkeleton = () => (
  <div className="p-2 space-y-2" role="status" aria-label="Loading media feed">
    <Skeleton className="h-5 w-32 rounded" />
    <Skeleton className="h-32 w-full rounded-lg" />
  </div>
);

const LiveNewsQueue = dynamic(
  () => import('@/components/dashboard/LiveNewsQueue').then((m) => m.LiveNewsQueue),
  { ssr: false, loading: MediaTabSkeleton }
);
const SocialMediaAnalysis = dynamic(
  () => import('@/components/leadership/SocialMediaAnalysis/SocialMediaAnalysis').then((m) => m.SocialMediaAnalysis),
  { ssr: false, loading: MediaTabSkeleton }
);

export interface LiveMediaConsoleProps {
  language: Language;
  mediaTab: MediaConsoleTab;
  onSelectTab: (tab: MediaConsoleTab) => void;
}

const MEDIA_TABS: Array<{ id: MediaConsoleTab; en: string; mr: string; accent?: boolean }> = [
  { id: 'stream', en: 'Live Stream', mr: 'थेट व्हिडिओ' },
  { id: 'queue', en: 'News Wire', mr: 'वृत्त प्रवाह' },
  { id: 'social', en: 'Social', mr: 'सोशल' },
  { id: 'all', en: 'All', mr: 'सर्व', accent: true },
];

export const LiveMediaConsole: React.FC<LiveMediaConsoleProps> = ({
  language,
  mediaTab,
  onSelectTab,
}) => (
  <div className="bg-[var(--bg-surface)] rounded-[var(--radius-lg)] shadow-[var(--shadow-2xs)] border border-[var(--border-subtle)] border-t-2 border-t-rose-600 hover:shadow-md transition-shadow flex-[1_1_55%] min-h-0 flex flex-col overflow-hidden">
    <div className="px-2 py-1 border-b border-[var(--border-subtle)] bg-[var(--bg-surface-secondary)] flex items-center justify-between flex-wrap gap-1 shrink-0">
      <div className="flex items-center gap-1.5 min-w-0">
        <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-pulse shrink-0" aria-hidden="true" />
        <span className="text-[11px] font-bold text-[var(--text-primary)] uppercase tracking-wider truncate">
          {language === 'mr' ? 'थेट माहिती व प्रक्षेपण' : 'Live Media & Intel'}
        </span>
      </div>

      <div
        role="tablist"
        aria-label={language === 'mr' ? 'माध्यम प्रवाह विभाग' : 'Media console tabs'}
        className="inline-flex items-center bg-slate-200/80 p-0.5 rounded text-[11px] font-semibold overflow-x-auto max-w-full no-scrollbar"
      >
        {MEDIA_TABS.map((tab) => {
          const active = mediaTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => onSelectTab(tab.id)}
              title={tab.id === 'all' ? 'Stack All Streams' : undefined}
              className={`px-1.5 py-0.5 rounded whitespace-nowrap shrink-0 font-semibold transition-all cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--focus-ring)] ${
                active
                  ? tab.accent
                    ? 'bg-[var(--color-primary)] text-white shadow-[var(--shadow-2xs)] font-bold'
                    : 'bg-white text-[var(--text-primary)] shadow-[var(--shadow-2xs)] font-bold'
                  : 'text-[var(--text-secondary)] hover:text-[var(--text-primary)]'
              }`}
            >
              {language === 'mr' ? tab.mr : tab.en}
            </button>
          );
        })}
      </div>
    </div>

    <div className="p-0.5 space-y-0.5 flex-1 min-h-0 overflow-y-auto scrollbar-thin">
      {(mediaTab === 'stream' || mediaTab === 'all') && <LiveStreaming />}
      {(mediaTab === 'queue' || mediaTab === 'all') && <LiveNewsQueue />}
      {(mediaTab === 'social' || mediaTab === 'all') && <SocialMediaAnalysis />}
    </div>
  </div>
);
