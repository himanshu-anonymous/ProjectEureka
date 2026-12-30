'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  addVerificationOfficer,
  addVerificationProof,
  getVerificationHistory,
  getVerificationItems,
  getVerificationOfficers,
  getVerificationRights,
  openVerificationCase,
  publishVerificationCase,
  recheckVerificationCase,
  removeVerificationOfficer,
  removeVerificationProof,
  verificationProofUrl,
  withdrawVerificationCase,
  type VerificationCase,
  type VerificationItem,
  type VerificationRights,
  type VerificationStatus,
} from '@/api/endpoints';
import { useDashboardStore } from '@/stores/dashboardStore';
import { HeadlineCheck } from './HeadlineCheck';

const STATES: VerificationStatus[] = ['UNVERIFIED', 'VERIFIED', 'DISPUTED'];
const CARD = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm';
const INPUT = 'w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-800';
const PRIMARY = 'rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white hover:bg-amber-700 disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50';
const RESULT_STYLE = { pass: 'text-emerald-700', warn: 'text-amber-800', fail: 'text-rose-700' };

const TEXT = {
  en: {
    title: 'Verification desk', intro: 'A status changes only after proof is added and rechecked.', loading: 'Loading…', search: 'Search headlines',
    UNVERIFIED: 'Unverified', VERIFIED: 'Verified', DISPUTED: 'Disputed', none: 'Nothing here.', pick: 'Choose an item from the list.',
    notOfficer: 'You are not on the list of verification officers. Ask a state administrator to add you.', source: 'Open the source',
    step1: '1. Choose the new status', step2: '2. Add proof', step3: '3. Recheck', step4: '4. Publish', reason: 'Reason (at least 10 characters)',
    open: 'Start', add: 'Add proof', recheck: 'Recheck the proofs', publish: 'Set status to', withdraw: 'Cancel this case', remove: 'Remove', file: 'Open file',
    eye: 'I looked at every warning myself.', opened: 'case open', history: 'Earlier changes', needProof: 'Add at least one proof first.',
    kind: 'Type of proof', document: 'Official paper (PDF)', image: 'Photo, scan or screenshot', link: 'Web link', reference: 'Order or letter number',
    statement: 'Statement from an official', quote: 'The exact line that proves it', issuer: 'Issued by', number: 'Order or letter number', contact: 'Name and post of the person',
    date: 'Date', url: 'Link (https://…)', upload: 'File, up to 10 MB', optional: 'optional', pass: 'Passed', warn: 'Check', fail: 'Failed',
    officers: 'Verification officers', officerHint: 'Only the officers listed here can change a verification status.', username: 'Officer username', addOfficer: 'Add officer', published: 'published', withdrawn: 'cancelled', proofView: 'Verify content', checkView: 'Check 200 headlines',
  },
  mr: {
    title: 'पुरावा पडताळणी कक्ष', intro: 'पुरावा जोडून त्याची फेरतपासणी झाल्यावरच स्थिती बदलते.', loading: 'लोड होत आहे…', search: 'बातम्या शोधा',
    UNVERIFIED: 'अपडताळलेली', VERIFIED: 'पडताळलेली', DISPUTED: 'वादग्रस्त', none: 'येथे काही नाही.', pick: 'यादीतून एक बातमी निवडा.',
    notOfficer: 'तुमचे नाव पडताळणी अधिकाऱ्यांच्या यादीत नाही. राज्य प्रशासकांना विनंती करा.', source: 'मूळ स्रोत उघडा',
    step1: '1. नवीन स्थिती निवडा', step2: '2. पुरावा जोडा', step3: '3. फेरतपासणी', step4: '4. प्रकाशित करा', reason: 'कारण (किमान 10 अक्षरे)',
    open: 'सुरू करा', add: 'पुरावा जोडा', recheck: 'पुराव्यांची फेरतपासणी करा', publish: 'नवीन स्थिती:', withdraw: 'हे प्रकरण रद्द करा', remove: 'काढा', file: 'फाइल उघडा',
    eye: 'मी प्रत्येक सूचना स्वतः तपासली आहे.', opened: 'प्रकरण सुरू', history: 'पूर्वीचे बदल', needProof: 'आधी किमान एक पुरावा जोडा.',
    kind: 'पुराव्याचा प्रकार', document: 'अधिकृत कागदपत्र (PDF)', image: 'छायाचित्र, स्कॅन किंवा स्क्रीनशॉट', link: 'वेब लिंक', reference: 'आदेश किंवा पत्र क्रमांक',
    statement: 'अधिकाऱ्याचे निवेदन', quote: 'पुरावा देणारी नेमकी ओळ', issuer: 'जारी करणारे कार्यालय', number: 'आदेश किंवा पत्र क्रमांक', contact: 'व्यक्तीचे नाव व पद',
    date: 'दिनांक', url: 'लिंक (https://…)', upload: 'फाइल, 10 MB पर्यंत', optional: 'ऐच्छिक', pass: 'योग्य', warn: 'तपासा', fail: 'अयोग्य',
    officers: 'पडताळणी अधिकारी', officerHint: 'या यादीतील अधिकारीच पडताळणी स्थिती बदलू शकतात.', username: 'अधिकाऱ्याचे वापरकर्ता नाव', addOfficer: 'अधिकारी जोडा', published: 'प्रकाशित', withdrawn: 'रद्द', proofView: 'मजकूर पडताळणी', checkView: '200 बातम्यांची तपासणी',
  },
};
type Labels = (typeof TEXT)['en'];

