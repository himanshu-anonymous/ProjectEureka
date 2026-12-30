'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { answerRumour, getRumours, reportRumour, type RumourReport, type Rumours } from '@/api/endpoints';
import { useDashboardStore } from '@/stores/dashboardStore';

const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const INPUT = 'mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-800';
const PRIMARY = 'rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50';
const TAG = 'rounded-full px-2 py-0.5 text-[11px] font-semibold';

const TEXT = {
  en: {
    title: 'Report a rumour', intro: 'A report starts a 90-minute clock. The District Collector or a state administrator answers it.',
    claim: 'What is being said? Write the claim as people share it', district: 'District', choose: 'Choose a district', seen: 'Where did you see it?',
    link: 'Link (https://…)', details: 'Anything that helps to check it', optional: 'optional', privacy: 'Leave out phone numbers and names of private people.',
    send: 'Report', sent: 'Reported. The 90 minutes have started.', loading: 'Loading…', reports: 'Reports from the last 30 days', none: 'No reports yet.',
    by: 'Reported by', answerBy: 'Answer by', late: 'Late', open: 'Waiting for an answer', false: 'False', true: 'True', sample: 'Sample', source: 'Open the link',
    reply: 'The facts, and how you know them (at least 10 characters)', isFalse: 'It is false', isTrue: 'It is true',
    checks: 'Recent fact-checks', checksHint: 'Published by fact-check sites. Report one only if it is spreading in your district.', use: 'Use this claim',
    whatsapp: 'WhatsApp', facebook: 'Facebook', instagram: 'Instagram', x: 'X', youtube: 'YouTube', telegram: 'Telegram', news: 'News', in_person: 'In person', other: 'Somewhere else',
  },
  mr: {
    title: 'अफवा कळवा', intro: 'नोंद होताच 90 मिनिटांची मुदत सुरू होते. जिल्हाधिकारी किंवा राज्य प्रशासक उत्तर देतात.',
    claim: 'काय सांगितले जात आहे? दावा लोक पसरवतात तसाच लिहा', district: 'जिल्हा', choose: 'जिल्हा निवडा', seen: 'तुम्ही हे कुठे पाहिले?',
    link: 'लिंक (https://…)', details: 'तपासणीसाठी उपयोगी माहिती', optional: 'ऐच्छिक', privacy: 'फोन नंबर आणि खासगी व्यक्तींची नावे लिहू नका.',
    send: 'नोंदवा', sent: 'नोंद झाली. 90 मिनिटांची मुदत सुरू झाली आहे.', loading: 'लोड होत आहे…', reports: 'मागील 30 दिवसांतील नोंदी', none: 'अजून नोंद नाही.',
    by: 'नोंदवणारे', answerBy: 'उत्तराची मुदत', late: 'उशीर', open: 'उत्तराची प्रतीक्षा', false: 'खोटे', true: 'खरे', sample: 'नमुना', source: 'लिंक उघडा',
    reply: 'वस्तुस्थिती आणि तिचा आधार (किमान 10 अक्षरे)', isFalse: 'हे खोटे आहे', isTrue: 'हे खरे आहे',
    checks: 'अलीकडील तथ्य पडताळणी', checksHint: 'तथ्य पडताळणी संकेतस्थळांनी प्रकाशित केलेले. तुमच्या जिल्ह्यात पसरत असेल तरच नोंदवा.', use: 'हा दावा वापरा',
    whatsapp: 'WhatsApp', facebook: 'Facebook', instagram: 'Instagram', x: 'X', youtube: 'YouTube', telegram: 'Telegram', news: 'बातम्या', in_person: 'प्रत्यक्ष', other: 'इतर ठिकाणी',
  },
};
type Labels = (typeof TEXT)['en'];

const PLACES = ['whatsapp', 'facebook', 'instagram', 'x', 'youtube', 'telegram', 'news', 'in_person', 'other'] as const;
const messageOf = (error: unknown) => (error instanceof Error ? error.message : 'Request failed.');
const timeOf = (value: string) =>
  new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' });

const Report: React.FC<{
  report: RumourReport;
  district: string;
  text: Labels;
  canAnswer: boolean;
  onAnswer: (verdict: 'false' | 'true', answer: string) => Promise<unknown>;
}> = ({ report, district, text, canAnswer, onAnswer }) => {
  const [answer, setAnswer] = useState('');
  const [busy, setBusy] = useState(false);
  const send = async (verdict: 'false' | 'true') => {
    setBusy(true);
    await onAnswer(verdict, answer.trim());
    setBusy(false);
  };
  return (
    <li className="space-y-2 rounded-lg bg-slate-50 p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span className={`${TAG} ${report.open ? 'bg-amber-100 text-amber-900' : 'bg-emerald-100 text-emerald-900'}`}>
          {report.verdict ? text[report.verdict] : text.open}
        </span>
        {report.late && <span className={`${TAG} bg-rose-100 text-rose-800`}>{text.late}</span>}
        {report.sample && <span className={`${TAG} bg-slate-200 text-slate-700`}>{text.sample}</span>}
        <span className="text-slate-600">{district} · {text[report.seen_on as keyof Labels]}</span>
      </div>
      <p className="break-words text-sm font-semibold text-slate-900">{report.claim}</p>
      {report.details && <p className="break-words text-slate-700">{report.details}</p>}
      <p className="text-slate-500">
        {text.by} {report.reported_by}, {timeOf(report.reported_at)}
        {report.open && <> · {text.answerBy} {timeOf(report.answer_by)}</>}
        {report.link && <> · <a href={report.link} target="_blank" rel="noopener noreferrer" className="font-medium text-amber-700 underline">{text.source}</a></>}
      </p>
      {report.answer && <p className="break-words border-l-2 border-emerald-400 pl-2 text-slate-800">{report.answer}</p>}
      {report.open && canAnswer && (
        <div className="space-y-2">
          <textarea aria-label={text.reply} placeholder={text.reply} value={answer} onChange={(event) => setAnswer(event.target.value)} rows={2} maxLength={2000} className={INPUT} />
          <div className="flex gap-2">
            <button type="button" disabled={busy || answer.trim().length < 10} className={PRIMARY} onClick={() => send('false')}>{text.isFalse}</button>
            <button type="button" disabled={busy || answer.trim().length < 10} className={SECONDARY} onClick={() => send('true')}>{text.isTrue}</button>
          </div>
        </div>
      )}
    </li>
  );
};

