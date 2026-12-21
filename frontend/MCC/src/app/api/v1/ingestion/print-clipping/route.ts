import { NextRequest, NextResponse } from 'next/server';
import { fetchFastApiJson, resolveFastApiAuth } from '@/lib/backendAuth';
import {
  MAX_PRINT_CLIPPING_BYTES,
  validateAndBuildPrintClippingPayload,
} from '@/lib/liveEndpoints';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function POST(request: NextRequest) {
  const { token } = await resolveFastApiAuth(request);
  if (!token) {
    return NextResponse.json(
      { detail: 'Authentication required to submit print clippings.' },
      { status: 401 }
    );
  }

  const contentType = (request.headers.get('content-type') || '').toLowerCase();
  let rawInput: {
    headline?: string;
    summary?: string;
    outlet?: string;
    district_code?: string;
    source_url?: string;
    clipping_image_url?: string;
    image_base64?: string;
    mime_type?: string;
    languages?: string;
    imageByteLength?: number;
  } = {};

  try {
    if (contentType.includes('multipart/form-data')) {
      const formData = await request.formData();
      const getStr = (key: string) => {
        const val = formData.get(key);
        return typeof val === 'string' ? val : undefined;
      };
      const fileEntry = formData.get('file') || formData.get('image');
      let imageBase64 = getStr('image_base64');
      let mimeType = getStr('mime_type') || 'image/png';
      let imageByteLength: number | undefined;

      if (fileEntry && typeof fileEntry === 'object' && 'arrayBuffer' in fileEntry) {
        const blob = fileEntry as Blob;
        if (blob.size > MAX_PRINT_CLIPPING_BYTES) {
          return NextResponse.json(
            { detail: `Image payload (${blob.size} bytes) exceeds max allowed ${MAX_PRINT_CLIPPING_BYTES} bytes.` },
            { status: 422 }
          );
        }
        const buf = Buffer.from(await blob.arrayBuffer());
        imageByteLength = buf.byteLength;
        imageBase64 = buf.toString('base64');
        if (blob.type) {
          mimeType = blob.type;
        }
      }

      rawInput = {
        headline: getStr('headline'),
        summary: getStr('summary'),
        outlet: getStr('outlet'),
        district_code: getStr('district_code'),
        source_url: getStr('source_url'),
        clipping_image_url: getStr('clipping_image_url'),
        image_base64: imageBase64,
        mime_type: mimeType,
        languages: getStr('languages'),
        imageByteLength,
      };
    } else {
      const body = await request.json();
      rawInput = {
        headline: body?.headline,
        summary: body?.summary,
        outlet: body?.outlet,
        district_code: body?.district_code,
        source_url: body?.source_url,
        clipping_image_url: body?.clipping_image_url,
        image_base64: body?.image_base64,
        mime_type: body?.mime_type,
        languages: body?.languages,
      };
    }
  } catch {
    return NextResponse.json(
      { detail: 'Invalid print clipping submission payload.' },
      { status: 400 }
    );
  }

  const normalized = validateAndBuildPrintClippingPayload(rawInput);
  if (!normalized.ok) {
    return NextResponse.json({ detail: normalized.error }, { status: 422 });
  }

  const res = await fetchFastApiJson('/api/v1/ingestion/print-clipping', {
    method: 'POST',
    token,
    body: JSON.stringify(normalized.payload),
    timeoutMs: 12000,
  });

  if (res.unreachable) {
    return NextResponse.json(
      {
        detail:
          'FastAPI print-clipping OCR ingestion service is unreachable. Verify backend connectivity before submitting.',
      },
      { status: 503 }
    );
  }

  return NextResponse.json(res.data, { status: res.status });
}