const messageOf = (error: unknown) => (error instanceof Error ? error.message : 'Request failed.');

const ProofForm: React.FC<{ kinds: Record<string, string[]>; text: Labels; busy: boolean; onAdd: (form: FormData) => Promise<boolean> }> = ({
  kinds,
  text,
  busy,
  onAdd,
}) => {
  const [kind, setKind] = useState(Object.keys(kinds)[0]);
  const needs = kinds[kind];
  const fields: Array<[string, string, string]> = [
    ['issuer', text.issuer, 'text'],
    ['reference', kind === 'statement' ? text.contact : text.number, 'text'],
    ['issued_on', text.date, 'date'],
    ['url', text.url, 'url'],
  ];
  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    for (const [name, value] of [...form.entries()]) if (value === '') form.delete(name);
    if (await onAdd(form)) element.reset();
  };
  return (
    <form onSubmit={submit} className="grid gap-2 sm:grid-cols-2">
      <label className="text-xs text-slate-600 sm:col-span-2">
        {text.kind}
        <select name="kind" value={kind} onChange={(event) => setKind(event.target.value)} className={INPUT}>
          {Object.keys(kinds).map((option) => (
            <option key={option} value={option}>{text[option as keyof Labels]}</option>
          ))}
        </select>
      </label>
      {needs.includes('file') && (
        <label className="text-xs text-slate-600 sm:col-span-2">
          {text.upload}
          <input name="file" type="file" required accept={kind === 'document' ? 'application/pdf' : 'image/jpeg,image/png,image/webp'} className={INPUT} />
        </label>
      )}
      {fields
        .filter(([name]) => needs.includes(name) || (name !== 'url' && kind !== 'link'))
        .map(([name, label, type]) => (
          <label key={name} className="text-xs text-slate-600">
            {label} {!needs.includes(name) && `(${text.optional})`}
            <input name={name} type={type} required={needs.includes(name)} className={INPUT} />
          </label>
        ))}
      <label className="text-xs text-slate-600 sm:col-span-2">
        {text.quote}
        <textarea name="quote" required minLength={10} maxLength={1000} rows={2} className={INPUT} />
      </label>
      <button type="submit" disabled={busy} className={`${SECONDARY} sm:col-span-2`}>{text.add}</button>
    </form>
  );
};

