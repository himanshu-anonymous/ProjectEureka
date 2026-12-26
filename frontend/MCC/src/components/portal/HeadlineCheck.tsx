'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { drawHeadlineChecks, getHeadlineChecks, saveHeadlineCheck, type HeadlineAnswer, type HeadlineChecks } from '@/api/endpoints';
import { MAHARASHTRA_36_DISTRICTS } from '@/lib/liveEndpoints';

const TONES = ['negative', 'neutral', 'positive', 'unsure'] as const;
const PLACES = ['state', 'outside', 'unsure'] as const;
const CHOICE = 'rounded-lg border px-2.5 py-2 text-xs font-medium cursor-pointer';
const chosen = (active: boolean) => `${CHOICE} ${active ? 'border-amber-600 bg-amber-600 text-white' : 'border-slate-300 bg-white text-slate-800 hover:bg-amber-50'}`;

const TEXT = {
  en: {
    intro: 'Read the headline and choose its district and tone. The program’s own answer stays hidden, so your answer is independent.',
    waiting: (have: number, need: number) => `The check needs ${need} headlines the program has never seen. ${have} have been collected so far.`,
    start: (need: number) => `Choose ${need} headlines at random`, progress: (done: number, total: number) => `${done} of ${total} checked`,
    district: 'Which district is it about?', tone: 'What is the tone for the public?', save: 'Save and show the next', back: 'Change my last answer', source: 'Open the source',
    state: 'Whole state', outside: 'Outside Maharashtra', unsure: 'Not sure', negative: 'Negative', neutral: 'Neutral', positive: 'Positive', loading: 'Loading…',
    done: 'All headlines are checked', toneRight: 'Tone was right', opposite: 'Tone was the opposite', named: 'District was right when one was given', found: 'District stories given the right district',
    basis: (tone: number, district: number, people: number, day: string) => `Based on ${tone} tone and ${district} district answers from ${people} officer(s), finished ${day}. “Not sure” answers are left out.`,
  },
  mr: {
    intro: 'बातमी वाचा आणि तिचा जिल्हा व सूर निवडा. तुमचे उत्तर स्वतंत्र राहावे म्हणून प्रणालीचे उत्तर दाखवले जात नाही.',
    waiting: (have: number, need: number) => `या तपासणीसाठी प्रणालीने कधीही न पाहिलेल्या ${need} बातम्या हव्यात. आतापर्यंत ${have} जमा झाल्या आहेत.`,
    start: (need: number) => `यादृच्छिक ${need} बातम्या निवडा`, progress: (done: number, total: number) => `${total} पैकी ${done} तपासल्या`,
    district: 'ही बातमी कोणत्या जिल्ह्याची आहे?', tone: 'जनतेच्या दृष्टीने बातमीचा सूर कोणता?', save: 'जतन करा व पुढील दाखवा', back: 'माझे मागील उत्तर बदला', source: 'मूळ स्रोत उघडा',
    state: 'संपूर्ण राज्य', outside: 'महाराष्ट्राबाहेर', unsure: 'खात्री नाही', negative: 'नकारात्मक', neutral: 'तटस्थ', positive: 'सकारात्मक', loading: 'लोड होत आहे…',
    done: 'सर्व बातम्या तपासल्या', toneRight: 'सूर बरोबर', opposite: 'सूर अगदी उलट', named: 'जिल्हा दिला तेव्हा तो बरोबर', found: 'जिल्ह्याच्या बातम्यांना बरोबर जिल्हा मिळाला',
    basis: (tone: number, district: number, people: number, day: string) => `${people} अधिकाऱ्यांची ${tone} सूर व ${district} जिल्हा उत्तरे, ${day} रोजी पूर्ण. “खात्री नाही” उत्तरे वगळली आहेत.`,
  },
};

const messageOf = (error: unknown) => (error instanceof Error ? error.message : 'Request failed.');

