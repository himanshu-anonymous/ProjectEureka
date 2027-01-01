'use client';

import { useEffect, useState, type FormEvent } from 'react';
import {
  getOperations, getProcessingStatus, listEditionPages, retryFailedPage, uploadEdition,
  type NewspaperOperations as Access,
} from '@/lib/newspaper/client';
import { NEWSPAPER_MAX_UPLOAD_BYTES } from '@/lib/newspaper/config';
import {
  CANONICAL_PUBLICATION_CODES, NewspaperClientError,
  type CanonicalPublicationCode, type NewspaperEditionSummaryDTO,
  type NewspaperPageMetadataDTO, type NewspaperProcessingStatusDTO,
} from '@/lib/newspaper/types';

const titles: Record<CanonicalPublicationCode, string> = {
  lokmat: 'Lokmat', loksatta: 'Loksatta', maharashtratimes: 'Maharashtra Times',
  sakal: 'Sakal', lokmat_samachar: 'Lokmat Samachar',
};
const field = 'rounded border border-slate-300 bg-white px-2 py-1.5 text-slate-800';
const button = 'rounded bg-gov-primary px-3 py-2 font-semibold text-white disabled:opacity-50';

interface Props {
  edition: NewspaperEditionSummaryDTO | null;
  page: NewspaperPageMetadataDTO | null;
  reload: () => void;
  reloadPublications: () => void;
  mr: boolean;
}