const OpenCase: React.FC<{
  current: VerificationCase;
  kinds: Record<string, string[]>;
  text: Labels;
  busy: boolean;
  run: (action: () => Promise<unknown>) => Promise<boolean>;
}> = ({ current, kinds, text, busy, run }) => {
  const [confirmed, setConfirmed] = useState(false);
  const results = new Set(current.checks?.map(({ result }) => result));
  const ready = current.checks !== null && !results.has('fail') && (!results.has('warn') || confirmed);
  const change = (action: () => Promise<unknown>) => {
    setConfirmed(false);
    return run(action);
  };
  return (
    <div className="space-y-4">
      <p className="text-xs text-slate-700">
        {text[current.previous_verification]} → <strong>{text[current.decision]}</strong>. {current.reason}
      </p>
      <section className="space-y-2">
        <h4 className="text-xs font-bold text-slate-800">{text.step2}</h4>
        {current.proofs.map((proof) => (
          <div key={proof.id} className="flex items-start justify-between gap-3 rounded-lg bg-slate-50 p-2.5 text-xs">
            <div className="min-w-0">
              <div className="font-semibold text-slate-800">{text[proof.kind as keyof Labels]}</div>
              <div className="break-words text-slate-600">
                {[proof.issuer, proof.reference, proof.issued_on, proof.url].filter(Boolean).join(' · ')}
              </div>
              <blockquote className="mt-1 break-words border-l-2 border-amber-300 pl-2 text-slate-700">{proof.quote}</blockquote>
              {proof.mime_type && (
                <a href={verificationProofUrl(current.id, proof.id)} className="font-medium text-amber-700 underline">{text.file}</a>
              )}
            </div>
            <button type="button" disabled={busy} className={SECONDARY} onClick={() => change(() => removeVerificationProof(current.id, proof.id))}>
              {text.remove}
            </button>
          </div>
        ))}
        <ProofForm kinds={kinds} text={text} busy={busy} onAdd={(form) => change(() => addVerificationProof(current.id, form))} />
      </section>
      <section className="space-y-2">
        <h4 className="text-xs font-bold text-slate-800">{text.step3}</h4>
        {current.proofs.length === 0 && <p className="text-xs text-slate-500">{text.needProof}</p>}
        <button type="button" disabled={busy || current.proofs.length === 0} className={SECONDARY} onClick={() => change(() => recheckVerificationCase(current.id))}>
          {text.recheck}
        </button>
        <ul className="space-y-1 text-xs">
          {current.checks?.map((check, index) => (
            <li key={index}>
              <strong className={RESULT_STYLE[check.result]}>{text[check.result]}:</strong> {check.message}
            </li>
          ))}
        </ul>
      </section>
      <section className="space-y-2">
        <h4 className="text-xs font-bold text-slate-800">{text.step4}</h4>
        {results.has('warn') && !results.has('fail') && (
          <label className="flex items-center gap-2 text-xs text-slate-700">
            <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
            {text.eye}
          </label>
        )}
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={busy || !ready} className={PRIMARY} onClick={() => run(() => publishVerificationCase(current.id, confirmed))}>
            {text.publish} {text[current.decision]}
          </button>
          <button type="button" disabled={busy} className={SECONDARY} onClick={() => run(() => withdrawVerificationCase(current.id))}>
            {text.withdraw}
          </button>
        </div>
      </section>
    </div>
  );
};

const NewCase: React.FC<{ item: VerificationItem; text: Labels; busy: boolean; onOpen: (decision: VerificationStatus, reason: string) => void }> = ({
  item,
  text,
  busy,
  onOpen,
}) => {
  const options = STATES.filter((state) => state !== item.verification_status).sort((state) => (state === 'VERIFIED' ? -1 : 0));
  const [decision, setDecision] = useState<VerificationStatus>(options[0]);
  const [reason, setReason] = useState('');
  return (
    <section className="space-y-2">
      <h4 className="text-xs font-bold text-slate-800">{text.step1}</h4>
      <div className="flex gap-4 text-xs text-slate-700" role="radiogroup" aria-label={text.step1}>
        {options.map((option) => (
          <label key={option} className="flex items-center gap-1.5">
            <input type="radio" name="decision" checked={decision === option} onChange={() => setDecision(option)} />
            {text[option]}
          </label>
        ))}
      </div>
      <textarea aria-label={text.reason} placeholder={text.reason} value={reason} onChange={(event) => setReason(event.target.value)} rows={2} maxLength={2000} className={INPUT} />
      <button type="button" disabled={busy || reason.trim().length < 10} className={PRIMARY} onClick={() => onOpen(decision, reason.trim())}>
        {text.open}
      </button>
    </section>
  );
};

