'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { addAnnouncement, getTracking, removeAnnouncement, type Comparison, type Place, type TrackedItem, type Tracking } from '@/api/tracking';
import { useDashboardStore } from '@/stores/dashboardStore';

const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const INPUT = 'mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-800';
const PRIMARY = 'rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50';
const TAG = 'rounded-full px-2 py-0.5 text-[11px] font-semibold';

const TEXT = {
  en: {
    title: 'Before and after', intro: 'Record an announcement to see how the tone of collected news changed after it. Equal numbers of whole days are compared, without the announcement day.',
    caution: 'A change after an announcement does not show that the announcement led to it. Other events may explain it.',
    name: 'Announcement', when: 'Announced on (Indian time)', window: 'Days to compare on each side', department: 'Department', anyDepartment: 'All departments',
    district: 'District', wholeState: 'Whole state', choose: 'Choose a district', link: 'Link (https://…)', optional: 'optional', save: 'Start tracking',
    saved: 'Saved.', loading: 'Loading…', retry: 'Try again', list: 'Announcements from the last 120 days', none: 'No announcements are tracked in this period.',
    verifiedOnly: 'These figures count verified news only.',
    by: 'Added by', source: 'Open the link', sample: 'Sample', remove: 'Remove', confirm: 'Remove this announcement from the list?',
    before: 'Before', after: 'After', stories: 'Stories', negative: 'Negative', neutral: 'Neutral', positive: 'Positive',
    running: 'Still running', daysLeft: 'Days left', soFar: 'The after figures are so far only.', few: 'Not enough data',
    fewWhy: 'Each side needs at least 5 stories with a known tone.', untagged: 'Too many stories have no department tag to compare this department.',
    better: 'Less negative after', worse: 'More negative after', same: 'No clear change',
    change: 'Change in negative share after the announcement (percentage points)', other: 'All other news in the same area, for background',
  },
  mr: {
    title: 'आधी आणि नंतर', intro: 'घोषणेनंतर गोळा केलेल्या बातम्यांचा सूर कसा बदलला ते पाहण्यासाठी घोषणा नोंदवा. घोषणेचा दिवस वगळून दोन्ही बाजूंच्या समान संख्येच्या पूर्ण दिवसांची तुलना केली जाते.',
    caution: 'घोषणेनंतर झालेला बदल त्या घोषणेमुळेच झाला असे यातून सिद्ध होत नाही. इतर घटनांमुळेही बदल झालेला असू शकतो.',
    name: 'घोषणा', when: 'घोषणेची वेळ (भारतीय वेळ)', window: 'प्रत्येक बाजूचे दिवस', department: 'विभाग', anyDepartment: 'सर्व विभाग',
    district: 'जिल्हा', wholeState: 'संपूर्ण राज्य', choose: 'जिल्हा निवडा', link: 'लिंक (https://…)', optional: 'ऐच्छिक', save: 'मागोवा सुरू करा',
    saved: 'जतन झाले.', loading: 'लोड होत आहे…', retry: 'पुन्हा प्रयत्न करा', list: 'मागील 120 दिवसांतील घोषणा', none: 'या कालावधीत कोणत्याही घोषणेचा मागोवा नाही.',
    verifiedOnly: 'या आकड्यांमध्ये फक्त पडताळलेल्या बातम्या मोजल्या आहेत.',
    by: 'नोंदवणारे', source: 'लिंक उघडा', sample: 'नमुना', remove: 'काढून टाका', confirm: 'ही घोषणा यादीतून काढायची का?',
    before: 'आधी', after: 'नंतर', stories: 'बातम्या', negative: 'नकारात्मक', neutral: 'तटस्थ', positive: 'सकारात्मक',
    running: 'कालावधी सुरू आहे', daysLeft: 'उरलेले दिवस', soFar: 'नंतरचे आकडे आतापर्यंतचेच आहेत.', few: 'पुरेशी माहिती नाही',
    fewWhy: 'प्रत्येक बाजूला सूर माहीत असलेल्या किमान 5 बातम्या हव्यात.', untagged: 'बऱ्याच बातम्यांना विभागाची खूण नसल्याने या विभागाची तुलना करता येत नाही.',
    better: 'नंतर नकारात्मकता कमी', worse: 'नंतर नकारात्मकता जास्त', same: 'स्पष्ट बदल नाही',
    change: 'घोषणेनंतर नकारात्मक वाट्यातील बदल (टक्केवारी बिंदू)', other: 'पार्श्वभूमीसाठी त्याच भागातील इतर सर्व बातम्या',
  },
};
type Labels = (typeof TEXT)['en'];

