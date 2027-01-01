import { SignJWT } from 'jose';
import type { NextRequest } from 'next/server';
import { getBackendEndpoint, lookupDistrictMeta } from '@/lib/backendClient';
import { verifyAuthToken } from '@/lib/jwt';
import { isNewspaperDevAuthBridgeAllowed } from '@/lib/newspaper/config';
import { createNewspaperProxyHandlers } from '@/lib/newspaper/proxy';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

const handlers = createNewspaperProxyHandlers({
  resolveBackendEndpoint: (upstreamPath) => getBackendEndpoint(upstreamPath),
  verifyFrontendToken: async (token) => {
    const result = await verifyAuthToken(token);
    if (!result.valid || !result.payload?.user) {
      return { valid: false };
    }
    const u = result.payload.user;
    return {
      valid: true,
      user: {
        username: u.username,
        role: u.role,
        district: u.district,
        division: u.division,
      },
    };
  },
  lookupDistrictCode: (districtName) => {
    const meta = lookupDistrictMeta(districtName);
    return meta.code !== 'MH-00' ? meta.code : null;
  },
  isDevAuthBridgeAllowed: () => isNewspaperDevAuthBridgeAllowed(),
  getFastApiJwtSecret: () => process.env.FASTAPI_JWT_SECRET,
  signBackendToken: async (claims) => {
    if (!isNewspaperDevAuthBridgeAllowed()) {
      throw new Error('Newspaper development auth bridge is disabled.');
    }
    const secret = process.env.FASTAPI_JWT_SECRET?.trim();
    if (!secret) {
      throw new Error('FASTAPI_JWT_SECRET is not configured.');
    }
    const encodedSecret = new TextEncoder().encode(secret);
    return await new SignJWT({
      sub: claims.sub,
      role: claims.role,
      district_code: claims.district_code,
    })
      .setProtectedHeader({ alg: 'HS256' })
      .setIssuedAt()
      .setExpirationTime('5m')
      .sign(encodedSecret);
  },
});

interface RouteParamsContext {
  params: Promise<{ path: string[] }>;
}

export async function GET(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.GET(request, context);
}

export async function POST(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.POST(request, context);
}

export async function PUT(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.PUT(request, context);
}

export async function PATCH(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.PATCH(request, context);
}

export async function DELETE(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.DELETE(request, context);
}

export async function HEAD(request: NextRequest, context: RouteParamsContext): Promise<Response> {
  return handlers.HEAD(request, context);
}