const Officers: React.FC<{ text: Labels; onChange: () => void }> = ({ text, onChange }) => {
  const [names, setNames] = useState<string[]>([]);
  const [name, setName] = useState('');
  const [problem, setProblem] = useState('');
  const load = useCallback(
    () => getVerificationOfficers().then((list) => setNames(list.map(({ username }) => username))).catch((error) => setProblem(messageOf(error))),
    []
  );
  useEffect(() => {
    void load();
  }, [load]);
  const save = async (action: () => Promise<unknown>) => {
    try {
      await action();
      setProblem('');
      setName('');
      await load();
      onChange();
    } catch (error) {
      setProblem(messageOf(error));
    }
  };
  return (
    <section className={`${CARD} space-y-2`}>
      <h3 className="text-sm font-bold text-slate-900">{text.officers}</h3>
      <p className="text-xs text-slate-600">{text.officerHint}</p>
      <ul className="flex flex-wrap gap-2">
        {names.map((username) => (
          <li key={username} className="flex items-center gap-2 rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-800">
            {username}
            <button type="button" className="font-semibold text-rose-700" aria-label={`${text.remove}: ${username}`} onClick={() => save(() => removeVerificationOfficer(username))}>×</button>
          </li>
        ))}
      </ul>
      <form className="flex gap-2" onSubmit={(event) => { event.preventDefault(); void save(() => addVerificationOfficer(name.trim())); }}>
        <input aria-label={text.username} placeholder={text.username} value={name} onChange={(event) => setName(event.target.value)} required className={INPUT} />
        <button type="submit" className={`${SECONDARY} shrink-0`}>{text.addOfficer}</button>
      </form>
      {problem && <p role="alert" className="text-xs text-rose-700">{problem}</p>}
    </section>
  );
};

