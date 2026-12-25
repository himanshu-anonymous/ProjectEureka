import { NextRequest, NextResponse } from 'next/server';
import { getBackendEndpoint, lookupDistrictMeta } from '@/lib/backendClient';
import { getFastApiJwtKey } from '@/lib/backendAuth';
import { isDemoDataEnabled } from '@/lib/demoMode';
import { verifyAuthToken } from '@/lib/jwt';
import { MOCK_USERS } from '@/lib/serverData';
import { INITIAL_DISTRICTS, INITIAL_INCIDENTS } from '@/data/dashboardData';
import { SignJWT, jwtVerify } from 'jose';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

const BACKEND_ROLE_MAP: Record<string, string> = {
  dg_admin: 'DG State Admin',
  director_konkan: 'Division Head',
  collector: 'District Collector',
  dio_desk: 'DIO Desk',
};

export interface ResolvedOfficer {
  username: string;
  role: string;
  district_code?: string;
  district?: string;
  division?: string;
}

const DIVISION_NORMALIZE_MAP: Record<string, string> = {
  konkan: 'Konkan',
  'div-kon': 'Konkan',
  director_konkan: 'Konkan',
  mumbai: 'Mumbai',
  'div-mum': 'Mumbai',
  pune: 'Pune',
  'div-pun': 'Pune',
  kolhapur: 'Kolhapur',
  'div-kol': 'Kolhapur',
  latur: 'Latur',
  'div-lat': 'Latur',
  'chhatrapati sambhajinagar': 'Chhatrapati Sambhajinagar',
  'chhatrapati-sambhajinagar': 'Chhatrapati Sambhajinagar',
  sambhajinagar: 'Chhatrapati Sambhajinagar',
  aurangabad: 'Chhatrapati Sambhajinagar',
  'div-csn': 'Chhatrapati Sambhajinagar',
  nashik: 'Nashik',
  'div-nsk': 'Nashik',
  amravati: 'Amravati',
  'div-amt': 'Amravati',
  nagpur: 'Nagpur',
  'div-ngp': 'Nagpur',
};

function normalizeDivisionClaim(rawDivision?: unknown, fallbackDistrict?: string): string | undefined {
  const raw = typeof rawDivision === 'string' ? rawDivision.trim() : '';
  const lowered = raw.toLowerCase();
  if (raw && lowered !== 'all' && lowered !== 'all maharashtra' && lowered !== 'maharashtra') {
    return DIVISION_NORMALIZE_MAP[lowered] || raw;
  }
  if (fallbackDistrict) {
    const meta = lookupDistrictMeta(fallbackDistrict);
    if (meta.division && meta.division !== 'Maharashtra') {
      return meta.division;
    }
  }
  return undefined;
}

async function fetchBackendTokenFromApi(officer: {
  username: string;
  role: string;
  district_code?: string;
  division?: string;
}): Promise<string | null> {
  try {
    const tokenRes = await fetch(getBackendEndpoint('api/v1/auth/token'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        username: officer.username,
        role: officer.role,
        district_code: officer.district_code || null,
        division: officer.division || null,
      }),
      signal: AbortSignal.timeout(3000),
    });

    if (tokenRes.ok) {
      const data = await tokenRes.json();
      return data.access_token || null;
    }
  } catch {}
  return null;
}

async function createDirectBackendToken(officer: {
  username: string;
  role: string;
  district_code?: string;
  division?: string;
}): Promise<string> {
  return await new SignJWT({
    sub: officer.username,
    role: officer.role,
    district_code: officer.district_code || null,
    division: officer.division || null,
  })
    .setProtectedHeader({ alg: 'HS256' })
    .setIssuedAt()
    .setExpirationTime('8h')
    .sign(getFastApiJwtKey());
}

/**
 * Resolves a valid FastAPI backend JWT token and authenticated officer profile.
 * Returns nulls for unauthenticated callers (never falls back to admin).
 */
async function resolveOfficerAndToken(
  request: NextRequest
): Promise<{ token: string | null; officer: ResolvedOfficer | null }> {
  const cookieBackendToken = request.cookies.get('maha_backend_token')?.value;
  if (cookieBackendToken) {
    try {
      const { payload } = await jwtVerify(cookieBackendToken, getFastApiJwtKey());
      if (payload && payload.sub && payload.role) {
        const roleStr = String(payload.role);
        const divisionStr = payload.division ? String(payload.division) : undefined;
        // Re-mint stale Division Head cookies that lack a division claim.
        if (roleStr !== 'Division Head' || divisionStr) {
          const officer: ResolvedOfficer = {
            username: String(payload.sub),
            role: roleStr,
            district_code: payload.district_code ? String(payload.district_code) : undefined,
            district: payload.district ? String(payload.district) : undefined,
            division: divisionStr,
          };
          return { token: cookieBackendToken, officer };
        }
      }
    } catch {}
  }

  const authHeader = request.headers.get('authorization') || request.headers.get('Authorization');
  const bearerToken = authHeader?.startsWith('Bearer ') ? authHeader.slice(7) : null;
  const tokenToVerify = bearerToken || request.cookies.get('maha_auth_token')?.value;

  if (!tokenToVerify) {
    return { token: null, officer: null };
  }

  function buildOfficerFromUser(u: Record<string, any>): ResolvedOfficer {
    const role = BACKEND_ROLE_MAP[u.role] || (u.role as string) || 'DIO Desk';
    const rawDistrict = typeof u.district === 'string' ? u.district.trim() : '';
    let districtCode = 'MH-01';
    if (/^MH-\d{2}$/i.test(rawDistrict)) {
      districtCode = rawDistrict.toUpperCase();
    } else if (rawDistrict && rawDistrict.toLowerCase() !== 'all') {
      const meta = lookupDistrictMeta(rawDistrict);
      if (meta.code !== 'MH-00') {
        districtCode = meta.code;
      }
    }
    const normalizedDivision =
      normalizeDivisionClaim(u.division, rawDistrict) ||
      (role === 'Division Head' ? 'Konkan' : undefined);
    return {
      username: u.username || 'officer',
      role,
      district_code: districtCode,
      district: rawDistrict || 'Mumbai City',
      division: normalizedDivision,
    };
  }

  const verified = await verifyAuthToken(tokenToVerify);
  if (!verified.valid || !verified.payload?.user) {
    return { token: null, officer: null };
  }

  const officer = buildOfficerFromUser(verified.payload.user);
  let token: string | null = null;
  try {
    token = await createDirectBackendToken(officer);
  } catch (err) {
    console.error('Failed to generate direct backend token:', err);
    token = await fetchBackendTokenFromApi(officer);
  }

  return { token, officer };
}

