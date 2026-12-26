'use client';

import React, { useEffect, useState } from 'react';
import { getDistrictReleases, type DistrictReleasesResponse } from '@/api/endpoints';
import { ApiError } from '@/api/client';
import { LineChart } from '@/components/copilot/OpenUILibrary';
import { RecordList } from '@/components/copilot/RecordCharts';
import { MAHARASHTRA_36_DISTRICTS } from '@/lib/liveEndpoints';

const TEXT = {
  en: { title: 'Official releases', chart: 'Releases per month', loading: 'Loading…', failed: 'Official releases are unavailable.', denied: 'This district is outside your area.', none: 'No official releases in the last 12 months.' },
  mr: { title: 'अधिकृत बातम्या', chart: 'दरमहा बातम्या', loading: 'लोड होत आहे…', failed: 'अधिकृत बातम्या सध्या उपलब्ध नाहीत.', denied: 'हा जिल्हा तुमच्या कार्यक्षेत्राबाहेर आहे.', none: 'गेल्या 12 महिन्यांत अधिकृत बातम्या नाहीत.' },
};

/** The district's releases from the live database. */
export const DistrictReleases: React.FC<{ district: string; language: string }> = ({ district, language }) => {
  const entry = MAHARASHTRA_36_DISTRICTS.find(({ name }) => name === district);
  const [state, setState] = useState<{ code?: string; data?: DistrictReleasesResponse; problem?: 'failed' | 'denied' }>({});
  const code = entry?.code;

  useEffect(() => {
    if (!code) return;
    const request = new AbortController();
    getDistrictReleases(code, request.signal)
      .then((data) => setState({ code, data }))
      .catch((error: unknown) => {
        if (request.signal.aborted) return;
        setState({ code, problem: error instanceof ApiError && error.status === 403 ? 'denied' : 'failed' });
      });
    return () => request.abort();
  }, [code]);

  if (!entry) return null;
  const text = language === 'mr' ? TEXT.mr : TEXT.en;
  const place = language === 'mr' ? entry.nameMr : entry.name;
  const current = state.code === code ? state : {};
  const { data, problem } = current;
  return (
    <section className="bg-white rounded-xl border border-slate-200 shadow-sm p-4" aria-live="polite">
      <h3 className="text-xs font-bold text-gov-primary">
        {text.title}: {place}
        {data ? ` (${data.total})` : ''}
      </h3>
      {!data && <p className="py-3 text-xs text-slate-500">{problem ? text[problem] : text.loading}</p>}
      {data?.total === 0 && <p className="py-3 text-xs text-slate-500">{text.none}</p>}
      {data && data.total > 0 && (
        <>
          <LineChart title={text.chart} xKey="period" yKey="count" data={data.by_period} />
          <RecordList
            title={text.title}
            items={data.hits.map((hit) => ({ title: hit.title, date: hit.date, place, url: hit.source_url }))}
          />
        </>
      )}
    </section>
  );
};
