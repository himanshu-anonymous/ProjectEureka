'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  draftBrief, getBrief, getBriefs, getBriefText, reviewBrief,
  type Brief, type BriefFilters, type BriefList, type BriefPeriod, type BriefSentence, type BriefStatus, type BriefStory, type DraftOutcome,
  type Language,
} from '@/api/briefs';
import { useDashboardStore } from '@/stores/dashboardStore';

const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const INPUT = 'mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-800';
const PRIMARY = 'rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50';
const TAG = 'rounded-full px-2 py-0.5 text-[11px] font-semibold';
const NUMBER = 'font-bold text-amber-700 underline underline-offset-2';
const STATUS_STYLE = { draft: 'bg-amber-100 text-amber-900', approved: 'bg-emerald-100 text-emerald-900', rejected: 'bg-rose-100 text-rose-800' };
/** Only the brief is printed: the rest of the app clips long pages. */
const PRINT_STYLE = `
@media screen { #brief-print { display: none; } }
@media print {
  html, body { height: auto !important; overflow: visible !important; }
  body > *:not(#brief-print) { display: none !important; }
  #brief-print { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 11pt; line-height: 1.6; color: #000; }
}`;

const TEXT = {
  en: {
    title: 'Department Briefs', intro: 'A daily and weekly press brief for each department, counted from collected news. A state administrator reviews each one before it is shared.',
    loading: 'Loading…', denied: 'Only a state administrator can see department briefs.', unavailable: 'Department briefs are unavailable right now.', retry: 'Try again',
    off: 'Morning drafting is switched off. You can still draft a brief below.', none: 'No briefs yet.',
    department: 'Department', allDepartments: 'All departments', period: 'Period', allPeriods: 'Daily and weekly', daily: 'Daily', weekly: 'Weekly',
    status: 'Status', anyStatus: 'Any status', draft: 'Draft', approved: 'Approved', rejected: 'Rejected', previous: 'Previous', next: 'Next',
    draftNow: 'Draft a brief now', choose: 'Choose a department', yesterday: 'Yesterday', lastWeek: 'Last week', make: 'Draft',
    untagged: 'Not drafted: too much of the news in this period is not yet sorted by department', no_stories: 'Not drafted: there is no news about this department in this period.',
    reviewed: 'This brief is already approved, so it was not changed.', failed: 'The request failed. Please try again.', open: 'Select a brief to read it.',
    mark: 'Draft, not for sharing', rejectedMark: 'Rejected, not for sharing', collected: 'News collected until', decidedBy: 'Reviewed by',
    notSorted: 'News from this period not yet sorted by department, so possibly missing here', numbers: 'Select a number to see the stories behind it.',
    districts: 'Districts with the most stories', outlets: 'Outlets', worst: 'Most negative stories', best: 'Most positive stories', negative: 'negative',
    neutral: 'neutral', positive: 'positive', noTone: 'no tone reading', unverified: 'Unverified', verified: 'Verified', source: 'Open the source', unknown: 'District not known',
    note: 'Note (needed to reject, at least 5 characters)', approve: 'Approve', reject: 'Reject', cannotReview: 'This account cannot approve or reject briefs.',
    copyEn: 'Copy English text', copyMr: 'Copy Marathi text', print: 'Print', copied: 'Copied.', copyByHand: 'Copying is blocked here. Select the text below and copy it.',
  },
  mr: {
    title: 'विभागीय माध्यम सारांश', intro: 'गोळा झालेल्या बातम्यांवरून प्रत्येक विभागाचा दैनिक आणि साप्ताहिक माध्यम सारांश. वितरणापूर्वी राज्य प्रशासक प्रत्येक सारांश तपासतात.',
    loading: 'लोड होत आहे…', denied: 'विभागीय सारांश फक्त राज्य प्रशासक पाहू शकतात.', unavailable: 'विभागीय सारांश सध्या उपलब्ध नाहीत.', retry: 'पुन्हा प्रयत्न करा',
    off: 'रोज सकाळी मसुदा तयार करणे बंद आहे. तरीही तुम्ही खाली सारांश तयार करू शकता.', none: 'अजून एकही सारांश नाही.',
    department: 'विभाग', allDepartments: 'सर्व विभाग', period: 'कालावधी', allPeriods: 'दैनिक आणि साप्ताहिक', daily: 'दैनिक', weekly: 'साप्ताहिक',
    status: 'स्थिती', anyStatus: 'कोणतीही स्थिती', draft: 'मसुदा', approved: 'मंजूर', rejected: 'नामंजूर', previous: 'मागील', next: 'पुढील',
    draftNow: 'आत्ताच सारांश तयार करा', choose: 'विभाग निवडा', yesterday: 'काल', lastWeek: 'मागील आठवडा', make: 'तयार करा',
    untagged: 'सारांश तयार झाला नाही: या कालावधीतील बऱ्याच बातम्या अजून विभागानुसार लावलेल्या नाहीत', no_stories: 'सारांश तयार झाला नाही: या कालावधीत या विभागाबाबत बातमी नाही.',
    reviewed: 'हा सारांश आधीच मंजूर झाला आहे, त्यामुळे तो बदलला नाही.', failed: 'विनंती पूर्ण झाली नाही. कृपया पुन्हा प्रयत्न करा.', open: 'वाचण्यासाठी सारांश निवडा.',
    mark: 'मसुदा, वितरणासाठी नाही', rejectedMark: 'नामंजूर, वितरणासाठी नाही', collected: 'या वेळेपर्यंत गोळा झालेल्या बातम्या', decidedBy: 'तपासणारे',
    notSorted: 'या कालावधीतील विभागानुसार अजून न लावलेल्या (त्यामुळे येथे नसू शकणाऱ्या) बातम्या', numbers: 'आकड्यामागील बातम्या पाहण्यासाठी आकडा निवडा.',
    districts: 'सर्वाधिक बातम्या असलेले जिल्हे', outlets: 'माध्यमे', worst: 'सर्वाधिक नकारात्मक बातम्या', best: 'सर्वाधिक सकारात्मक बातम्या', negative: 'नकारात्मक',
    neutral: 'तटस्थ', positive: 'सकारात्मक', noTone: 'सूर ठरवलेला नाही', unverified: 'पडताळणी न झालेली', verified: 'पडताळणी झालेली', source: 'मूळ बातमी उघडा', unknown: 'जिल्हा माहीत नाही',
    note: 'टीप (नामंजूर करण्यासाठी आवश्यक, किमान 5 अक्षरे)', approve: 'मंजूर करा', reject: 'नामंजूर करा', cannotReview: 'या खात्यावरून सारांश मंजूर किंवा नामंजूर करता येत नाही.',
    copyEn: 'इंग्रजी मजकूर कॉपी करा', copyMr: 'मराठी मजकूर कॉपी करा', print: 'प्रिंट करा', copied: 'कॉपी झाले.', copyByHand: 'येथे कॉपी करता येत नाही. खालील मजकूर निवडून कॉपी करा.',
  },
};
type Labels = (typeof TEXT)['en'];