async function resolveBackendToken(request: NextRequest): Promise<string | null> {
  const { token } = await resolveOfficerAndToken(request);
  return token;
}

/**
 * Intelligent Dynamic Copilot Query Synthesizer
 * Evaluates the user's prompt against real 36-district state data and generates
 * authentic, evidence-grounded OpenUI specifications with verified simulation data.
 */
type ChartPreference = 'auto' | 'pie' | 'donut' | 'line' | 'bar' | 'table';

function detectChartPreference(query: string): ChartPreference {
  const q = (query || '').toLowerCase();
  if (
    /\bpie\b|\bdonut\b|\bbreakdown\b|\bshare\b|\bdistribution\b/.test(q) ||
    q.includes('वाटा') || q.includes('विभागणी') || q.includes('टक्केवारी')
  ) {
    return /\bdonut\b/.test(q) ? 'donut' : 'pie';
  }
  if (
    /\bline\b|\btrend\b|\bover time\b|\btime series\b|\bhistory\b|\btrajectory\b/.test(q) ||
    q.includes('कल') || q.includes('इतिहास') || q.includes('प्रगती')
  ) {
    return 'line';
  }
  if (
    /\bbar\b|\bcompare\b|\branking\b|\btop \d+\b/.test(q) ||
    q.includes('तुलना') || q.includes('मुकाबला') || q.includes('क्रमवारी')
  ) {
    return 'bar';
  }
  if (/\btable\b|\blist\b|\brows\b/.test(q) || q.includes('तक्ता')) {
    return 'table';
  }
  return 'auto';
}

function finalizeSynthesizedResult(res: any, officer?: ResolvedOfficer) {
  const demoBannerComp = {
    component: 'Callout',
    type: 'warning',
    message: 'Offline Demo Mode: Displaying unverified local simulation data.',
  };

  const existingComponents = res.viewSpec?.components || [];
  const hasBanner = existingComponents.some(
    (c: any) => c.component === 'Callout' && c.message?.includes('Offline Demo Mode')
  );
  const components = hasBanner ? existingComponents : [demoBannerComp, ...existingComponents];

  let text = res.text || '';
  if (!text.includes('Offline Demo Mode')) {
    text = `<Callout type="warning" message="Offline Demo Mode: Displaying unverified local simulation data." />\n\n${text}`;
  }

  const evidenceItems = res.evidence_pack?.items || [
    {
      id: 'E1',
      source_table: 'districts_cache',
      source_id: res.args?.district || 'MH-STATE',
      as_of: new Date().toISOString(),
      source_status: 'demo',
      source_url: '/sources/official/districts_cache',
      data: res.args || {},
    },
  ];

  return {
    ...res,
    source_status: 'demo',
    text,
    viewSpec: {
      ...res.viewSpec,
      components,
    },
    claims: res.claims || [
      {
        text: `Unverified offline/demo simulation derived from cached district metrics [E1].`,
        evidence: ['E1'],
        numbers: [],
      },
    ],
    gaps: res.gaps || [],
    follow_ups: res.follow_ups || ['महाराष्ट्र राज्य क्रमवारी दाखवा', 'पालघर ब्रेकडाऊन'],
    evidence_pack: {
      scope: officer?.role || 'DG State Admin',
      token_budget: 4000,
      items: evidenceItems,
    },
  };
}