export function NewspaperOperations({ edition, page, reload, reloadPublications, mr }: Props) {
  const [access, setAccess] = useState<Access | null>(null);
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState<File[]>([]);
  const [batchResults, setBatchResults] = useState<{ name: string; message: string; editionId?: string }[]>([]);
  const [commonDate, setCommonDate] = useState('');
  const [notice, setNotice] = useState('');
  const [revision, setRevision] = useState(0);
  const [uploaded, setUploaded] = useState('');
  const [progress, setProgress] = useState<NewspaperProcessingStatusDTO | null>(null);
  const [offline, setOffline] = useState(false);
  const id = uploaded || edition?.edition_id;
  const manage = access?.can_manage === true;

  useEffect(() => {
    const controller = new AbortController();
    getOperations({ signal: controller.signal }).then(setAccess).catch(() => {
      if (!controller.signal.aborted) setAccess(null);
    });
    return () => controller.abort();
  }, [revision]);

  useEffect(() => {
    if (!manage || !id) return;
    const controller = new AbortController();
    const { signal } = controller;
    let timer: ReturnType<typeof setTimeout>;
    async function poll(target: string) {
      try {
        const next = await getProcessingStatus(target, { signal });
        if (signal.aborted) return;
        setOffline(false);
        setProgress(next);
        if (next.processing_pages + next.pending_or_queued_pages + next.retry_eligible_pages > 0) {
          timer = setTimeout(() => poll(target), 5000);
        }
      } catch {
        if (!signal.aborted) setOffline(true);
      }
    }
    void poll(id);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [id, manage, revision]);

  if (!manage) return null;
  const current = progress?.edition_id === id ? progress : null;
  const receipt = (value?: string) => value ? new Date(value).toLocaleString(mr ? 'mr-IN' : 'en-IN') : '—';
  const retryable = page && page.edition_id === edition?.edition_id &&
    ['FAILED', 'RETRY_ELIGIBLE'].includes(page.status);

  async function mutate(run: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setNotice('');
    try {
      setNotice(await run());
      setRevision(n => n + 1);
      reload();
    } catch (error) {
      setNotice(error instanceof NewspaperClientError ? error.message :
        (mr ? 'विनंती पूर्ण झाली नाही.' : 'Request failed. Check the edition before trying again.'));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    if (!files.length || files.some(file => !file.size || file.size > NEWSPAPER_MAX_UPLOAD_BYTES)) {
      setNotice(mr ? '१०० MiB पर्यंतची फाइल निवडा.' : 'Choose non-empty files up to 100 MiB each.');
      return;
    }
    const selectedTime = String(data.get('process_after') || '');
    const processAfter = selectedTime ? new Date(selectedTime).toISOString() : undefined;
    setBatchResults([]);
    void mutate(async () => {
      let accepted = 0;
      let lastEdition = '';
      for (const [index, file] of files.entries()) {
        const suffix = files.length > 1 ? `-${index}` : '';
        const code = data.get(`publication${suffix}`) as CanonicalPublicationCode;
        try {
          const { data: result } = await uploadEdition({
            publication_code: code, publication_name: titles[code], file, filename: file.name,
            edition_code: String(data.get(`region${suffix}`)).trim().toLowerCase(),
            publish_date: String(data.get(`date${suffix}`)), process_after: processAfter,
          });
          accepted++;
          lastEdition = result.edition_id;
          setBatchResults(previous => [...previous, { name: file.name, message: result.deduplicated ? 'Already registered' : 'Accepted', editionId: result.edition_id }]);
        } catch (error) {
          const message = error instanceof Error ? error.message : 'Upload failed';
          setBatchResults(previous => [...previous, { name: file.name, message }]);
        }
      }
      if (lastEdition) setUploaded(lastEdition);
      reloadPublications();
      if (accepted === files.length) {
        form.reset();
        setFiles([]);
        setCommonDate('');
      }
      return `${accepted}/${files.length} editions accepted.`;
    });
  }

  return (
    <details className="rounded-xl border border-slate-200 bg-white p-3 text-sm text-slate-800">
      <summary className="cursor-pointer font-semibold text-gov-primary">
        {mr ? 'अंक व्यवस्थापन' : 'Manage editions'} · {mr ? 'अपलोड व प्रक्रिया' : 'Upload and processing'}
      </summary>
      <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-600">
        <span>{mr ? 'शेवटचे अपलोड' : 'Last upload'} · {receipt(access.last_upload)}</span>
        <span>SFTP · {access.sftp_enabled ? (mr ? 'सक्षम' : 'Enabled') : (mr ? 'बंद' : 'Disabled')}
          {' · '}{mr ? 'शेवटची प्राप्ती' : 'Last receipt'} {receipt(access.last_sftp_receipt)}</span>
      </div>
      <form onSubmit={submit} className="my-3 space-y-3 text-xs">
        <div className="flex flex-wrap items-end gap-2">
          <label className="grid min-w-0 gap-1">PDF / ZIP · 100 MiB each
            <input name="file" type="file" accept=".pdf,.zip" multiple disabled={busy}
              onChange={event => { setFiles(Array.from(event.target.files ?? [])); setBatchResults([]); }}
              className={field + ' w-full'} required />
          </label>
          <label className="grid gap-1">{mr ? 'प्रक्रिया सुरू करण्याची वेळ' : 'Start processing at (local time, optional)'}
            <input name="process_after" type="datetime-local" className={field} disabled={busy} />
          </label>
        </div>
        {files.length > 1 && <label className="grid max-w-xs gap-1">{mr ? 'सर्व अंकांची तारीख' : 'Common issue date (editable per file)'}
          <input type="date" value={commonDate} onChange={event => {
            const date = event.target.value;
            setCommonDate(date);
            const form = event.target.form;
            files.forEach((_, index) => {
              const input = form?.elements.namedItem(`date-${index}`);
              if (input instanceof HTMLInputElement) input.value = date;
            });
          }} className={field} disabled={busy} />
        </label>}
        {(files.length ? files : [null]).map((file, index) => {
          const suffix = files.length > 1 ? `-${index}` : '';
          return <div key={index} className="flex flex-wrap items-end gap-2">
            {file && <span className="max-w-xs break-all font-medium">{file.name}</span>}
            <label className="grid gap-1">{mr ? 'वृत्तपत्र' : 'Publication'}
              <select name={`publication${suffix}`} className={field} required disabled={busy}>
                {CANONICAL_PUBLICATION_CODES.map(code => <option key={code} value={code}>{titles[code]}</option>)}
              </select>
            </label>
            <label className="grid gap-1">{mr ? 'आवृत्ती संकेत' : 'Regional edition code'}
              <input name={`region${suffix}`} required maxLength={64} className={field} placeholder="mumbai-city" disabled={busy} />
            </label>
            <label className="grid gap-1">{mr ? 'दिनांक' : 'Issue date'}
              <input name={`date${suffix}`} type="date" defaultValue={commonDate} required className={field} disabled={busy} />
            </label>
          </div>;
        })}
        <button className={button} disabled={busy}>{files.length > 1 ? 'Upload batch' : (mr ? 'अपलोड करा' : 'Upload edition')}</button>
        {batchResults.length > 0 && <ul className="space-y-1" aria-live="polite">
          {batchResults.map((result, index) => <li key={index}>
            {result.name} — {result.message}
            {result.editionId && <button type="button" className="ml-2 underline" onClick={() => {
              setUploaded(result.editionId!);
              setRevision(n => n + 1);
            }}>View processing status</button>}
          </li>)}
        </ul>}
      </form>
      <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-xs">
        {current && !offline && <span>
          {current.publication_code} · {current.edition_code} · {current.publish_date} · {current.edition_status}
          {' · '}{mr ? 'प्रतिमा' : 'Images'} {current.images_ready_pages}/{current.expected_page_count}
          {' · '}{mr ? 'पूर्ण' : 'Complete'} {current.completed_pages}
          {' · '}{mr ? 'अयशस्वी' : 'Failed'} {current.failed_pages}
        </span>}
        {offline && <span>{mr ? 'स्थिती उपलब्ध नाही' : 'Status unavailable'}</span>}
        {uploaded && <button className="underline" onClick={() => setUploaded('')}>
          {mr ? 'निवडलेला अंक' : 'Return to selected issue'}
        </button>}
        {!uploaded && edition && <span>{edition.source_type}</span>}
        {!uploaded && retryable && <button className={button} disabled={busy} onClick={() => mutate(async () => {
          await retryFailedPage(page.edition_id, page.page_id);
          return mr ? 'पृष्ठ पुन्हा रांगेत ठेवले.' : 'Page requeued.';
        })}>{mr ? 'पुन्हा प्रयत्न करा' : 'Retry page'} {page.physical_page_number}</button>}
        {current && current.failed_pages > 0 && <button className={button} disabled={busy} onClick={() => mutate(async () => {
          let requeued = 0;
          let errors = 0;
          for (let offset = 0; offset < current.expected_page_count; offset += 100) {
            const pages = await listEditionPages(current.edition_id, { limit: 100, offset });
            for (const failed of pages.filter(item => item.status === 'FAILED')) {
              try {
                await retryFailedPage(current.edition_id, failed.page_id);
                requeued++;
              } catch {
                errors++;
              }
            }
            if (pages.length < 100) break;
          }
          return `${requeued} failed pages requeued${errors ? `; ${errors} could not be requeued` : ''}.`;
        })}>{mr ? 'सर्व अयशस्वी पृष्ठांचा पुन्हा प्रयत्न' : 'Retry all failed pages'}</button>}
        <button className="underline" disabled={busy} onClick={() => { setRevision(n => n + 1); reload(); reloadPublications(); }}>
          {mr ? 'स्थिती तपासा' : 'Refresh status'}
        </button>
      </div>
      <p role="status" className="text-xs font-medium">{busy ? (mr ? 'प्रक्रिया सुरू…' : 'Submitting…') : notice}</p>
    </details>
  );
}
