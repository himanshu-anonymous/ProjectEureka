'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

export type AsyncStatus = 'idle' | 'loading' | 'success' | 'empty' | 'error';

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
  refetch: () => Promise<void>;
  setData: React.Dispatch<React.SetStateAction<T | null>>;
}

export function useAsyncData<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  deps: React.DependencyList,
  options: UseAsyncDataOptions<T> = {}
): UseAsyncDataResult<T> {
  const { enabled = true, initialData = null, isEmpty } = options;
  const [data, setData] = useState<T | null>(initialData);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<AsyncStatus>(
    enabled ? 'loading' : initialData !== null ? 'success' : 'idle'
  );

  const abortRef = useRef<AbortController | null>(null);
  const fetcherRef = useRef(fetcher);
  const isEmptyRef = useRef(isEmpty);

  fetcherRef.current = fetcher;
  isEmptyRef.current = isEmpty;

  const execute = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setStatus('loading');
    setError(null);

    try {
      const result = await fetcherRef.current(controller.signal);
      if (controller.signal.aborted) return;

      setData(result);
      const emptyCheck = isEmptyRef.current
        ? isEmptyRef.current(result)
        : result === null ||
          result === undefined ||
          (Array.isArray(result) && result.length === 0);
      setStatus(emptyCheck ? 'empty' : 'success');
    } catch (err) {
      if (controller.signal.aborted) return;
      const message =
        err instanceof Error && err.message ? err.message : 'Unable to load data.';
      setError(message);
      setStatus('error');
    }
  }, []);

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
    refetch: execute,
    setData,
  };
}