const statusOf = (error: unknown) => (error as { status?: number } | null)?.status;
const ERRORS_MR: Record<string, string> = {
  'Someone already reviewed this brief.': 'हा सारांश दुसऱ्या कोणी आधीच तपासला आहे.',
  'This draft was refreshed after you opened it. Read it again.': 'तुम्ही उघडल्यानंतर हा मसुदा बदलला आहे. तो पुन्हा वाचा.',
  'The demonstration account cannot approve or reject a brief.': 'प्रात्यक्षिक खात्यावरून सारांश मंजूर किंवा नामंजूर करता येत नाही.',
  'The demonstration account cannot draft a brief.': 'प्रात्यक्षिक खात्यावरून सारांश तयार करता येत नाही.',
  'Say why the brief is rejected (at least 5 characters).': 'सारांश का नामंजूर केला ते लिहा (किमान 5 अक्षरे).',
  'This brief is being drafted right now. Try again.': 'हा सारांश आत्ता तयार होत आहे. पुन्हा प्रयत्न करा.',
  'Collected news is currently unavailable.': 'गोळा झालेल्या बातम्या सध्या उपलब्ध नाहीत.',
  'Brief not found.': 'सारांश सापडला नाही.',
  'The text of this brief is unavailable.': 'या सारांशाचा मजकूर उपलब्ध नाही.',
  'Please sign in.': 'कृपया साइन इन करा.',
  'This service is unavailable.': 'ही सेवा सध्या उपलब्ध नाही.',
};
const messageOf = (error: unknown, language: Language) => {
  const message = error instanceof Error ? error.message : '';
  return (language === 'mr' ? ERRORS_MR[message] : message) || TEXT[language].failed;
};
const dayOf = (value: string, language: Language) =>
  new Date(`${value}T00:00:00+05:30`).toLocaleDateString(language === 'mr' ? 'mr-IN-u-nu-latn' : 'en-IN', { timeZone: 'Asia/Kolkata', day: 'numeric', month: 'short', year: 'numeric' });