/** Chosen officers verify or unverify content here: open a case, add proof, recheck, publish. */
export const VerificationDesk: React.FC = () => {
  const language = useDashboardStore((store) => store.language);
  const text: Labels = language === 'mr' ? TEXT.mr : TEXT.en;
  const [rights, setRights] = useState<VerificationRights>();
  const [view, setView] = useState<'proof' | 'check'>('proof');
  const [state, setState] = useState<VerificationStatus>('UNVERIFIED');
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<VerificationItem[]>();
  const [selected, setSelected] = useState<{ event: VerificationItem; cases: VerificationCase[] }>();
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');

  const loadRights = useCallback(() => getVerificationRights().then(setRights).catch((error) => setProblem(messageOf(error))), []);
  useEffect(() => {
    void loadRights();
  }, [loadRights]);

  const canVerify = rights?.can_verify;
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (!canVerify) return;
    const request = new AbortController();
    const timer = setTimeout(() => {
      getVerificationItems(state, search.trim(), request.signal)
        .then(setItems)
        .catch((error) => !request.signal.aborted && setProblem(messageOf(error)));
    }, 300);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [canVerify, state, search, version]);

  const show = async (id: string) => {
    try {
      setSelected(await getVerificationHistory(id));
    } catch (error) {
      setProblem(messageOf(error));
    }
  };
  const run = async (action: () => Promise<unknown>) => {
    if (!selected) return false;
    setBusy(true);
    setProblem('');
    try {
      await action();
      return true;
    } catch (error) {
      setProblem(messageOf(error));
      return false;
    } finally {
      await show(selected.event.id);
      setVersion((value) => value + 1);
      setBusy(false);
    }
  };

  const open = selected?.cases.find((entry) => entry.state === 'open');
  const closed = selected?.cases.filter((entry) => entry.state !== 'open') ?? [];
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <header>
        <h1 className="text-lg font-bold text-slate-900">{text.title}</h1>
        <p className="text-xs text-slate-600">{text.intro}</p>
      </header>
      {problem && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 p-3 text-xs text-rose-800">{problem}</p>}
      {!rights && !problem && <p className="text-xs text-slate-500">{text.loading}</p>}
      {rights?.can_manage && <Officers text={text} onChange={loadRights} />}
      {rights && !canVerify && <p className={`${CARD} text-xs text-slate-700`}>{text.notOfficer}</p>}
      {canVerify && rights.can_manage && (
        <div className="flex gap-2" role="group" aria-label={text.title}>
          <button type="button" aria-pressed={view === 'proof'} onClick={() => setView('proof')} className={view === 'proof' ? PRIMARY : SECONDARY}>{text.proofView}</button>
          <button type="button" aria-pressed={view === 'check'} onClick={() => setView('check')} className={view === 'check' ? PRIMARY : SECONDARY}>{text.checkView}</button>
        </div>
      )}
      {canVerify && view === 'check' && <HeadlineCheck language={language} />}
      {rights && canVerify && view === 'proof' && (
        <div className="grid gap-4 lg:grid-cols-2">
          <section className={`${CARD} space-y-3`}>
            <div className="flex flex-wrap gap-2" role="group" aria-label={text.title}>
              {STATES.map((option) => (
                <button key={option} type="button" aria-pressed={state === option} onClick={() => setState(option)} className={state === option ? PRIMARY : SECONDARY}>
                  {text[option]}
                </button>
              ))}
            </div>
            <input aria-label={text.search} placeholder={text.search} value={search} onChange={(event) => setSearch(event.target.value)} className={INPUT} />
            <ul className="max-h-[32rem] divide-y divide-slate-100 overflow-y-auto">
              {items?.length === 0 && <li className="py-3 text-xs text-slate-500">{text.none}</li>}
              {items?.map((item) => (
                <li key={item.id}>
                  <button type="button" aria-current={selected?.event.id === item.id} onClick={() => show(item.id)} className="w-full px-1 py-2.5 text-left text-xs hover:bg-amber-50 aria-[current=true]:bg-amber-50">
                    <span className="block text-[11px] text-slate-500">
                      {[new Date(item.published_at).toLocaleDateString('en-GB', { timeZone: 'Asia/Kolkata' }), item.outlet, item.district_code].filter(Boolean).join(' · ')}
                      {item.has_open_case && <strong className="ml-2 text-amber-800">{text.opened}</strong>}
                    </span>
                    <span className="font-medium text-slate-800">{item.title}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
          <section className={`${CARD} space-y-4`}>
            {!selected && <p className="text-xs text-slate-500">{text.pick}</p>}
            {selected && (
              <>
                <div className="space-y-1">
                  <span className="text-[11px] font-semibold text-slate-500">{text[selected.event.verification_status]}</span>
                  <h3 className="text-sm font-bold text-slate-900">{selected.event.title}</h3>
                  <p className="text-xs text-slate-600">{selected.event.summary}</p>
                  {selected.event.source_url?.startsWith('https://') && (
                    <a href={selected.event.source_url} target="_blank" rel="noopener noreferrer" className="text-xs font-medium text-amber-700 underline">{text.source}</a>
                  )}
                </div>
                {open ? (
                  <OpenCase key={open.id} current={open} kinds={rights.proof_kinds} text={text} busy={busy} run={run} />
                ) : (
                  <NewCase
                    key={`${selected.event.id}-${selected.event.verification_status}`}
                    item={selected.event}
                    text={text}
                    busy={busy}
                    onOpen={(decision, reason) => run(() => openVerificationCase(selected.event.id, decision, reason))}
                  />
                )}
                {closed.length > 0 && (
                  <div className="text-xs text-slate-600">
                    <h4 className="font-bold text-slate-800">{text.history}</h4>
                    {closed.map((entry) => (
                      <p key={entry.id}>
                        {text[entry.previous_verification]} → {text[entry.decision]}, {text[entry.state as 'published' | 'withdrawn']}: {entry.closed_by}, {entry.closed_at?.slice(0, 10)}
                      </p>
                    ))}
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
};
