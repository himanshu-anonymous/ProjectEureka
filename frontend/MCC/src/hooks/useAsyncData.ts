'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

export type AsyncStatus = 'idle' | 'loading' | 'success' | 'empty' | 'error';
type Fetcher<T> = (signal: AbortSignal) => Promise<T>;

export interface UseAsyncDataOptions<T> {
  enabled?: boolean;
  initialData?: T | null;
  isEmpty?: (data: T) => boolean;
}

export interface UseAsyncDataResult<T> {
  data: T | null;
  error: string | null;
  status: AsyncStatus;
  isLoading: boolean;
  isError: boolean;
  isEmpty: boolean;
  isSuccess: boolean;
  refetch: (once?: Fetcher<T>) => Promise<void>;
  setData: React.Dispatch<React.SetStateAction<T | null>>;
}

export function useAsyncData<T>(
  fetcher: Fetcher<T>,
  deps: React.DependencyList,
  options: UseAsyncDataOptions<T> = {}
): UseAsyncDataResult<T> {
  const { enabled = true, initialData = null, isEmpty } = options;
  const [data, setData] = useState<T | null>(initialData);
  const [error, setError] = useState<string | null>(null);
  const initialStatus = enabled ? 'loading' : initialData !== null ? 'success' : 'idle';
  const [status, setStatus] = useState<AsyncStatus>(initialStatus);
  const [previous, setPrevious] = useState({ enabled, deps });

  // Reset before React commits a new scope, even before the fetch effect runs.
  if (
    enabled !== previous.enabled ||
    deps.length !== previous.deps.length ||
    deps.some((value, i) => !Object.is(value, previous.deps[i]))
  ) {
    setPrevious({ enabled, deps });
    setData(initialData);
    setError(null);
    setStatus(initialStatus);
  }

  const abortRef = useRef<AbortController | null>(null);
  const fetcherRef = useRef(fetcher);
  const isEmptyRef = useRef(isEmpty);

  useEffect(() => {
    fetcherRef.current = fetcher;
    isEmptyRef.current = isEmpty;
  }, [fetcher, isEmpty]);

  const execute = useCallback(async (once?: Fetcher<T>) => {
    if (!enabled) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const result = await (once ?? fetcherRef.current)(controller.signal);
      if (controller.signal.aborted) return;

      const emptyCheck = isEmptyRef.current
        ? isEmptyRef.current(result)
        : result === null ||
          result === undefined ||
          (Array.isArray(result) && result.length === 0);
      setData(result);
      setStatus(emptyCheck ? 'empty' : 'success');
    } catch (err) {
      if (controller.signal.aborted) return;
      const message =
        err instanceof Error && err.message ? err.message : 'Unable to load data.';
      setData(null);
      setError(message);
      setStatus('error');
    }
  }, [enabled]);

  const refetch = useCallback(async (once?: Fetcher<T>) => {
    if (!enabled) return;
    setStatus('loading');
    setData(null);
    setError(null);
    await execute(once);
  }, [enabled, execute]);

  useEffect(() => {
    if (!enabled) {
      return;
    }
    void execute();
    return () => {
      abortRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, execute, ...deps]);

  return {
    data,
    error,
    status,
    isLoading: status === 'loading',
    isError: status === 'error',
    isEmpty: status === 'empty',
    isSuccess: status === 'success',
    refetch,
    setData,
  };
}