const daysOf = (start: string, end: string, language: Language) =>
  start === end ? dayOf(start, language) : `${dayOf(start, language)} – ${dayOf(end, language)}`;

const Stories: React.FC<{ stories: BriefStory[]; districts: Brief['districts']; language: Language }> = ({ stories, districts, language }) => {
  const text: Labels = TEXT[language];
  return (
    <ul className="space-y-2">
      {stories.map((story) => (
        <li key={story.id} className="rounded-lg bg-slate-50 p-2 text-xs">
          <p className="break-words font-medium text-slate-900">{story.title}</p>
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-slate-600">
            {!story.verified && <span className={`${TAG} bg-amber-100 text-amber-900`}>{text.unverified}</span>}
            <span>{story.tone ? text[story.tone] : text.noTone}</span>
            <span>{dayOf(story.date, language)}</span>
            <span>{(story.district_code && districts[story.district_code]?.[language]) || text.unknown}</span>
            {story.outlet && <span className="break-all">{story.outlet}</span>}
            {/^https?:\/\//i.test(story.source_url ?? '') && (
              <a href={story.source_url as string} target="_blank" rel="noopener noreferrer" className="font-medium text-amber-700 underline">{text.source}</a>
            )}
          </p>
        </li>
      ))}
    </ul>
  );
};

/** A sentence whose numbers each open the stories that were counted. */
const Sentence: React.FC<{ sentence: BriefSentence; language: Language; onOpen: (name: string, ids: string[]) => void }> = ({ sentence, language, onOpen }) => (
  <p className="text-sm leading-relaxed text-slate-900" lang={language}>
    {sentence.template[language].split(/\{(\w+)\}/).map((part, index) => {
      if (index % 2 === 0) return part;
      const value = Math.abs(sentence.numbers[part]);
      const ids = sentence.links[part];
      return ids?.length ? <button key={index} type="button" className={NUMBER} onClick={() => onOpen(part, ids)}>{value}</button> : <span key={index}>{value}</span>;
    })}
  </p>
);