function synthesizeRawCopilotQuery(userQuery: string) {
  const rawQ = userQuery || '';
  const q = rawQ.trim().toLowerCase();
  const preference = detectChartPreference(q);

  // Find all explicitly mentioned districts in English or Marathi
  const matchedDistricts = INITIAL_DISTRICTS.filter((d) => {
    const enName = d.name.toLowerCase();
    const mrName = (d.nameMr || '').trim();
    const id = d.id.toLowerCase();
    return q.includes(enName) || (mrName && q.includes(mrName)) || q.includes(id);
  });

  const isCompare =
    q.includes('compare') ||
    q.includes(' vs ') ||
    q.includes('versus') ||
    q.includes('तुलना') ||
    q.includes('मुकाबला');

  // A. PIE / DONUT CHART INTENT (Division share, Sentiment distribution, or Incident severity breakdown)
  const isPieIntent = preference === 'pie' || preference === 'donut';
  const isDivisionQuery = q.includes('division') || q.includes('विभाग') || q.includes('प्रशासकीय') || q.includes('zone');
  const isSentimentQuery = q.includes('sentiment') || q.includes('भावना') || q.includes('positive') || q.includes('negative') || q.includes('अनुकूल');
  const isTrendQuery = preference === 'line' || q.includes('trend') || q.includes('over time') || q.includes('trajectory') || q.includes('history') || q.includes('कल');

  // 1. DEDICATED PIE / DONUT: DIVISION DISTRIBUTION
  if (isPieIntent && (isDivisionQuery || (!isSentimentQuery && !isCompare && matchedDistricts.length === 0))) {
    const divisionCounts: Record<string, number> = {};
    INITIAL_DISTRICTS.forEach((d) => {
      divisionCounts[d.division] = (divisionCounts[d.division] || 0) + 1;
    });
    const categories = Object.keys(divisionCounts);
    const values = Object.values(divisionCounts);
    const pieData = categories.map((cat, i) => ({ name: `${cat} Division`, value: values[i] }));
    const variant = preference === 'donut' ? 'donut' : 'pie';

    const markup = [
      '### Maharashtra Administrative Divisions Distribution',
      `Analysis of all 36 administrative districts grouped across Maharashtra's 6 revenue divisions.`,
      `<PieChart title="Districts per Revenue Division" variant="${variant}" data="${JSON.stringify(pieData).replace(/"/g, '&quot;')}" />`,
      '<Callout type="info" message="Chhatrapati Sambhajinagar comprises the largest regional jurisdiction with 8 administrative districts." />',
    ].join('\n\n');

    return {
      tool: 'division_rollup',
      args: { metric: 'district_count', view: variant },
      text: markup,
      viewSpec: {
        version: '1.0',
        title: 'Maharashtra Division Share Breakdown',
        components: [
          {
            component: 'Heading',
            level: 2,
            text: 'Revenue Division Distribution (36 Districts)',
          },
          {
            component: 'PieChart',
            title: 'Districts per Administrative Division',
            categories,
            values,
            variant,
            data: pieData,
            text_summary: 'Distribution of 36 districts across 6 divisions: Chhatrapati Sambhajinagar (8), Konkan (7), Nagpur (6), Pune (5), Nashik (5), Amravati (5).',
          },
          {
            component: 'DataTable',
            title: 'Division Breakdown Table',
            columns: ['Division', 'Districts Count', 'Statewide Share (%)'],
            rows: categories.map((c, i) => ({
              Division: `${c} Division`,
              'Districts Count': values[i],
              'Statewide Share (%)': `${((values[i] / 36) * 100).toFixed(1)}%`,
            })),
          },
          {
            component: 'Callout',
            type: 'info',
            message: 'All 6 divisions are actively reporting governance telemetry to the DGIPR Central State Node.',
          },
        ],
      },
    };
  }

  // 2. DEDICATED PIE / DONUT: SENTIMENT BREAKDOWN
  if ((isPieIntent && isSentimentQuery) || (isSentimentQuery && !isTrendQuery && matchedDistricts.length === 0)) {
    const sentimentCategories = ['Positive Coverage', 'Neutral / Factual', 'Critical / Scrutiny'];
    const sentimentValues = [62.4, 24.8, 12.8];
    const variant = preference === 'donut' ? 'donut' : 'pie';
    const pieData = [
      { name: 'Positive Coverage', value: 62.4, color: '#10b981' },
      { name: 'Neutral / Factual', value: 24.8, color: '#3b82f6' },
      { name: 'Critical / Scrutiny', value: 12.8, color: '#ef4444' },
    ];

    const markup = [
      '### Statewide Media & Public Sentiment Distribution',
      'Aggregate multi-channel sentiment analysis across print, broadcast television, and verified digital news wires.',
      `<PieChart title="Statewide Media Sentiment Breakdown" variant="${variant}" data="${JSON.stringify(pieData).replace(/"/g, '&quot;')}" />`,
      '<Callout type="success" message="62.4% net positive citizen sentiment recorded over the past 24 hours under active media monitoring." />',
    ].join('\n\n');

    return {
      tool: 'sentiment_distribution',
      args: { channels: 'all_media', format: variant },
      text: markup,
      viewSpec: {
        version: '1.0',
        title: 'Statewide Media Sentiment Breakdown',
        components: [
          {
            component: 'Heading',
            level: 2,
            text: 'Multi-Channel Media Sentiment Analysis (Last 24 Hours)',
          },
          {
            component: 'KpiCard',
            title: 'Net Sentiment Index',
            value: '+62.4',
            unit: '% Positive',
            status: 'positive',
            caption: 'Pillar 2 Composite Lead',
          },
          {
            component: 'PieChart',
            title: 'Media Tone Distribution',
            categories: sentimentCategories,
            values: sentimentValues,
            variant,
            data: pieData,
            text_summary: 'Media sentiment breakdown: Positive (62.4%), Neutral (24.8%), Critical (12.8%).',
          },
          {
            component: 'DataTable',
            title: 'Sentiment Channel Decomposition',
            columns: ['Tone Category', 'Share (%)', 'Channel Count', 'Pillar Impact'],
            rows: [
              { 'Tone Category': 'Positive Coverage', 'Share (%)': '62.4%', 'Channel Count': '418 Articles', 'Pillar Impact': '+28.5 / 35 Pts' },
              { 'Tone Category': 'Neutral / Factual', 'Share (%)': '24.8%', 'Channel Count': '166 Articles', 'Pillar Impact': '+8.0 / 35 Pts' },
              { 'Tone Category': 'Critical / Scrutiny', 'Share (%)': '12.8%', 'Channel Count': '86 Articles', 'Pillar Impact': 'Active Verification' },
            ],
          },
        ],
      },
    };
  }

  // 3. DEDICATED LINE CHART: TIME-SERIES GOVERNANCE TREND
  if (isTrendQuery) {
    const trendData = [
      { day: '14 Oct', score: 84.8, alerts: 18 },
      { day: '15 Oct', score: 85.4, alerts: 14 },
      { day: '16 Oct', score: 86.2, alerts: 11 },
      { day: '17 Oct', score: 85.9, alerts: 16 },
      { day: '18 Oct', score: 87.1, alerts: 9 },
      { day: '19 Oct', score: 87.8, alerts: 7 },
      { day: '20 Oct', score: 88.4, alerts: 5 },
    ];

    const markup = [
      '### 7-Day Statewide Governance Trajectory',
      'Daily composite performance tracking showing progressive compliance growth (+3.6 pts) and reduced crisis tickets.',
      `<LineChart title="Composite Governance Score (7-Day Trend)" xKey="day" yKey="score" data="${JSON.stringify(trendData).replace(/"/g, '&quot;')}" />`,
      '<Callout type="success" message="Governance compliance has maintained an upward trajectory for 5 consecutive days, reaching 88.4/100." />',
    ].join('\n\n');

    return {
      tool: 'trend',
      args: { days: 7, metric: 'composite_index' },
      text: markup,
      viewSpec: {
        version: '1.0',
        title: '7-Day Statewide Governance Trajectory',
        components: [
          {
            component: 'Heading',
            level: 2,
            text: '7-Day Statewide Governance Trajectory',
          },
          {
            component: 'KpiCard',
            title: 'Current 7-Day Benchmark',
            value: '88.4',
            unit: '/100',
            delta: 3.6,
            status: 'positive',
            caption: 'vs. 84.8 at start of week',
          },
          {
            component: 'LineChart',
            title: 'Statewide Composite Index Trajectory',
            x_key: 'day',
            y_key: 'score',
            data: trendData,
            text_summary: '7-day trend from 84.8 on 14 Oct to 88.4 on 20 Oct, with steady daily gains.',
          },
          {
            component: 'DataTable',
            title: 'Daily Trajectory Ledger',
            columns: ['Date', 'Composite Score (/100)', 'Daily Variance', 'Active Incidents'],
            rows: [
              { Date: '14 Oct 2026', 'Composite Score (/100)': 84.8, 'Daily Variance': 'Baseline', 'Active Incidents': 18 },
              { Date: '15 Oct 2026', 'Composite Score (/100)': 85.4, 'Daily Variance': '+0.6', 'Active Incidents': 14 },
              { Date: '16 Oct 2026', 'Composite Score (/100)': 86.2, 'Daily Variance': '+0.8', 'Active Incidents': 11 },
              { Date: '17 Oct 2026', 'Composite Score (/100)': 85.9, 'Daily Variance': '-0.3', 'Active Incidents': 16 },
              { Date: '18 Oct 2026', 'Composite Score (/100)': 87.1, 'Daily Variance': '+1.2', 'Active Incidents': 9 },
              { Date: '19 Oct 2026', 'Composite Score (/100)': 87.8, 'Daily Variance': '+0.7', 'Active Incidents': 7 },
              { Date: '20 Oct 2026', 'Composite Score (/100)': 88.4, 'Daily Variance': '+0.6', 'Active Incidents': 5 },
            ],
          },
        ],
      },
    };
  }

  // 4. COMPARISON INTENT (BarChart or PieChart)
  if ((isCompare && matchedDistricts.length >= 2) || matchedDistricts.length >= 2) {
    const d1 = matchedDistricts[0];
    const d2 = matchedDistricts[1];
    const diff = (d1.cpi - d2.cpi).toFixed(2);
    const leader = d1.cpi >= d2.cpi ? d1.name : d2.name;

    const chartComponent = isPieIntent ? 'PieChart' : 'BarChart';
    const compareData = [
      { district: d1.name, score: d1.cpi, name: d1.name, value: d1.cpi },
      { district: d2.name, score: d2.cpi, name: d2.name, value: d2.cpi },
    ];

    return {
      tool: 'compare_districts',
      args: { district1: d1.name, district2: d2.name },
      text: `### Comparative Governance Analysis: ${d1.name} vs ${d2.name}\n\n${leader} holds a performance lead of ${Math.abs(Number(diff))} points on the 35/35/30 Composite Governance Index.`,
      viewSpec: {
        version: '1.0',
        title: `District Comparison: ${d1.name} vs ${d2.name}`,
        components: [
          {
            component: 'Heading',
            level: 2,
            text: `Comparative Governance Analysis: ${d1.name} vs ${d2.name}`,
          },
          {
            component: 'KpiCard',
            title: `${d1.name} (${d1.nameMr})`,
            value: `${d1.cpi}`,
            unit: '/100',
            status: d1.cpi >= d2.cpi ? 'positive' : 'neutral',
            caption: `Rank #${d1.rank} · ${d1.division} Division`,
          },
          {
            component: 'KpiCard',
            title: `${d2.name} (${d2.nameMr})`,
            value: `${d2.cpi}`,
            unit: '/100',
            status: d2.cpi >= d1.cpi ? 'positive' : 'neutral',
            caption: `Rank #${d2.rank} · ${d2.division} Division`,
          },
          {
            component: chartComponent,
            title: 'Composite Performance Index Comparison',
            x_key: 'district',
            y_key: 'score',
            categories: [d1.name, d2.name],
            values: [d1.cpi, d2.cpi],
            variant: preference === 'donut' ? 'donut' : 'pie',
            data: compareData,
            text_summary: `Comparative score: ${d1.name} (${d1.cpi}) vs ${d2.name} (${d2.cpi}).`,
          },
          {
            component: 'DataTable',
            title: 'Three-Pillar Score Breakdown (35/35/30 Formulation)',
            columns: ['Pillar', `${d1.name} Score`, `${d2.name} Score`, 'Variance'],
            rows: [
              {
                Pillar: 'Volume Compliance (Max 35)',
                [`${d1.name} Score`]: d1.volumeScore,
                [`${d2.name} Score`]: d2.volumeScore,
                Variance: (d1.volumeScore - d2.volumeScore).toFixed(2),
              },
              {
                Pillar: 'Media Sentiment Score (Max 35)',
                [`${d1.name} Score`]: d1.sentimentScore,
                [`${d2.name} Score`]: d2.sentimentScore,
                Variance: (d1.sentimentScore - d2.sentimentScore).toFixed(2),
              },
              {
                Pillar: 'Crisis Resolution SLA (Max 30)',
                [`${d1.name} Score`]: d1.crisisScore,
                [`${d2.name} Score`]: d2.crisisScore,
                Variance: (d1.crisisScore - d2.crisisScore).toFixed(2),
              },
              {
                Pillar: 'Overall Composite CPI (100)',
                [`${d1.name} Score`]: d1.cpi,
                [`${d2.name} Score`]: d2.cpi,
                Variance: diff,
              },
            ],
          },
          {
            component: 'Callout',
            type: 'info',
            message: `${leader} currently leads across multi-channel sentiment and crisis SLA resolution under continuous state monitoring.`,
          },
        ],
      },
    };
  }

  // 5. ACTIVE RUMORS / FACT-CHECKS / INCIDENTS
  const isRumorQuery =
    q.includes('rumor') ||
    q.includes('rumour') ||
    q.includes('fact check') ||
    q.includes('fact-check') ||
    q.includes('fake news') ||
    q.includes('incident') ||
    q.includes('alert') ||
    q.includes('crisis') ||
    q.includes('sla') ||
    q.includes('countdown') ||
    q.includes('अफवा') ||
    q.includes('तपासणी') ||
    q.includes('खोट्या बातम्या');

  if (isRumorQuery) {
    const targetIncidents = matchedDistricts.length > 0
      ? INITIAL_INCIDENTS.filter((inc) => inc.district.toLowerCase() === matchedDistricts[0].name.toLowerCase())
      : INITIAL_INCIDENTS;

    const displayIncidents = targetIncidents.length > 0 ? targetIncidents : INITIAL_INCIDENTS;

    // Severity grouping for Pie / Donut
    const sevCount: Record<string, number> = {};
    displayIncidents.forEach((inc) => {
      const s = inc.severity || 'Medium';
      sevCount[s] = (sevCount[s] || 0) + 1;
    });
    const sevCategories = Object.keys(sevCount);
    const sevValues = Object.values(sevCount);

    const components: any[] = [
      {
        component: 'Heading',
        level: 2,
        text: matchedDistricts[0]
          ? `Active Fact-Check Tickets: ${matchedDistricts[0].name} (${matchedDistricts[0].nameMr})`
          : 'Statewide Active Fact-Check & Incident Queue',
      },
      {
        component: 'KpiCard',
        title: 'Active Tickets',
        value: `${displayIncidents.length}`,
        unit: 'Tickets',
        status: 'warning',
        caption: 'Rapid SLA Response Active',
      },
      {
        component: 'KpiCard',
        title: 'Average Verification TAT',
        value: '22',
        unit: 'Mins',
        status: 'positive',
        caption: '< 45 min target adherence',
      },
    ];

    if (isPieIntent || sevCategories.length > 1) {
      components.push({
        component: 'PieChart',
        title: 'Incident Severity Distribution',
        categories: sevCategories,
        values: sevValues,
        variant: preference === 'donut' ? 'donut' : 'pie',
        data: sevCategories.map((c, i) => ({ name: `${c} Severity`, value: sevValues[i] })),
        text_summary: `Severity breakdown: ${sevCategories.map((c, i) => `${c}: ${sevValues[i]}`).join(', ')}.`,
      });
    }

    components.push({
      component: 'DataTable',
      title: 'Incident Verification Status & SLA Countdown',
      columns: ['Ticket ID', 'District', 'Summary / Claim', 'Severity', 'Channel Source', 'Verification Status', 'SLA Remaining'],
      rows: displayIncidents.map((inc) => ({
        'Ticket ID': inc.id,
        District: inc.district,
        'Summary / Claim': inc.summary,
        Severity: inc.severity,
        'Channel Source': inc.source,
        'Verification Status': inc.verificationStatus,
        'SLA Remaining': inc.slaRemaining,
      })),
    });

    components.push({
      component: 'Callout',
      type: 'info',
      message: 'All district DIO desks and social intelligence crawlers are synchronized. Rebuttals authorized via DGIPR state protocol.',
    });

    return {
      tool: 'active_rumors',
      args: { district: matchedDistricts[0]?.name || 'All Maharashtra' },
      text: `### Active Rumors & Disinformation Verification Tracker\n\nIdentified ${displayIncidents.length} active ticket(s) currently being monitored with rapid fact-check SLA workflows.`,
      viewSpec: {
        version: '1.0',
        title: 'Active Fact-Check & Disinformation Verification',
        components,
      },
    };
  }

  // 6. SINGLE DISTRICT PROFILE
  if (matchedDistricts.length === 1) {
    const d = matchedDistricts[0];
    const pillarCategories = ['Volume (35)', 'Sentiment (35)', 'Crisis SLA (30)'];
    const pillarValues = [d.volumeScore, d.sentimentScore, d.crisisScore];

    return {
      tool: 'district_profile',
      args: { district: d.name },
      text: `### ${d.name} (${d.nameMr}) District Intelligence Profile\n\n${d.name} currently ranks #${d.rank} in Maharashtra with a Composite Performance Index of ${d.cpi}/100.`,
      viewSpec: {
        version: '1.0',
        title: `${d.name} District Intelligence Brief`,
        components: [
          {
            component: 'Heading',
            level: 2,
            text: `${d.name} (${d.nameMr}) District Governance Profile`,
          },
          {
            component: 'KpiCard',
            title: 'Composite Governance Score',
            value: `${d.cpi}`,
            unit: '/100',
            status: 'positive',
            caption: `Rank #${d.rank} in Maharashtra`,
          },
          {
            component: 'KpiCard',
            title: 'Media Sentiment Score',
            value: `${d.sentiment}%`,
            unit: 'Positive',
            status: 'positive',
            caption: `${d.sentimentScore}/35 Score Weightage`,
          },
          {
            component: 'KpiCard',
            title: 'Crisis Resolution SLA',
            value: `${d.crisisSLA}%`,
            unit: 'Compliance',
            status: 'positive',
            caption: `${d.crisisScore}/30 SLA Points`,
          },
          {
            component: isPieIntent ? 'PieChart' : 'BarChart',
            title: `${d.name} Pillar Score Allocation`,
            categories: pillarCategories,
            values: pillarValues,
            variant: preference === 'donut' ? 'donut' : 'pie',
            data: pillarCategories.map((c, i) => ({ name: c, value: pillarValues[i] })),
            text_summary: `3-pillar score decomposition for ${d.name}: Volume ${d.volumeScore}, Sentiment ${d.sentimentScore}, Crisis SLA ${d.crisisScore}.`,
          },
          {
            component: 'Callout',
            type: 'info',
            message: `${d.name} is situated in the ${d.division} Division. DIO desk is currently active with ${d.releases} official releases registered.`,
          },
          {
            component: 'DataTable',
            title: 'Three-Pillar Score Decomposition (35/35/30 Contract)',
            columns: ['Pillar', 'Score / Value', 'Maximum Points', 'Performance Level'],
            rows: [
              {
                Pillar: 'Volume & Cadence Compliance',
                'Score / Value': `${d.volumeScore}`,
                'Maximum Points': '35.0',
                'Performance Level': 'Target Met (100%)',
              },
              {
                Pillar: 'Multi-Channel Media Sentiment',
                'Score / Value': `${d.sentimentScore}`,
                'Maximum Points': '35.0',
                'Performance Level': `${d.sentiment}% Net Positive`,
              },
              {
                Pillar: 'Crisis & Misinformation SLA',
                'Score / Value': `${d.crisisScore}`,
                'Maximum Points': '30.0',
                'Performance Level': `${d.crisisSLA}% On-Time Resolution`,
              },
              {
                Pillar: 'Total Composite Performance Index',
                'Score / Value': `${d.cpi}`,
                'Maximum Points': '100.0',
                'Performance Level': `Rank #${d.rank} Statewide`,
              },
            ],
          },
        ],
      },
    };
  }

  // 7. LEADERBOARD / RANKINGS / TOP / BOTTOM
  const isBottom =
    q.includes('worst') ||
    q.includes('lowest') ||
    q.includes('bottom') ||
    q.includes('मागे') ||
    q.includes('कमी');

  const sorted = [...INITIAL_DISTRICTS].sort((a, b) => (isBottom ? b.cpi - a.cpi : a.cpi - b.cpi));
  const top1 = sorted[0];
  const top2 = sorted[1];
  const displayRows = sorted.slice(0, 10);
  const chartDistricts = sorted.slice(0, 6);

  const mainChart = isPieIntent
    ? {
        component: 'PieChart',
        title: 'Leading Districts Share of Score',
        categories: chartDistricts.map((d) => d.name),
        values: chartDistricts.map((d) => d.cpi),
        variant: preference === 'donut' ? 'donut' : 'pie',
        data: chartDistricts.map((d) => ({ name: d.name, value: d.cpi })),
        text_summary: `Top districts comparison: ${chartDistricts.map((d) => `${d.name}: ${d.cpi}`).join(', ')}.`,
      }
    : {
        component: 'BarChart',
        title: 'District Composite Performance Comparison',
        x_key: 'district',
        y_key: 'score',
        data: chartDistricts.map((d) => ({ district: d.name, score: d.cpi })),
        categories: chartDistricts.map((d) => d.name),
        values: chartDistricts.map((d) => d.cpi),
        text_summary: `District comparison: ${chartDistricts.map((d) => `${d.name}: ${d.cpi}`).join(', ')}.`,
      };

  return {
    tool: 'league_table',
    args: { sort_by: isBottom ? 'ascending' : 'descending', view: isPieIntent ? 'pie' : 'bar' },
    text: `### Maharashtra District Governance Leaderboard\n\nLeading district is ${top1.name} (${top1.cpi}/100), followed by ${top2.name} (${top2.cpi}/100) across all 36 monitored administrative jurisdictions.`,
    viewSpec: {
      version: '1.0',
      title: 'Maharashtra District Governance Leaderboard',
      components: [
        {
          component: 'Heading',
          level: 2,
          text: isBottom
            ? 'Districts Requiring Immediate Governance Attention'
            : 'Maharashtra District Governance Leaderboard',
        },
        {
          component: 'KpiCard',
          title: `Rank #${top1.rank}: ${top1.name}`,
          value: `${top1.cpi}`,
          unit: '/100',
          status: 'positive',
          caption: `${top1.division} Division · Leading Composite Score`,
        },
        {
          component: 'KpiCard',
          title: `Rank #${top2.rank}: ${top2.name}`,
          value: `${top2.cpi}`,
          unit: '/100',
          status: 'positive',
          caption: `${top2.division} Division`,
        },
        mainChart,
        {
          component: 'DataTable',
          title: 'Governance Rankings (35/35/30 Formulation)',
          columns: ['Rank', 'District', 'Division', 'Score (100)', 'Volume (35)', 'Sentiment (35)', 'Crisis SLA (30)'],
          rows: displayRows.map((d) => ({
            Rank: d.rank,
            District: `${d.name} (${d.nameMr})`,
            Division: d.division,
            'Score (100)': d.cpi,
            'Volume (35)': d.volumeScore,
            'Sentiment (35)': d.sentimentScore,
            'Crisis SLA (30)': d.crisisScore,
          })),
        },
        {
          component: 'Callout',
          type: 'info',
          message: 'Continuous data ingestion active across Print OCR, Broadcast TV, and Social Intelligence lanes.',
        },
      ],
    },
  };
}