/** One headline at a time, tagged by an officer to measure how often the program is right. */
export const HeadlineCheck: React.FC<{ language: string }> = ({ language }) => {
  const text = language === 'mr' ? TEXT.mr : TEXT.en;
  const [checks, setChecks] = useState<HeadlineChecks>();
  const [last, setLast] = useState<HeadlineChecks['next']>(null);
  const [redo, setRedo] = useState(false);
  const [answer, setAnswer] = useState<Partial<HeadlineAnswer>>({});
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');

  const load = useCallback(() => getHeadlineChecks().then(setChecks).catch((error) => setProblem(messageOf(error))), []);
  useEffect(() => {
    void load();
  }, [load]);

  const headline = redo ? last : checks?.next;
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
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
  const save = async () => {
    const { district, tone } = answer;
    if (!headline || !district || !tone) return;
    if (await run(() => saveHeadlineCheck(headline.id, { district, tone }))) {
      setLast(headline);
      setRedo(false);
      setAnswer({});
    }
  };

  return (
    <section className="max-w-3xl space-y-4 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <p className="text-xs text-slate-700">{text.intro}</p>
      {problem && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{problem}</p>}
      {!checks && !problem && <p className="text-xs text-slate-600">{text.loading}</p>}
      {checks?.total === 0 && (
        <div className="space-y-3">
          <p className="text-sm text-slate-800">{text.waiting(checks.available ?? 0, checks.size)}</p>
          <button type="button" disabled={busy || (checks.available ?? 0) < checks.size} onClick={() => run(drawHeadlineChecks)} className={`${chosen(true)} disabled:opacity-50`}>
            {text.start(checks.size)}
          </button>
        </div>
      )}
      {checks && checks.total > 0 && (
        <div>
          <p className="text-xs font-semibold text-slate-800" aria-live="polite">{text.progress(checks.done, checks.total)}</p>
          <progress value={checks.done} max={checks.total} aria-label={text.progress(checks.done, checks.total)} className="h-2 w-full appearance-none overflow-hidden rounded-full bg-slate-200 [&::-moz-progress-bar]:bg-amber-600 [&::-webkit-progress-bar]:bg-slate-200 [&::-webkit-progress-value]:bg-amber-600" />
        </div>
      )}
      {headline && (
        <>
          <article className="space-y-1 rounded-lg bg-slate-50 p-4">
            <p className="text-[11px] text-slate-600">{[headline.outlet, new Date(headline.published_at).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata' })].filter(Boolean).join(' · ')}</p>
            <h2 className="text-base font-bold text-slate-900">{headline.title}</h2>
            {headline.summary !== headline.title && <p className="text-xs text-slate-700">{headline.summary}</p>}
            {headline.source_url?.startsWith('https://') && (
              <a href={headline.source_url} target="_blank" rel="noopener noreferrer" className="text-xs font-medium text-amber-800 underline">{text.source}</a>
            )}
          </article>
          <fieldset className="space-y-2">
            <legend className="text-xs font-bold text-slate-800">{text.district}</legend>
            <div className="flex flex-wrap gap-1.5">
              {PLACES.map((place) => (
                <button key={place} type="button" aria-pressed={answer.district === place} onClick={() => setAnswer({ ...answer, district: place })} className={chosen(answer.district === place)}>{text[place]}</button>
              ))}
            </div>
            <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
              {MAHARASHTRA_36_DISTRICTS.map((district) => (
                <button key={district.code} type="button" aria-pressed={answer.district === district.code} onClick={() => setAnswer({ ...answer, district: district.code })} className={chosen(answer.district === district.code)}>
                  {language === 'mr' ? district.nameMr : district.name}
                </button>
              ))}
            </div>
          </fieldset>
          <fieldset className="space-y-2">
            <legend className="text-xs font-bold text-slate-800">{text.tone}</legend>
            <div className="flex flex-wrap gap-1.5">
              {TONES.map((tone) => (
                <button key={tone} type="button" aria-pressed={answer.tone === tone} onClick={() => setAnswer({ ...answer, tone })} className={chosen(answer.tone === tone)}>{text[tone]}</button>
              ))}
            </div>
          </fieldset>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy || !answer.district || !answer.tone} onClick={save} className={`${chosen(true)} disabled:opacity-50`}>{text.save}</button>
            {last && !redo && (
              <button type="button" disabled={busy} onClick={() => { setRedo(true); setAnswer({}); }} className={chosen(false)}>{text.back}</button>
            )}
          </div>
        </>
      )}
      {checks?.result && (
        <div className="space-y-2">
          <h2 className="text-sm font-bold text-slate-900">{text.done}</h2>
          <dl className="grid gap-2 sm:grid-cols-2">
            {[
              [text.toneRight, checks.result.tone.right, '%'],
              [text.opposite, checks.result.tone.opposite, ` / ${checks.result.tone.checked}`],
              [text.named, checks.result.district.right_when_named, '%'],
              [text.found, checks.result.district.found, '%'],
            ].map(([label, value, unit]) => (
              <div key={label} className="rounded-lg bg-slate-50 p-3">
                <dt className="text-xs text-slate-700">{label}</dt>
                <dd className="text-lg font-bold text-slate-900">{value === null ? '–' : `${value}${unit}`}</dd>
              </div>
            ))}
          </dl>
          <p className="text-[11px] text-slate-600">
            {text.basis(checks.result.tone.checked, checks.result.district.checked, checks.result.checked_by, new Date(checks.result.finished_at).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata' }))}
          </p>
        </div>
      )}
    </section>
  );
};