const BriefView: React.FC<{ id: string; language: Language; onReviewed: () => void }> = ({ id, language, onReviewed }) => {
  const text: Labels = TEXT[language];
  const [brief, setBrief] = useState<Brief>();
  const [problem, setProblem] = useState<unknown>();
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [opened, setOpened] = useState<{ place: string; ids: string[] }>();
  const [shared, setShared] = useState('');
  const [copied, setCopied] = useState<{ done: boolean; text: string }>();

  const load = useCallback(() => getBrief(id).then(setBrief).catch(setProblem), [id]);
  useEffect(() => {
    void load();
  }, [load]);
  const approved = brief?.status === 'approved';
  useEffect(() => {
    if (approved) getBriefText(id, language).then(setShared).catch(setProblem);
  }, [approved, id, language]);

  const decide = async (decision: 'approve' | 'reject') => {
    setBusy(true);
    setProblem(undefined);
    try {
      setBrief(await reviewBrief(id, decision, note.trim(), brief!.content.collected_until));
    } catch (error) {
      setProblem(error);
      await load();
    }
    setBusy(false);
    onReviewed();
  };
  const copy = async (lang: Language) => {
    setCopied(undefined);
    setProblem(undefined);
    let value = '';
    try {
      value = await getBriefText(id, lang);
      await navigator.clipboard.writeText(value);
      setCopied({ done: true, text: value });
    } catch (error) {
      if (value) setCopied({ done: false, text: value });
      else setProblem(error);
    }
  };

  const failure = problem ? messageOf(problem, language) : '';
  if (!brief) return <p role={failure ? 'alert' : undefined} className="text-xs text-slate-500">{failure || text.loading}</p>;
  const { content, districts } = brief;
  const byId = new Map(content.stories.map((story) => [story.id, story]));
  const current = content.stories.filter((story) => story.date >= content.start && story.date <= content.end);
  const nameOf = (code: string) => districts[code]?.[language] ?? code;
  const mark = brief.status === 'rejected' ? text.rejectedMark : text.mark;
  const toggle = (place: string, ids: string[]) => setOpened(opened?.place === place ? undefined : { place, ids });
  const behind = (place: string) => opened?.place === place && (
    <Stories stories={opened.ids.flatMap((storyId) => byId.get(storyId) ?? [])} districts={districts} language={language} />
  );
  const counted = (place: string, label: string, stories: BriefStory[]) => (
    <li key={place} className="space-y-1">
      <button type="button" className="text-left text-xs text-slate-800" onClick={() => toggle(place, stories.map((story) => story.id))}>
        {label}: <span className={NUMBER}>{stories.length}</span>
      </button>
      {behind(place)}
    </li>
  );

  return (
    <article className={`${CARD} min-w-0 space-y-4`}>
      {!approved && <p className="rounded-lg border-2 border-dashed border-rose-300 bg-rose-50 p-2 text-center text-sm font-bold text-rose-800">{mark}</p>}
      <header className="space-y-1">
        <h2 className="text-base font-bold text-slate-900">{language === 'mr' ? brief.department_mr : brief.department_en}</h2>
        <p className="text-xs text-slate-600">{text[brief.period]} · {daysOf(brief.start_date, brief.end_date, language)}</p>
        <p className="text-xs text-slate-500">
          {text.collected}: {new Date(content.collected_until).toLocaleString(language === 'mr' ? 'mr-IN-u-nu-latn' : 'en-IN', { timeZone: 'Asia/Kolkata' })}
        </p>
        {brief.reviewed_by && <p className="text-xs text-slate-500">{text.decidedBy}: {brief.reviewed_by}{brief.review_note && ` · ${brief.review_note}`}</p>}
        {content.totals.untagged_in_period > 0 && <p className="text-xs text-amber-800">{text.notSorted}: {content.totals.untagged_in_period}</p>}
      </header>
      <p className="text-[11px] text-slate-500">{text.numbers}</p>
      <div className="grid gap-4 xl:grid-cols-2">
        {(['en', 'mr'] as const).map((lang) => (
          <section key={lang} className="space-y-2">
            <h3 className="text-xs font-semibold uppercase text-slate-500">{lang === 'en' ? 'English' : 'मराठी'}</h3>
            {content.sentences.map((sentence) => {
              const place = `${lang}:${sentence.key}:`;
              return (
                <div key={sentence.key} className="space-y-2">
                  <Sentence sentence={sentence} language={lang} onOpen={(name, ids) => toggle(place + name, ids)} />
                  {opened?.place.startsWith(place) && behind(opened.place)}
                </div>
              );
            })}
          </section>
        ))}
      </div>
      {content.districts.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-sm font-bold text-slate-900">{text.districts}</h3>
          <ul className="space-y-1">
            {content.districts.map(({ district_code }) =>
              counted(district_code, nameOf(district_code), current.filter((story) => story.district_code === district_code)))}
          </ul>
        </section>
      )}
      {content.outlets.length > 0 && (
        <section className="space-y-1">
          <h3 className="text-sm font-bold text-slate-900">{text.outlets}</h3>
          <ul className="space-y-1">
            {content.outlets.map(({ name }) => counted(`outlet:${name}`, name, current.filter((story) => story.outlet === name)))}
          </ul>
        </section>
      )}
      {([['worst', content.worst], ['best', content.best]] as const).map(([key, stories]) => stories.length > 0 && (
        <section key={key} className="space-y-2">
          <h3 className="text-sm font-bold text-slate-900">{text[key]}</h3>
          <Stories stories={stories} districts={districts} language={language} />
        </section>
      ))}

      {failure && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{failure}</p>}
      {brief.status === 'draft' && !brief.can_review && <p className="text-xs text-slate-600">{text.cannotReview}</p>}
      {brief.can_review && (
        <div className="space-y-2">
          <textarea aria-label={text.note} placeholder={text.note} value={note} onChange={(event) => setNote(event.target.value)} rows={2} maxLength={1000} className={INPUT} />
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} className={PRIMARY} onClick={() => decide('approve')}>{text.approve}</button>
            <button type="button" disabled={busy || note.trim().length < 5} className={SECONDARY} onClick={() => decide('reject')}>{text.reject}</button>
          </div>
        </div>
      )}
      {approved && (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <button type="button" className={PRIMARY} onClick={() => copy('en')}>{text.copyEn}</button>
            <button type="button" className={PRIMARY} onClick={() => copy('mr')}>{text.copyMr}</button>
            <button type="button" disabled={!shared} className={SECONDARY} onClick={() => window.print()}>{text.print}</button>
          </div>
          {copied && <p role="status" className="text-xs text-slate-700">{copied.done ? text.copied : text.copyByHand}</p>}
          {copied && !copied.done && <textarea readOnly aria-label={text.copyByHand} value={copied.text} rows={10} className={INPUT} />}
        </div>
      )}
      {createPortal(
        <div id="brief-print">
          <style>{PRINT_STYLE}</style>
          {approved ? shared : mark}
        </div>,
        document.body,
      )}
    </article>
  );
};

