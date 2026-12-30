'use client';

import React, { useMemo, useState } from 'react';
import {
  DocumentArrowUpIcon,
  LockClosedIcon,
  XMarkIcon,
  CheckCircleIcon,
  ExclamationTriangleIcon,
} from '@heroicons/react/20/solid';
import { useDashboardStore } from '@/stores/dashboardStore';
import {
  ALLOWED_PRINT_IMAGE_MIME_TYPES,
  MAX_PRINT_CLIPPING_BYTES,
  formatPrintOcrOutcomeNotice,
  resolveUserDistrictScope,
  submitPrintClipping,
  validateAndBuildPrintClippingPayload,
} from '@/lib/liveEndpoints';
import type { PrintClippingResponse } from '@/types/dashboard';

export interface PrintClippingIntakeModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSuccess?: (result: PrintClippingResponse) => void;
}

export const PrintClippingIntakeModal: React.FC<PrintClippingIntakeModalProps> = ({
  isOpen,
  onClose,
  onSuccess,
}) => {
  const { userRole, currentUser, authToken, language, setToast } = useDashboardStore();
  const scope = useMemo(
    () => resolveUserDistrictScope(userRole, currentUser?.division, currentUser?.district),
    [userRole, currentUser?.division, currentUser?.district]
  );

  const [outlet, setOutlet] = useState<string>('Loksatta Print Desk');
  const [districtCode, setDistrictCode] = useState<string>(
    scope.lockedDistrictCode || scope.permittedDistricts[0]?.code || 'MH-03'
  );
  const [headline, setHeadline] = useState<string>('');
  const [summary, setSummary] = useState<string>('');
  const [sourceUrl, setSourceUrl] = useState<string>('');
  const [languages, setLanguages] = useState<string>('mar+hin+eng');
  const [imageBase64, setImageBase64] = useState<string | undefined>(undefined);
  const [mimeType, setMimeType] = useState<string>('image/png');
  const [imageByteLength, setImageByteLength] = useState<number | undefined>(undefined);
  const [fileName, setFileName] = useState<string>('');
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [resultNotice, setResultNotice] = useState<{
    tone: 'success' | 'warning';
    message: string;
    result: PrintClippingResponse;
  } | null>(null);

  if (!isOpen) return null;

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setErrorMsg(null);
    const file = e.target.files?.[0];
    if (!file) {
      setImageBase64(undefined);
      setImageByteLength(undefined);
      setFileName('');
      return;
    }

    if (
      !ALLOWED_PRINT_IMAGE_MIME_TYPES.includes(
        file.type.toLowerCase() as (typeof ALLOWED_PRINT_IMAGE_MIME_TYPES)[number]
      )
    ) {
      setErrorMsg(`Unsupported image MIME type '${file.type || 'unknown'}'. Use PNG, JPEG, WebP, or TIFF.`);
      return;
    }

    if (file.size > MAX_PRINT_CLIPPING_BYTES) {
      setErrorMsg('Image exceeds 10 MiB limit.');
      return;
    }

    const reader = new FileReader();
    reader.onload = () => {
      const res = typeof reader.result === 'string' ? reader.result : '';
      setImageBase64(res);
      setMimeType(file.type || 'image/png');
      setImageByteLength(file.size);
      setFileName(file.name);
    };
    reader.onerror = () => {
      setErrorMsg('Could not read selected image file.');
    };
    reader.readAsDataURL(file);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setResultNotice(null);

    const targetDistrict = scope.lockedDistrictCode || districtCode;
    if (scope.permittedCodes && !scope.permittedCodes.has(targetDistrict)) {
      setErrorMsg(`RBAC Guard: District '${targetDistrict}' is outside your permitted scope.`);
      return;
    }

    const validated = validateAndBuildPrintClippingPayload({
      headline,
      summary,
      outlet,
      district_code: targetDistrict,
      source_url: sourceUrl,
      image_base64: imageBase64,
      mime_type: mimeType,
      languages,
      imageByteLength,
    });

    if (!validated.ok) {
      setErrorMsg(validated.error);
      return;
    }

    setSubmitting(true);
    const res = await submitPrintClipping(validated.payload, authToken);
    setSubmitting(false);

    if (!res.ok || !res.data) {
      setErrorMsg(res.error || 'Print clipping submission failed.');
      return;
    }

    const notice = formatPrintOcrOutcomeNotice(res.data, language);
    setResultNotice({ ...notice, result: res.data });
    setToast({
      type: notice.tone === 'warning' ? 'info' : 'success',
      message: notice.message,
    });
    onSuccess?.(res.data);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={language === 'mr' ? 'वृत्तपत्र कात्रण OCR नोंदणी' : 'Print Clipping OCR Intake'}
      className="fixed inset-0 z-50 bg-slate-950/70 backdrop-blur-xs flex items-center justify-center p-4"
    >
      <div className="bg-white w-full max-w-xl rounded-xl border border-slate-200 shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
        <div className="px-4 py-3 bg-slate-900 text-white flex items-center justify-between">
          <div className="flex items-center gap-2">
            <DocumentArrowUpIcon className="w-5 h-5 text-amber-400" />
            <div>
              <h3 className="text-sm font-bold">
                {language === 'mr' ? 'वृत्तपत्र कात्रण OCR अंतर्ग्रहण' : 'Print Clipping OCR Intake'}
              </h3>
              <p className="text-[11px] text-slate-300">
                POST /api/v1/ingestion/print-clipping · Tesseract (mar+hin+eng) + IRF
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close Print Clipping Modal"
            className="p-1 rounded hover:bg-slate-800 text-slate-300 hover:text-white cursor-pointer"
          >
            <XMarkIcon className="w-5 h-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-4 sm:p-5 space-y-3.5 overflow-y-auto text-xs">
          {/* RBAC Scope Guard Banner */}
          <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-slate-700 font-semibold">
              <LockClosedIcon className="w-3.5 h-3.5 text-gov-primary" />
              <span>
                RBAC Scope:{' '}
                {scope.scopeType === 'district'
                  ? `Locked to ${scope.lockedDistrictCode}`
                  : scope.scopeType === 'division'
                  ? `${scope.division} Division`
                  : 'Statewide (36 Districts)'}
              </span>
            </div>
            <span className="font-mono text-[10px] text-slate-500">
              {currentUser?.username || 'authenticated officer'}
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                {language === 'mr' ? 'जिल्हा (RBAC)' : 'District Code'}
              </label>
              <select
                value={scope.lockedDistrictCode || districtCode}
                disabled={scope.scopeType === 'district'}
                onChange={(e) => setDistrictCode(e.target.value)}
                className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white text-slate-800 disabled:bg-slate-100"
              >
                {scope.permittedDistricts.map((d) => (
                  <option key={d.code} value={d.code}>
                    {d.code} · {language === 'mr' ? d.nameMr : d.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                {language === 'mr' ? 'वृत्तपत्र / प्रकाशन' : 'Print Outlet'}
              </label>
              <input
                type="text"
                required
                maxLength={255}
                value={outlet}
                onChange={(e) => setOutlet(e.target.value)}
                className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 text-slate-800"
                placeholder="e.g. Loksatta, Sakal, Lokmat"
              />
            </div>
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">
              {language === 'mr' ? 'मथळा (OCR नसल्यास आवश्यक)' : 'Headline (Required if OCR engine unavailable)'}
            </label>
            <input
              type="text"
              maxLength={500}
              value={headline}
              onChange={(e) => setHeadline(e.target.value)}
              className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 text-slate-800"
              placeholder="Enter headline or leave blank when OCR is enabled"
            />
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">
              {language === 'mr' ? 'तपशील / सारांश' : 'Transcript / Summary'}
            </label>
            <textarea
              rows={3}
              maxLength={15000}
              value={summary}
              onChange={(e) => setSummary(e.target.value)}
              className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 text-slate-800"
              placeholder="Operator summary or excerpt (preserved if Tesseract OCR is unavailable)"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="block font-semibold text-slate-700 mb-1">
                {language === 'mr' ? 'कात्रण प्रतिमा (PNG/JPEG/WebP/TIFF)' : 'Clipping Scan Image (<= 10 MiB)'}
              </label>
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/tiff"
                onChange={handleFileChange}
                className="w-full text-[11px] text-slate-600 file:mr-2 file:py-1 file:px-2.5 file:rounded file:border file:border-slate-300 file:bg-slate-50 file:text-slate-700"
              />
              {fileName && (
                <span className="text-[10px] font-mono text-emerald-700 block mt-1">
                  Attached: {fileName} ({Math.round((imageByteLength || 0) / 1024)} KB)
                </span>
              )}
            </div>

            <div>
              <label className="block font-semibold text-slate-700 mb-1">OCR Languages</label>
              <select
                value={languages}
                onChange={(e) => setLanguages(e.target.value)}
                className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 bg-white text-slate-800 font-mono"
              >
                <option value="mar+hin+eng">mar+hin+eng (Marathi + Hindi + Eng)</option>
                <option value="mar+eng">mar+eng</option>
                <option value="eng">eng</option>
              </select>
            </div>
          </div>

          <div>
            <label className="block font-semibold text-slate-700 mb-1">
              Source URL (optional, http/https)
            </label>
            <input
              type="url"
              maxLength={1024}
              value={sourceUrl}
              onChange={(e) => setSourceUrl(e.target.value)}
              className="w-full border border-slate-300 rounded-lg px-2.5 py-1.5 text-slate-800"
              placeholder="https://epaper.example.in/edition"
            />
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-rose-800 flex items-start gap-2"
            >
              <ExclamationTriangleIcon className="w-4 h-4 shrink-0 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {resultNotice && (
            <div
              role="status"
              className={`p-3 rounded-lg border space-y-1 ${
                resultNotice.tone === 'warning'
                  ? 'bg-amber-50 border-amber-300 text-amber-900'
                  : 'bg-emerald-50 border-emerald-300 text-emerald-900'
              }`}
            >
              <div className="flex items-center gap-1.5 font-bold">
                {resultNotice.tone === 'warning' ? (
                  <ExclamationTriangleIcon className="w-4 h-4 shrink-0 text-amber-600" />
                ) : (
                  <CheckCircleIcon className="w-4 h-4 shrink-0 text-emerald-600" />
                )}
                <span>{resultNotice.message}</span>
              </div>
              <div className="text-[11px] font-mono">
                provenance={resultNotice.result.provenance} · ocr_status={resultNotice.result.ocr.status} ·
                lang={resultNotice.result.language || 'n/a'}
              </div>
            </div>
          )}

          <div className="pt-2 border-t border-slate-200 flex items-center justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1.5 rounded-lg border border-slate-300 bg-white hover:bg-slate-100 text-slate-700 font-semibold cursor-pointer"
            >
              {language === 'mr' ? 'बंद करा' : 'Close'}
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="px-4 py-1.5 rounded-lg bg-gov-primary hover:bg-gov-primary-dark text-white font-bold cursor-pointer disabled:opacity-50"
            >
              {submitting
                ? language === 'mr'
                  ? 'नोंदणी सुरू आहे…'
                  : 'Submitting…'
                : language === 'mr'
                ? 'कात्रण OCR पाठवा'
                : 'Submit Print Clipping'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
