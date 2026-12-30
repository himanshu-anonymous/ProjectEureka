import { forwardToApi } from '@/app/api/forwardToApi';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const forward = forwardToApi('/api/v1/departments');

export { forward as GET };