/** State administrators read, review and share the department briefs here. */
export const BriefsScreen: React.FC = () => {
  const language: Language = useDashboardStore((store) => store.language) === 'mr' ? 'mr' : 'en';
  const text: Labels = TEXT[language];
  const [filters, setFilters] = useState<BriefFilters>({ period: '', department: '', status: '', page: 1 });
  const [data, setData] = useState<BriefList>();
  const [failure, setFailure] = useState<'denied' | 'unavailable'>();
  const [selected, setSelected] = useState<string>();
  const [outcome, setOutcome] = useState<{ result?: DraftOutcome; error?: unknown }>({});
  const [busy, setBusy] = useState(false);
  const [drafts, setDrafts] = useState(0);

  const load = useCallback(() => getBriefs(filters)
    .then((list) => {
      setData(list);
      setFailure(undefined);
    })
    .catch((error) => setFailure(statusOf(error) === 403 ? 'denied' : 'unavailable')), [filters]);
  useEffect(() => {
    void load();
  }, [load]);

  const narrow = (change: BriefFilters) => setFilters({ ...filters, page: 1, ...change });
  const make = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setOutcome({});
    try {
      const result = await draftBrief(String(form.get('department')), String(form.get('period')) as BriefPeriod);
      setOutcome({ result });
      if (result.id) setSelected(result.id);
      // An open brief is read again, because drafting may have refreshed it.
      setDrafts((count) => count + 1);
      await load();
    } catch (error) {
      setOutcome({ error });
    }
    setBusy(false);
  };

  const { result, error } = outcome;
  const said = error ? messageOf(error, language)
    : result?.reason === 'untagged' ? `${text.untagged} (${result.untagged}/${result.collected}).`
      : result?.reason ? text[result.reason] : '';
  const departments = data?.departments.map((entry) => <option key={entry.code} value={entry.code}>{entry[language]}</option>);
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <header>
        <h1 className="text-lg font-bold text-slate-900">{text.title}</h1>
        <p className="text-xs text-slate-600">{text.intro}</p>
      </header>
      {failure && (
        <div role="alert" className="space-y-2 rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">
          <p>{text[failure]}</p>
          {failure === 'unavailable' && <button type="button" className={SECONDARY} onClick={() => void load()}>{text.retry}</button>}
        </div>
      )}
      {!data && !failure && <p className="text-xs text-slate-500">{text.loading}</p>}
      {data && failure !== 'denied' && (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
          <div className="min-w-0 space-y-4">
            {!data.enabled && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">{text.off}</p>}
            <section className={`${CARD} space-y-3 text-xs text-slate-600`}>
              <label className="block">
                {text.department}
                <select value={filters.department} onChange={(event) => narrow({ department: event.target.value })} className={INPUT}>
                  <option value="">{text.allDepartments}</option>
                  {departments}
                </select>
              </label>
              <div className="grid grid-cols-2 gap-2">
                <label>
                  {text.period}
                  <select value={filters.period} onChange={(event) => narrow({ period: event.target.value as BriefPeriod | '' })} className={INPUT}>
                    <option value="">{text.allPeriods}</option>
                    <option value="daily">{text.daily}</option>
                    <option value="weekly">{text.weekly}</option>
                  </select>
                </label>
                <label>
                  {text.status}
                  <select value={filters.status} onChange={(event) => narrow({ status: event.target.value as BriefStatus | '' })} className={INPUT}>
                    <option value="">{text.anyStatus}</option>
                    <option value="draft">{text.draft}</option>
                    <option value="approved">{text.approved}</option>
                    <option value="rejected">{text.rejected}</option>
                  </select>
                </label>
              </div>
              {data.items.length === 0 && <p>{text.none}</p>}
              <ul className="space-y-2">
                {data.items.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      aria-current={item.id === selected}
                      onClick={() => setSelected(item.id)}
                      className={`w-full rounded-lg border p-2 text-left ${item.id === selected ? 'border-amber-500 bg-amber-50' : 'border-slate-200'}`}
                    >
                      <span className="block font-semibold text-slate-900">{language === 'mr' ? item.department_mr : item.department_en}</span>
                      <span className="mr-2">{text[item.period]} · {daysOf(item.start_date, item.end_date, language)}</span>
                      <span className={`${TAG} ${STATUS_STYLE[item.status]}`}>{text[item.status]}</span>
                    </button>
                  </li>
                ))}
              </ul>
              {(data.page > 1 || data.has_next) && (
                <div className="flex justify-between">
                  <button type="button" disabled={data.page <= 1} className={SECONDARY} onClick={() => narrow({ page: data.page - 1 })}>{text.previous}</button>
                  <button type="button" disabled={!data.has_next} className={SECONDARY} onClick={() => narrow({ page: data.page + 1 })}>{text.next}</button>
                </div>
              )}
            </section>
            {data.can_draft && <form onSubmit={make} className={`${CARD} space-y-3 text-xs text-slate-600`}>
              <h2 className="text-sm font-bold text-slate-900">{text.draftNow}</h2>
              <label className="block">
                {text.department}
                <select name="department" required defaultValue="" className={INPUT}>
                  <option value="" disabled>{text.choose}</option>
                  {departments}
                </select>
              </label>
              <label className="block">
                {text.period}
                <select name="period" className={INPUT}>
                  <option value="daily">{text.yesterday}</option>
                  <option value="weekly">{text.lastWeek}</option>
                </select>
              </label>
              <button type="submit" disabled={busy} className={PRIMARY}>{text.make}</button>
              {said && <p role="status" className="text-slate-800">{said}</p>}
            </form>}
          </div>
          {selected
            ? <BriefView key={`${selected}:${drafts}`} id={selected} language={language} onReviewed={() => void load()} />
            : <p className="text-xs text-slate-500">{text.open}</p>}
        </div>
      )}
    </div>
  );
};
