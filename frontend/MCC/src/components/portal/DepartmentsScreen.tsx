'use client';

import React, { useEffect, useState } from 'react';
import { changeInShare, getDepartment, getDepartments, type DepartmentCoverage, type DepartmentDetail, type DepartmentList, type ToneCounts } from '@/api/departments';
import { useDashboardStore } from '@/stores/dashboardStore';

const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const BUTTON = 'rounded-lg border px-3 py-2 text-xs font-medium';
const TAG = 'rounded-full px-2 py-0.5 text-[11px] font-semibold';
const TONES = ['negative', 'neutral', 'positive'] as const;
const COLOUR = { negative: 'bg-rose-600', neutral: 'bg-slate-300', positive: 'bg-sky-600' };
const PERIODS = [7, 30, 90];

const TEXT = {
  en: {
    title: 'Departments in the news', intro: 'Stories about each department and their tone, found from the words in the headline and text. A story about two departments counts in both.', period: 'Period', days: 'days',
    loading: 'Loading…', retry: 'Try again', failed: 'Department coverage is unavailable.', back: 'All departments',
    off: 'Department tagging is switched off. New stories are not being tagged.', nothing: 'No stories have been tagged with a department in this period yet.', noNews: 'There are no stories you can see in this period.',
    tagged: 'about a department', unknown: 'no department found', untagged: 'not tagged yet', before: 'Not tagged in the period before', quiet: 'No stories found for',
    stories: 'stories', negative: 'Negative', neutral: 'Neutral', positive: 'Positive', negativeShare: 'negative', few: 'Not enough data for a share (fewer than 5 stories with a tone)',
    same: 'Same as the period before', up: 'points more negative than the period before', down: 'points less negative than the period before', noBefore: 'Not enough data in the period before to compare',
    schemes: 'Schemes', trend: 'Stories by day', most: 'Most in a day', day: 'Day', total: 'Total', table: 'Show as a table', newest: 'Newest stories', none: 'No stories in this period.', unverified: 'Not verified', noTone: 'No tone',
  },
  mr: {
    title: 'विभागनिहाय बातम्या', intro: 'प्रत्येक विभागाविषयीच्या बातम्या आणि त्यांचा सूर. मथळा व मजकुरातील शब्दांवरून विभाग ठरवला आहे. दोन विभागांविषयीची बातमी दोन्हींत मोजली जाते.', period: 'कालावधी', days: 'दिवस',
    loading: 'लोड होत आहे…', retry: 'पुन्हा प्रयत्न करा', failed: 'विभागनिहाय माहिती उपलब्ध नाही.', back: 'सर्व विभाग',
    off: 'बातम्यांना विभाग जोडणे बंद आहे. नवीन बातम्यांना विभाग जोडले जात नाहीत.', nothing: 'या कालावधीत अजून कोणत्याही बातमीला विभाग जोडलेला नाही.', noNews: 'या कालावधीत तुम्हाला दिसू शकणाऱ्या बातम्या नाहीत.',
    tagged: 'विभागाविषयी', unknown: 'विभाग आढळला नाही', untagged: 'अजून तपासल्या नाहीत', before: 'मागील कालावधीतील न तपासलेल्या बातम्या', quiet: 'बातम्या आढळल्या नाहीत',
    stories: 'बातम्या', negative: 'नकारात्मक', neutral: 'तटस्थ', positive: 'सकारात्मक', negativeShare: 'नकारात्मक', few: 'प्रमाण सांगण्याइतकी माहिती नाही (सूर असलेल्या 5 पेक्षा कमी बातम्या)',
    same: 'मागील कालावधीइतकेच', up: 'टक्के-बिंदूंनी मागील कालावधीपेक्षा जास्त नकारात्मक', down: 'टक्के-बिंदूंनी मागील कालावधीपेक्षा कमी नकारात्मक', noBefore: 'तुलनेसाठी मागील कालावधीत पुरेशी माहिती नाही',
    schemes: 'योजना', trend: 'दिवसनिहाय बातम्या', most: 'एका दिवसातील सर्वाधिक', day: 'दिवस', total: 'एकूण', table: 'तक्ता दाखवा', newest: 'सर्वात नवीन बातम्या', none: 'या कालावधीत बातम्या नाहीत.', unverified: 'पडताळणी झालेली नाही', noTone: 'सूर नाही',
  },
};
type Labels = (typeof TEXT)['en'];

const dayOf = (value: string, language: string) =>
  new Date(`${value}T00:00:00Z`).toLocaleDateString(language === 'mr' ? 'mr-IN-u-nu-latn' : 'en-IN', { timeZone: 'UTC', day: 'numeric', month: 'short' });
const countsOf = (item: ToneCounts, text: Labels) => TONES.map((tone) => `${text[tone]} ${item[tone]}`).join(' · ');