/** Officers report a rumour here, and the collector or state administrator answers it. */
export const RumourDesk: React.FC = () => {
  const language = useDashboardStore((store) => store.language);
  const text: Labels = language === 'mr' ? TEXT.mr : TEXT.en;
  const [data, setData] = useState<Rumours>();
  const [problem, setProblem] = useState('');
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const form = useRef<HTMLFormElement>(null);

  const load = useCallback(() => getRumours().then(setData).catch((error) => setProblem(messageOf(error))), []);
  useEffect(() => {
    void load();
  }, [load]);

  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
    setSent(false);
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
    const done = await run(() => reportRumour({
      claim: value('claim'), district_code: value('district_code'), seen_on: value('seen_on'), link: value('link') || null, details: value('details'),
    }));
    if (done) {
      element.reset();
      setSent(true);
    }
  };
  const fill = (name: string, value: string) => {
    const field = form.current?.elements.namedItem(name);
    if (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement) field.value = value;
  };
  const use = (item: Rumours['suggestions'][number]) => {
    fill('claim', item.title.slice(0, 500));
    fill('link', item.url ?? '');
    form.current?.scrollIntoView({ behavior: 'smooth' });
  };

  const nameOf = (code: string) => {
    const district = data?.districts.find((entry) => entry.code === code);
    return (language === 'mr' ? district?.name_mr : district?.name_en) ?? code;
  };
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <header>
        <h1 className="text-lg font-bold text-slate-900">{text.title}</h1>
        <p className="text-xs text-slate-600">{text.intro}</p>
      </header>
      {problem && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{problem}</p>}
      {sent && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">{text.sent}</p>}
      {!data && !problem && <p className="text-xs text-slate-500">{text.loading}</p>}
      {data && (
        <div className="grid items-start gap-4 lg:grid-cols-2">
          <div className="space-y-4">
            <form ref={form} onSubmit={submit} className={`${CARD} grid gap-3 text-xs text-slate-600 sm:grid-cols-2`}>
              <label className="sm:col-span-2">
                {text.claim}
                <textarea name="claim" required minLength={10} maxLength={500} rows={3} className={INPUT} />
              </label>
              <label>
                {text.district}
                <select name="district_code" required defaultValue={data.districts.length === 1 ? data.districts[0].code : ''} className={INPUT}>
                  <option value="" disabled>{text.choose}</option>
                  {data.districts.map(({ code }) => <option key={code} value={code}>{nameOf(code)}</option>)}
                </select>
              </label>
              <label>
                {text.seen}
                <select name="seen_on" className={INPUT}>
                  {PLACES.map((place) => <option key={place} value={place}>{text[place]}</option>)}
                </select>
              </label>
              <label className="sm:col-span-2">
                {text.link} ({text.optional})
                <input name="link" type="url" pattern="https?://.+" maxLength={2000} className={INPUT} />
              </label>
              <label className="sm:col-span-2">
                {text.details} ({text.optional})
                <textarea name="details" maxLength={1000} rows={2} className={INPUT} />
              </label>
              <p className="sm:col-span-2">{text.privacy}</p>
              <button type="submit" disabled={busy} className={`${PRIMARY} sm:col-span-2`}>{text.send}</button>
            </form>
            {data.suggestions.length > 0 && (
              <section className={`${CARD} space-y-2`}>
                <h2 className="text-sm font-bold text-slate-900">{text.checks}</h2>
                <p className="text-xs text-slate-600">{text.checksHint}</p>
                <ul className="space-y-2">
                  {data.suggestions.map((item) => (
                    <li key={item.url ?? item.title} className="flex items-start justify-between gap-3 text-xs text-slate-800">
                      <span className="min-w-0 break-words">{item.title} <span className="text-slate-500">({item.outlet})</span></span>
                      <button type="button" className={`${SECONDARY} shrink-0`} onClick={() => use(item)}>{text.use}</button>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
          <section className={`${CARD} space-y-3`}>
            <h2 className="text-sm font-bold text-slate-900">{text.reports}</h2>
            {data.reports.length === 0 && <p className="text-xs text-slate-500">{text.none}</p>}
            <ul className="space-y-3">
              {data.reports.map((report) => (
                <Report
                  key={report.id}
                  report={report}
                  district={nameOf(report.district_code)}
                  text={text}
                  canAnswer={data.can_answer}
                  onAnswer={(verdict, answer) => run(() => answerRumour(report.id, verdict, answer))}
                />
              ))}
            </ul>
          </section>
        </div>
      )}
    </div>
  );
};