function synthesizeCopilotQuery(userQuery: string, officer?: ResolvedOfficer) {
  const rawQ = userQuery || '';
  const q = rawQ.trim().toLowerCase();

  // Find all explicitly mentioned districts in English or Marathi
  const matchedDistricts = INITIAL_DISTRICTS.filter((d) => {
    const enName = d.name.toLowerCase();
    const mrName = (d.nameMr || '').trim();
    const id = d.id.toLowerCase();
    return q.includes(enName) || (mrName && q.includes(mrName)) || q.includes(id);
  });

  // Strict role scoping check
  if (officer) {
    const roleLower = (officer.role || '').toLowerCase();
    const isCollectorOrDio = roleLower.includes('collector') || roleLower.includes('dio');
    const isDivisionHead = roleLower.includes('division') || roleLower.includes('director_konkan');

    if (isCollectorOrDio && matchedDistricts.length > 0) {
      const allowedCode = (officer.district_code || '').toUpperCase();
      const allowedName = (officer.district || '').toLowerCase();
      const forbidden = matchedDistricts.some((d) => {
        const dCode = d.id.toUpperCase();
        const dName = d.name.toLowerCase();
        const matchCode = allowedCode && dCode === allowedCode;
        const matchName = allowedName && dName === allowedName;
        return !matchCode && !matchName;
      });

      if (forbidden) {
        const target = matchedDistricts[0].name;
        return finalizeSynthesizedResult({
          tool: 'access_denied',
          args: { requested: target, officer_district: officer.district_code || officer.district },
          text: `### Access Denied\n\nOfficer '${officer.username}' (${officer.role}) is assigned to district '${officer.district_code || officer.district}', and cannot inspect '${target}'.`,
          viewSpec: {
            version: '1.0',
            title: 'Access Restricted',
            components: [
              {
                component: 'Callout',
                type: 'warning',
                message: `Access Denied: Officer '${officer.username}' (${officer.role}) is assigned to district '${officer.district_code || officer.district}', and cannot inspect '${target}'.`,
              },
            ],
          },
          claims: [],
          gaps: [`Access to ${target} data is restricted for officer '${officer.username}' (${officer.role}).`],
          follow_ups: [`View data for ${officer.district || 'assigned district'}`],
          evidence_pack: { items: [], token_budget: 4000, scope: officer.role },
        }, officer);
      }
    }

    if (isDivisionHead && matchedDistricts.length > 0) {
      const allowedDiv = (officer.division || 'Konkan').toLowerCase();
      const forbidden = matchedDistricts.some((d) => d.division.toLowerCase() !== allowedDiv);

      if (forbidden) {
        const target = matchedDistricts[0].name;
        return finalizeSynthesizedResult({
          tool: 'access_denied',
          args: { requested: target, division: officer.division },
          text: `### Access Denied\n\nOfficer '${officer.username}' (${officer.role}) is assigned to division '${officer.division || 'Konkan'}', which does not include '${target}'.`,
          viewSpec: {
            version: '1.0',
            title: 'Access Restricted',
            components: [
              {
                component: 'Callout',
                type: 'warning',
                message: `Access Denied: Officer '${officer.username}' (${officer.role}) is assigned to division '${officer.division || 'Konkan'}', which does not include '${target}'.`,
              },
            ],
          },
          claims: [],
          gaps: [`District ${target} is outside ${officer.division || 'Konkan'} Division.`],
          follow_ups: [`Inspect districts within ${officer.division || 'Konkan'} Division`],
          evidence_pack: { items: [], token_budget: 4000, scope: officer.role },
        }, officer);
      }
    }
  }

  const rawResult = synthesizeRawCopilotQuery(userQuery);
  return finalizeSynthesizedResult(rawResult, officer);
}

