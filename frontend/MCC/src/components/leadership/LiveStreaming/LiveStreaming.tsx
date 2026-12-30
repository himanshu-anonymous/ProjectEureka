'use client';

import React, { useState } from 'react';
import { SampleDataBadge } from '@/components/shared/SampleDataBadge';
import { useOfficialVideos } from '@/hooks/usePublicRecords';
import { useDashboardStore } from '@/stores/dashboardStore';

export interface LiveStreamingProps {
  layout?: 'default' | 'column';
}

const OTHER = 'other';
const CHANNELS = ['DGIPR Maharashtra', 'DD Sahyadri', OTHER];
const TEXT = {
  en: {
    title: 'Official videos', other: 'Other TV (sample)', sample: 'Sample video. Other TV channels need a permitted stream first.', loading: 'Loading videos…',
    unavailable: 'The official video feed cannot be reached now.', source: 'Source: official YouTube channel', checked: 'checked',
  },
  mr: {
    title: 'अधिकृत व्हिडिओ', other: 'इतर टीव्ही (नमुना)', sample: 'नमुना व्हिडिओ. इतर वाहिन्यांसाठी आधी परवानगी असलेले प्रक्षेपण हवे.', loading: 'व्हिडिओ लोड होत आहेत…',
    unavailable: 'अधिकृत व्हिडिओ सध्या उपलब्ध नाहीत.', source: 'स्रोत: अधिकृत यूट्यूब वाहिनी', checked: 'तपासणी',
  },
};
const when = (value: string) => new Date(value).toLocaleString('en-GB', { timeZone: 'Asia/Kolkata', dateStyle: 'medium', timeStyle: 'short' });

/** Latest videos from DGIPR and DD Sahyadri. Nothing plays until the officer picks a video. */
export const LiveStreaming: React.FC<LiveStreamingProps> = () => {
  const language = useDashboardStore((store) => store.language);
  const text = language === 'mr' ? TEXT.mr : TEXT.en;
  const { channels, status } = useOfficialVideos();
  const [active, setActive] = useState(CHANNELS[0]);
  const [playing, setPlaying] = useState<{ video_id: string; title: string }>();
  const channel = channels?.find((entry) => entry.channel === active);

  return (
    <div className="bg-white rounded-xl shadow-2xs border border-slate-200/80 flex flex-col h-full min-h-0 overflow-y-auto scrollbar-thin">
      <div className="px-2.5 py-1.5 border-b border-slate-200/80 flex flex-wrap items-center justify-between gap-1 shrink-0">
        <h3 className="text-xs font-bold text-gov-primary">{text.title}</h3>
        {active === OTHER && <SampleDataBadge />}
      </div>
      <div className="p-2 space-y-2">
        <div className="flex flex-wrap gap-1" role="group" aria-label={text.title}>
          {CHANNELS.map((name) => (
            <button
              key={name}
              type="button"
              aria-pressed={active === name}
              onClick={() => {
                setActive(name);
                setPlaying(undefined);
              }}
              className={`rounded-lg border px-2 py-1 text-[11px] font-semibold cursor-pointer ${active === name ? 'border-gov-blue bg-blue-50 text-slate-900' : 'border-slate-200 text-slate-700 hover:bg-slate-50'}`}
            >
              {name === OTHER ? text.other : name}
            </button>
          ))}
        </div>

        {active === OTHER && (
          <>
            <video src="/videos/sonam_wangchuk_live.mp4" controls preload="none" className="w-full aspect-video rounded-lg bg-slate-950" />
            <p className="text-[11px] text-slate-600">{text.sample}</p>
          </>
        )}
        {active !== OTHER && playing && (
          <iframe
            key={playing.video_id}
            src={`https://www.youtube-nocookie.com/embed/${encodeURIComponent(playing.video_id)}?autoplay=1`}
            title={playing.title}
            allow="autoplay; encrypted-media; picture-in-picture"
            allowFullScreen
            className="w-full aspect-video rounded-lg border-0 bg-slate-950"
          />
        )}
        {active !== OTHER && !channel && (
          <p className="text-xs text-slate-600">{status === 'ready' || status === 'unavailable' ? text.unavailable : text.loading}</p>
        )}
        {active !== OTHER && channel && (
          <>
            <ul className="divide-y divide-slate-100">
              {channel.videos.map((video) => (
                <li key={video.video_id}>
                  <button
                    type="button"
                    aria-pressed={playing?.video_id === video.video_id}
                    onClick={() => setPlaying(video)}
                    className="flex w-full gap-2 py-1.5 text-left text-xs hover:bg-slate-50 aria-pressed:bg-blue-50 cursor-pointer"
                  >
                    <span aria-hidden="true" className="text-rose-600">▶</span>
                    <span className="min-w-0">
                      <span className="block font-medium text-slate-900">{video.title}</span>
                      <span className="text-[11px] text-slate-600">{when(video.published)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            <p className="text-[11px] text-slate-600">{text.source} · {text.checked} {when(channel.checked_at)}</p>
          </>
        )}
      </div>
    </div>
  );
};