const Legend: React.FC<{ text: Labels }> = ({ text }) => (
  <ul className="flex flex-wrap gap-3 text-[11px] text-slate-600">
    {TONES.map((tone) => (
      <li key={tone} className="flex items-center gap-1.5"><span aria-hidden className={`h-2.5 w-2.5 rounded-sm ${COLOUR[tone]}`} />{text[tone]}</li>
    ))}
  </ul>
);

const Tone: React.FC<{ item: DepartmentCoverage; text: Labels }> = ({ item, text }) => {
  const change = changeInShare(item);
  const moved = change === null ? text.noBefore : change === 0 ? text.same : `${Math.abs(change)} ${change > 0 ? text.up : text.down}`;
  if (item.negative_share === null) return <p className="text-xs text-slate-500">{text.few}</p>;
  return (
    <div className="space-y-1.5">
      <div role="img" aria-label={countsOf(item, text)} title={countsOf(item, text)} className="flex h-2.5 gap-0.5 overflow-hidden rounded">
        {TONES.filter((tone) => item[tone] > 0).map((tone) => <span key={tone} className={COLOUR[tone]} style={{ flexGrow: item[tone], flexBasis: 0 }} />)}
      </div>
      <p className="text-xs text-slate-700"><strong>{Math.round(item.negative_share * 100)}%</strong> {text.negativeShare} · <span className="text-slate-500">{moved}</span></p>
    </div>
  );
};