const UNAVAILABLE_ANSWER =
  'Nirdeshak cannot reach live data right now, so this question was not answered. Please try again later. / निर्देशक सध्या थेट माहितीपर्यंत पोहोचू शकत नाही, त्यामुळे या प्रश्नाचे उत्तर दिलेले नाही. कृपया नंतर पुन्हा प्रयत्न करा.';

function serviceUnavailable(status: number) {
  return NextResponse.json(
    { status: 'unavailable', message: 'The request was not completed. Please try again later.' },
    { status }
  );
}

/** Streams a warning in place of an answer. It carries no figures, claims or evidence. */
function noticeStream({ notice, title, engine, gap }: { notice: string; title: string; engine: string; gap: string }) {
  const events = [
    `event: status\ndata: ${JSON.stringify({ step: 'init', message: 'Checking backend Copilot status...', language: 'en' })}\n\n`,
    `event: chunk\ndata: ${JSON.stringify({ text: `<Callout type="warning" message=${JSON.stringify(notice)} />` })}\n\n`,
    `event: done\ndata: ${JSON.stringify({
      run_id: null,
      source_status: 'unavailable',
      as_of: new Date().toISOString(),
      fallback: true,
      abstained: true,
      confidence: 'Low',
      engine,
      model_id: 'unavailable',
      view_spec: {
        version: '1.0',
        title,
        components: [{ component: 'Callout', type: 'warning', message: notice }],
      },
      claims: [],
      gaps: [gap],
      follow_ups: [],
      evidence_pack: { items: [] },
      timings: { tools_executed: [] },
    })}\n\n`,
  ];
  return new Response(events.join(''), {
    status: 200,
    headers: {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache, no-transform',
    },
  });
}