const TONES = ['negative', 'neutral', 'positive'] as const;
const messageOf = (error: unknown) => (error instanceof Error ? error.message : 'Request failed.');
const inIndia = (value: number) => new Date(value + 330 * 60_000).toISOString().slice(0, 16);
const dayOf = (value: string) => new Date(value).toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' });
const signed = (points: number) => (points > 0 ? `+${points}` : String(points));

const verdictOf = (result: Comparison, text: Labels) =>
  ({ running: text.running, not_enough_data: text.few, better: text.better, worse: text.worse, no_clear_change: text.same })[result.status];

const TONE_OF_STATUS = {
  running: 'bg-sky-100 text-sky-900', not_enough_data: 'bg-slate-200 text-slate-700', better: 'bg-emerald-100 text-emerald-900',
  worse: 'bg-rose-100 text-rose-800', no_clear_change: 'bg-amber-100 text-amber-900',
};

const Sides: React.FC<{ result: Comparison; text: Labels }> = ({ result, text }) => (
  <table className="w-full table-fixed text-left text-xs">
    <thead className="text-slate-500">
      <tr>
        <th className="w-2/5 py-1 font-medium" />
        {(['before', 'after'] as const).map((side) => (
          <th key={side} className="py-1 font-medium">
            {text[side]}
            <span className="block text-[11px] font-normal">{dayOf(result[side].start)} – {dayOf(result[side].end)}</span>
          </th>
        ))}
      </tr>
    </thead>
    <tbody className="text-slate-800">
      <tr className="border-t border-slate-100">
        <th className="py-1 font-medium">{text.stories}</th>
        <td>{result.before.total}</td>
        <td>{result.after.total}</td>
      </tr>
      {TONES.map((tone) => (
        <tr key={tone} className="border-t border-slate-100">
          <th className="py-1 font-medium">{text[tone]}</th>
          {[result.before, result.after].map((side) => (
            <td key={side.start}>
              {side.counts[tone]}
              {side.shares && <span className="text-slate-500"> ({side.shares[tone]}%)</span>}
            </td>
          ))}
        </tr>
      ))}
    </tbody>
  </table>
);

