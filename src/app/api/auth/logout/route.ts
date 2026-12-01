import { NextRequest, NextResponse } from 'next/server';
import { tryProxyToConfiguredBackend } from '@/lib/backendAuth';

export async function POST(request: NextRequest) {
  await tryProxyToConfiguredBackend(request, '/api/auth/logout', { method: 'POST' });
  const response = NextResponse.json({ success: true, message: 'Logged out successfully.' });
  response.cookies.delete('maha_auth_token');
  response.cookies.delete('maha_auth_user');
  response.cookies.delete('maha_backend_token');
  return response;
}