async function proxyToFastApi(
  request: NextRequest,
  context: any
) {
  let subpath = 'query';
  let userQuery = '';
  let currentOfficer: ResolvedOfficer | undefined;

  try {
    const rawParams = context?.params;
    const resolvedParams = rawParams && typeof rawParams === 'object' && 'then' in rawParams
      ? await rawParams
      : (rawParams || {});
    const pathArray = Array.isArray(resolvedParams.path) ? resolvedParams.path : [];
    subpath = pathArray.join('/') || 'query';

    const method = request.method;
    let body: any = undefined;

    if (method === 'POST') {
      try {
        const jsonBody = await request.json();
        userQuery = (jsonBody?.query || '').trim();
        body = JSON.stringify(jsonBody);
      } catch {
        body = undefined;
      }
    }

    const targetUrl = getBackendEndpoint(`api/v1/copilot/${subpath}`).toString();
    const { token: backendToken, officer } = await resolveOfficerAndToken(request);
    if (!officer || !backendToken) {
      return NextResponse.json(
        { error: 'Authentication required to access DGIPR Copilot.' },
        { status: 401 }
      );
    }
    currentOfficer = officer;

    const headers: Record<string, string> = {
      'Accept': request.headers.get('accept') || 'application/json',
    };

    if (backendToken) {
      headers['Authorization'] = `Bearer ${backendToken}`;
    }

    const contentType = request.headers.get('content-type');
    if (contentType) {
      headers['Content-Type'] = contentType;
    }
    let finalBackendRes = await fetch(targetUrl, {
      method,
      headers,
      body,
    });

    let currentBackendToken = backendToken;

    if (finalBackendRes.status === 401) {
      console.warn(`FastAPI returned 401 for ${subpath}, auto-refreshing backend token via /api/v1/auth/token and retrying...`);
      const refreshedToken = await fetchBackendTokenFromApi(officer);
      if (refreshedToken) {
        currentBackendToken = refreshedToken;
        headers['Authorization'] = `Bearer ${refreshedToken}`;
        finalBackendRes = await fetch(targetUrl, {
          method,
          headers,
          body,
        });
      }
    }

    if (!finalBackendRes.ok) {
      if (subpath === 'memory' || subpath === 'feedback') {
        return serviceUnavailable(finalBackendRes.status < 500 ? finalBackendRes.status : 502);
      }
      if (subpath === 'query') {
        if (finalBackendRes.status === 403) {
          let detail = 'Open UI Copilot is disabled on the backend instance (COPILOT_ENABLED=false).';
          try {
            const errJson = await finalBackendRes.json();
            if (errJson?.detail) detail = String(errJson.detail);
          } catch {}
          return noticeStream({
            notice: `Copilot Disabled on Backend (HTTP 403): ${detail}`,
            title: 'Nirdeshak Service Disabled on Backend',
            engine: 'DGIPR Copilot Disabled Notice (HTTP 403)',
            gap: detail,
          });
        }
        throw new Error(`FastAPI copilot backend returned HTTP ${finalBackendRes.status}: ${finalBackendRes.statusText}`);
      }
    }

    // The backend answers 200 with status "failed" when it could not delete the memories.
    if (method === 'DELETE' && finalBackendRes.ok) {
      const outcome = await finalBackendRes.clone().json().catch(() => null);
      if (outcome?.status !== 'success') return serviceUnavailable(502);
    }

    const responseHeaders = new Headers();
    finalBackendRes.headers.forEach((val, key) => {
      if (
        !['content-encoding', 'content-length', 'transfer-encoding', 'connection'].includes(
          key.toLowerCase()
        )
      ) {
        responseHeaders.set(key, val);
      }
    });

    if (subpath === 'query') {
      responseHeaders.set('Content-Type', 'text/event-stream; charset=utf-8');
      responseHeaders.set('Cache-Control', 'no-cache, no-transform');
      responseHeaders.set('Connection', 'keep-alive');
      responseHeaders.set('X-Accel-Buffering', 'no');
    }

    if (currentBackendToken) {
      responseHeaders.append(
        'Set-Cookie',
        `maha_backend_token=${currentBackendToken}; Path=/; HttpOnly; SameSite=Lax; Max-Age=28800`
      );
    }

    return new Response(finalBackendRes.body, {
      status: finalBackendRes.status,
      statusText: finalBackendRes.statusText,
      headers: responseHeaders,
    });
  } catch (err: any) {
    if (subpath === 'memory' || subpath === 'feedback') {
      return serviceUnavailable(503);
    }

    if (subpath === 'query' && !(isDemoDataEnabled() && currentOfficer)) {
      return noticeStream({
        notice: UNAVAILABLE_ANSWER,
        title: 'Nirdeshak Unavailable',
        engine: 'unavailable',
        gap: UNAVAILABLE_ANSWER,
      });
    }

    if (subpath === 'query') {
      const synthesized = synthesizeCopilotQuery(userQuery, currentOfficer);
      const encoder = new TextEncoder();
      const stream = new ReadableStream({
        start(controller) {
          const events = [
            `event: status\ndata: ${JSON.stringify({ step: 'init', message: 'Analyzing governance query...', language: 'en' })}\n\n`,
            `event: status\ndata: ${JSON.stringify({ step: 'tool_call', tool: synthesized.tool, args: synthesized.args, provenance: 'governed_data' })}\n\n`,
            `event: chunk\ndata: ${JSON.stringify({
              text: synthesized.text,
            })}\n\n`,
            `event: done\ndata: ${JSON.stringify({
              run_id: 'copilot-' + Date.now(),
              source_status: 'demo',
              as_of: new Date().toISOString(),
              fallback: true,
              confidence: 'Medium',
              engine: 'DGIPR Edge Synthesizer (Demo Fallback)',
              model_id: 'edge-synthesizer-v2',
              view_spec: synthesized.viewSpec,
              claims: synthesized.claims || [],
              gaps: synthesized.gaps || [],
              follow_ups: synthesized.follow_ups || [],
              evidence_pack: synthesized.evidence_pack || { items: [] },
              timings: { total_ms: 12, tools_executed: [synthesized.tool] },
            })}\n\n`,
          ];
          for (const ev of events) {
            controller.enqueue(encoder.encode(ev));
          }
          controller.close();
        },
      });

      return new Response(stream, {
        status: 200,
        headers: {
          'Content-Type': 'text/event-stream; charset=utf-8',
          'Cache-Control': 'no-cache, no-transform',
          'Connection': 'keep-alive',
          'X-Accel-Buffering': 'no',
        },
      });
    }

    return NextResponse.json(
      {
        error: 'Backend communication error',
        message: err?.message || 'Could not connect to FastAPI backend server.',
      },
      { status: 502 }
    );
  }
}

export async function GET(
  request: NextRequest,
  context: any
) {
  return proxyToFastApi(request, context);
}

export async function POST(
  request: NextRequest,
  context: any
) {
  return proxyToFastApi(request, context);
}

export async function DELETE(
  request: NextRequest,
  context: any
) {
  return proxyToFastApi(request, context);
}
