'use client';

import { useEffect } from 'react';
import { create } from 'zustand';
import { getOfficialVideos, getPublicRecords } from '@/api/endpoints';
import type { PublicRecords, VideoChannel } from '@/lib/publicRecords';

const HOUR_MS = 60 * 60 * 1000;
const RETRY_MS = 5 * 60 * 1000;

interface Loaded<T> {
  data: T | null;
  status: 'idle' | 'loading' | 'ready' | 'unavailable';
  checkedAt: number;
  load: () => Promise<void>;
}

/** A store that reads once for every panel, then again each hour, or sooner after a failure. */
const createHourlyStore = <T,>(read: () => Promise<T>) =>
  create<Loaded<T>>((set, get) => ({
    data: null,
    status: 'idle',
    checkedAt: 0,
    load: async () => {
      const { status, checkedAt } = get();
      if (status === 'loading' || Date.now() - checkedAt < (status === 'ready' ? HOUR_MS : RETRY_MS) - 1000) return;
      set({ status: 'loading' });
      try {
        set({ data: await read(), status: 'ready', checkedAt: Date.now() });
      } catch {
        set({ status: 'unavailable', checkedAt: Date.now() });
      }
    },
  }));

const useRecordsStore = createHourlyStore<PublicRecords>(() => getPublicRecords());
const useVideoStore = createHourlyStore<VideoChannel[]>(async () => (await getOfficialVideos()).channels);

function useHourly(load: () => Promise<void>) {
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), RETRY_MS);
    return () => clearInterval(timer);
  }, [load]);
}

/** Published grievance, hoarding and office records with their sources. */
export function usePublicRecords() {
  const { data, status, load } = useRecordsStore();
  useHourly(load);
  return { records: data, status };
}

/** Latest videos of the official YouTube channels. */
export function useOfficialVideos() {
  const { data, status, load } = useVideoStore();
  useHourly(load);
  return { channels: data, status };
}