const Card: React.FC<{ item: TrackedItem; area: string; department?: string; text: Labels; busy: boolean; onRemove: () => void }> = ({
  item, area, department, text, busy, onRemove,
}) => (
  <li className={`${CARD} space-y-3 text-xs`}>
    <div className="flex flex-wrap items-center gap-2">
      <span className={`${TAG} ${TONE_OF_STATUS[item.status]}`}>{verdictOf(item, text)}</span>
      {item.sample && <span className={`${TAG} bg-slate-200 text-slate-700`}>{text.sample}</span>}
      <span className="text-slate-600">{dayOf(item.announced_at)} · {area}{department && ` · ${department}`}</span>
    </div>
    <h3 className="break-words text-sm font-semibold text-slate-900">{item.title}</h3>
    {item.status === 'running' && <p className="text-slate-700">{text.daysLeft}: {item.days_left}. {text.soFar}</p>}
    {item.reason && <p className="text-slate-700">{item.reason === 'untagged' ? text.untagged : text.fewWhy}</p>}
    {item.change_points !== null && <p className="text-slate-800">{text.change}: <strong>{signed(item.change_points)}</strong></p>}
    <Sides result={item} text={text} />
    {item.background && (
      <details className="rounded-lg bg-slate-50 p-2">
        <summary className="cursor-pointer text-slate-700">
          {text.other}: {verdictOf(item.background, text)}
          {item.background.change_points !== null && ` (${signed(item.background.change_points)})`}
        </summary>
        <Sides result={item.background} text={text} />
      </details>
    )}
    <p className="text-slate-500">{text.caution}</p>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <p className="text-slate-500">
        {text.by} {item.created_by}
        {item.source_url && /^https?:\/\//i.test(item.source_url) && <> · <a href={item.source_url} target="_blank" rel="noopener noreferrer" className="font-medium text-amber-700 underline">{text.source}</a></>}
      </p>
      {item.can_remove && <button type="button" disabled={busy} className={SECONDARY} onClick={onRemove}>{text.remove}</button>}
    </div>
  </li>
);

/** Officers record an announcement and see how the tone of the news changed after it. */
export const TrackingScreen: React.FC = () => {
  const language = useDashboardStore((store) => store.language);
  const text: Labels = language === 'mr' ? TEXT.mr : TEXT.en;
  const [data, setData] = useState<Tracking>();
  const [problem, setProblem] = useState('');
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [limits] = useState(() => ({ min: inIndia(Date.now() - 89 * 86_400_000), max: inIndia(Date.now()) }));

  const load = useCallback(() => getTracking().then(setData).catch((error) => setProblem(messageOf(error))), []);
  useEffect(() => {
    void load();
  }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
    setSaved(false);
    try {
      await action();
      return true;
    } catch (error) {
      setProblem(messageOf(error));
      return false;
    } finally {
      await load();
      setBusy(false);
    }
  };
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const element = event.currentTarget;
    const value = (name: string) => String(new FormData(element).get(name) ?? '').trim();
    const done = await run(() => addAnnouncement({
      title: value('title'), announced_at: `${value('announced_at')}:00+05:30`, window_days: Number(value('window_days')),
      department_code: value('department_code') || null, district_code: value('district_code') || null, source_url: value('source_url') || null,
    }));
    if (done) {
      element.reset();
      setSaved(true);
    }
  };

  const nameIn = (places: Place[] | undefined, code: string) => {
    const place = places?.find((entry) => entry.code === code);
    return (language === 'mr' ? place?.name_mr : place?.name_en) ?? code;
  };
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <header>
        <h1 className="text-lg font-bold text-slate-900">{text.title}</h1>
        <p className="text-xs text-slate-600">{text.intro}</p>
      </header>
      {problem && (
        <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
          <span>{problem}</span>
          {!data && <button type="button" className={SECONDARY} onClick={() => { setProblem(''); void load(); }}>{text.retry}</button>}
        </div>
      )}
      {saved && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">{text.saved}</p>}
      {!data && !problem && <p className="text-xs text-slate-500">{text.loading}</p>}
      {data && (
        <div className="grid items-start gap-4 lg:grid-cols-3">
          {data.can_create && (
            <form onSubmit={submit} className={`${CARD} grid gap-3 text-xs text-slate-600 sm:grid-cols-2 lg:grid-cols-1`}>
              <label className="sm:col-span-2 lg:col-span-1">
                {text.name}
                <input name="title" required minLength={5} maxLength={300} className={INPUT} />
              </label>
              <label>
                {text.when}
                <input name="announced_at" type="datetime-local" required min={limits.min} max={limits.max} className={INPUT} />
              </label>
              <label>
                {text.window}
                <select name="window_days" defaultValue="7" className={INPUT}>
                  {[3, 7, 14].map((days) => <option key={days} value={days}>{days}</option>)}
                </select>
              </label>
              <label>
                {text.district}
                <select name="district_code" required={!data.statewide} defaultValue={!data.statewide && data.districts.length === 1 ? data.districts[0].code : ''} className={INPUT}>
                  <option value="" disabled={!data.statewide}>{data.statewide ? text.wholeState : text.choose}</option>
                  {data.districts.map(({ code }) => <option key={code} value={code}>{nameIn(data.districts, code)}</option>)}
                </select>
              </label>
              <label>
                {text.department} ({text.optional})
                <select name="department_code" className={INPUT}>
                  <option value="">{text.anyDepartment}</option>
                  {data.departments.map(({ code }) => <option key={code} value={code}>{nameIn(data.departments, code)}</option>)}
                </select>
              </label>
              <label className="sm:col-span-2 lg:col-span-1">
                {text.link} ({text.optional})
                <input name="source_url" type="url" pattern="https?://.+" maxLength={2000} className={INPUT} />
              </label>
              <button type="submit" disabled={busy} className={`${PRIMARY} sm:col-span-2 lg:col-span-1`}>{text.save}</button>
            </form>
          )}
          <section className="min-w-0 space-y-3 lg:col-span-2">
            <h2 className="text-sm font-bold text-slate-900">{text.list}</h2>
            {data.verified_only && <p className="text-xs text-slate-600">{text.verifiedOnly}</p>}
            {data.items.length === 0 && <p className="text-xs text-slate-500">{text.none}</p>}
            <ul className="space-y-3">
              {data.items.map((item) => (
                <Card
                  key={item.id}
                  item={item}
                  area={item.district_code ? nameIn(data.districts, item.district_code) : text.wholeState}
                  department={item.department_code ? nameIn(data.departments, item.department_code) : undefined}
                  text={text}
                  busy={busy}
                  onRemove={() => { if (window.confirm(text.confirm)) void run(() => removeAnnouncement(item.id)); }}
                />
              ))}
            </ul>
          </section>
        </div>
      )}
    </div>
  );
};
