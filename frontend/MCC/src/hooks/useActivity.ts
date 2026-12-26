'use client';

import { useEffect } from 'react';
import { create } from 'zustand';
import { getActivity } from '@/api/endpoints';
import type { Activity } from '@/lib/activity';

const REFRESH_MS = 5 * 60 * 1000;

interface ActivityState {
  activity: Activity | null;
  status: 'idle' | 'loading' | 'ready' | 'unavailable';
  loadedAt: number;
  load: () => Promise<void>;
}

const useActivityStore = create<ActivityState>((set, get) => ({
  activity: null,
  status: 'idle',
  loadedAt: 0,
  load: async () => {
    if (get().status === 'loading' || Date.now() - get().loadedAt < REFRESH_MS / 2) return;
    set({ status: 'loading' });
    try {
      set({ activity: await getActivity(), status: 'ready', loadedAt: Date.now() });
    } catch {
      set({ activity: null, status: 'unavailable', loadedAt: Date.now() });
    }
  },
}));

/** Recent news and releases, loaded once and shared by every panel. */
export function useActivity() {
  const { activity, status, load } = useActivityStore();
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);
  return { activity, status };
}