const Trend: React.FC<{ detail: DepartmentDetail; text: Labels; language: string }> = ({ detail, text, language }) => {
  const most = Math.max(...detail.by_day.map((day) => day.total));
  return (
    <section className={`${CARD} space-y-3`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-bold text-slate-900">{text.trend}</h2>
        <Legend text={text} />
      </div>
      <p className="text-[11px] text-slate-500">{text.most}: {most}</p>
      <div className="flex h-32 items-end gap-0.5 border-b border-slate-200" aria-hidden>
        {detail.by_day.map((day) => (
          <div key={day.day} title={`${dayOf(day.day, language)}: ${day.total} ${text.stories} · ${countsOf(day, text)}`} className="flex h-full min-w-0 flex-1 flex-col justify-end hover:bg-slate-100">
            <div className="flex flex-col-reverse overflow-hidden rounded-t" style={{ height: `${most ? (day.total / most) * 100 : 0}%` }}>
              {TONES.filter((tone) => day[tone] > 0).map((tone) => <span key={tone} className={COLOUR[tone]} style={{ flexGrow: day[tone], flexBasis: 0 }} />)}
              {day.total > day.negative + day.neutral + day.positive && (
                <span className="border border-slate-300 bg-white" style={{ flexGrow: day.total - day.negative - day.neutral - day.positive, flexBasis: 0 }} />
              )}
            </div>
          </div>
        ))}
      </div>
      <div className="flex justify-between text-[11px] text-slate-500"><span>{dayOf(detail.start, language)}</span><span>{dayOf(detail.end, language)}</span></div>
      <details className="text-xs text-slate-700">
        <summary className="cursor-pointer font-medium">{text.table}</summary>
        <div className="mt-2 max-h-64 overflow-auto">
          <table className="w-full text-left tabular-nums">
            <thead><tr>{[text.day, text.total, ...TONES.map((tone) => text[tone])].map((label) => <th key={label} scope="col" className="py-1 pr-2 font-semibold">{label}</th>)}</tr></thead>
            <tbody>
              {detail.by_day.map((day) => (
                <tr key={day.day} className="border-t border-slate-100"><td className="py-1 pr-2">{dayOf(day.day, language)}</td><td>{day.total}</td>{TONES.map((tone) => <td key={tone}>{day[tone]}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
};

const Schemes: React.FC<{ item: DepartmentCoverage; text: Labels; language: string }> = ({ item, text, language }) => item.schemes.length > 0 && (
  <p className="break-words text-xs text-slate-600">
    <span className="font-semibold">{text.schemes}:</span> {item.schemes.map((scheme) => `${language === 'mr' ? scheme.name_mr : scheme.name_en} (${scheme.total})`).join(', ')}
  </p>
);

const Detail: React.FC<{ detail: DepartmentDetail; text: Labels; language: string }> = ({ detail, text, language }) => (
  <div className="space-y-4">
    <section className={`${CARD} space-y-3`}>
      <h2 className="text-base font-bold text-slate-900">{language === 'mr' ? detail.name_mr : detail.name_en}</h2>
      <p className="text-xs text-slate-600">{detail.total} {text.stories} · {countsOf(detail, text)}</p>
      <Tone item={detail} text={text} />
      <Schemes item={detail} text={text} language={language} />
    </section>
    {detail.total > 0 && <Trend detail={detail} text={text} language={language} />}
    <section className={`${CARD} space-y-3`}>
      <h2 className="text-sm font-bold text-slate-900">{text.newest}</h2>
      {detail.stories.length === 0 && <p className="text-xs text-slate-500">{text.none}</p>}
      <ul className="divide-y divide-slate-100">
        {detail.stories.map((story) => (
          <li key={story.id} className="space-y-1 py-2 text-xs">
            {story.source_url
              ? <a href={story.source_url} target="_blank" rel="noopener noreferrer" className="break-words text-sm font-semibold text-slate-900 underline decoration-slate-300 hover:decoration-slate-700">{story.title}</a>
              : <p className="break-words text-sm font-semibold text-slate-900">{story.title}</p>}
            <p className="flex flex-wrap items-center gap-2 text-slate-600">
              <span>{dayOf(story.date, language)}{story.outlet && ` · ${story.outlet}`}{story.district_code && ` · ${story.district_code}`}</span>
              <span className={`${TAG} bg-slate-100 text-slate-700`}>{story.tone ? text[story.tone] : text.noTone}</span>
              {!story.verified && <span className={`${TAG} bg-amber-100 text-amber-900`}>{text.unverified}</span>}
            </p>
          </li>
        ))}
      </ul>
    </section>
  </div>
);

/** How the press covers each department, with a detail view for one of them. */
export const DepartmentsScreen: React.FC = () => {
  const language = useDashboardStore((store) => store.language);
  const text: Labels = language === 'mr' ? TEXT.mr : TEXT.en;
  const [days, setDays] = useState(30);
  const [code, setCode] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ key: string; list?: DepartmentList; detail?: DepartmentDetail; failed?: boolean }>({ key: '' });

  const key = `${code}|${days}|${attempt}`;
  useEffect(() => {
    let current = true;
    const request = code ? getDepartment(code, days).then((detail) => ({ detail })) : getDepartments(days).then((list) => ({ list }));
    request
      .then((found) => current && setResult({ key, ...found }))
      .catch(() => current && setResult({ key, failed: true }));
    return () => {
      current = false;
    };
  }, [code, days, key]);

  const { list, detail, failed } = result.key === key ? result : { list: undefined, detail: undefined, failed: false };
  const period = list ?? detail;
  const covered = list?.departments.filter((item) => item.total > 0) ?? [];
  const quiet = list?.departments.filter((item) => item.total === 0) ?? [];
  const nameOf = (item: DepartmentCoverage) => (language === 'mr' ? item.name_mr : item.name_en);
  const seen = period ? period.tagged + period.unknown + period.untagged : 0;
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-lg font-bold text-slate-900">{text.title}</h1>
          <p className="text-xs text-slate-600">{text.intro}</p>
        </div>
        <div role="group" aria-label={text.period} className="flex gap-1">
          {PERIODS.map((count) => (
            <button key={count} type="button" aria-pressed={days === count} onClick={() => setDays(count)} className={`${BUTTON} ${days === count ? 'border-amber-600 bg-amber-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}>
              {count} {text.days}
            </button>
          ))}
        </div>
      </header>
      {code && <button type="button" onClick={() => setCode('')} className={`${BUTTON} border-slate-300 bg-white text-slate-700 hover:bg-slate-50`}>← {text.back}</button>}
      {failed && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
          <span>{text.failed}</span>
          <button type="button" onClick={() => setAttempt(attempt + 1)} className="font-semibold underline">{text.retry}</button>
        </div>
      )}
      {!period && !failed && <p role="status" className="text-xs text-slate-500">{text.loading}</p>}
      {period && !period.tagging_enabled && <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">{text.off}</p>}
      {period && seen > 0 && (
        <p className="text-xs text-slate-600">
          {dayOf(period.start, language)} – {dayOf(period.end, language)}: {period.tagged} {text.tagged} · {period.unknown} {text.unknown} · {period.untagged} {text.untagged}
          {period.previous_untagged > 0 && ` · ${text.before}: ${period.previous_untagged}`}
        </p>
      )}
      {list && covered.length === 0 && <p className={`${CARD} text-xs text-slate-600`}>{seen === 0 ? text.noNews : text.nothing}</p>}
      {covered.length > 0 && (
        <>
          <Legend text={text} />
          <ul className="grid gap-3 lg:grid-cols-2">
            {covered.map((item) => (
              <li key={item.code} className={`${CARD} space-y-2`}>
                <div className="flex items-start justify-between gap-3">
                  <button type="button" onClick={() => setCode(item.code)} className="min-w-0 break-words text-left text-sm font-bold text-slate-900 underline decoration-slate-300 hover:decoration-slate-700">{nameOf(item)}</button>
                  <span className="shrink-0 text-xs text-slate-600"><strong className="text-sm text-slate-900">{item.total}</strong> {text.stories}</span>
                </div>
                <Tone item={item} text={text} />
                <Schemes item={item} text={text} language={language} />
              </li>
            ))}
          </ul>
          {quiet.length > 0 && <p className="text-xs text-slate-500">{text.quiet}: {quiet.map(nameOf).join(', ')}</p>}
        </>
      )}
      {detail && <Detail detail={detail} text={text} language={language} />}
    </div>
  );
};
