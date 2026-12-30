// No '@/' path aliases here, so Node's test runner can import this file directly.
import { MAHARASHTRA_36_DISTRICTS } from './liveEndpoints.ts';

interface Dataset<Row> {
  source: string;
  source_url?: string;
  period?: string;
  period_mr?: string;
  collected: string;
  rows: Row[];
}

export interface DepartmentGrievances {
  department: string;
  total: number;
  resolved: number;
  pending: number;
}

export type GrievanceOffice = 'collector' | 'zilla_parishad' | 'police';

export interface DistrictGrievances {
  district_code: string;
  office: GrievanceOffice;
  total: number;
  pending: number;
}

export interface OfficialHoarding {
  district_code: string;
  city: string;
  land: 'municipal' | 'private';
  kind: string;
  place: string;
  size_ft: string;
  count: number | null;
}

export interface InformationOffice {
  district_code: string | null;
  office: string;
  phone: string | null;
  email: string | null;
}

export interface PublicRecords {
  departments: Dataset<DepartmentGrievances> & { total: Omit<DepartmentGrievances, 'department'> };
  district_grievances: Dataset<DistrictGrievances>;
  hoardings: Dataset<OfficialHoarding> & { source_urls: string[] };
  offices: Dataset<InformationOffice>;
  accounts: Dataset<{ owner: string; url: string }>;
}

export interface VideoChannel {
  channel: string;
  checked_at: string;
  videos: Array<{ channel: string; video_id: string; title: string; published: string }>;
}

/** The period a dataset covers, in the reader's language. */
export const periodOf = (data: { period?: string; period_mr?: string }, language: string) => (language === 'mr' && data.period_mr) || data.period;

const slug = (name: string) => name.toLowerCase().replace(/\s+/g, '-');
const CODE_BY_ID = new Map(MAHARASHTRA_36_DISTRICTS.map((district) => [slug(district.name), district.code]));

/** District code for a name or id such as "Mumbai City" or "mumbai-city". */
export const codeOfDistrict = (nameOrId?: string | null): string | undefined => CODE_BY_ID.get(slug(nameOrId ?? ''));

/** The district information office itself, not a divisional or sub-office in the same district. */
export function districtOffice(offices: InformationOffice[], nameOrId?: string | null): InformationOffice | undefined {
  const code = codeOfDistrict(nameOrId);
  return code ? offices.find((office) => office.district_code === code && office.office.includes('जिल्हा माहिती')) : undefined;
}

/** Pending and total complaints per district, most pending first. */
export function pendingByDistrict(rows: DistrictGrievances[]) {
  const sums = new Map<string, { district_code: string; pending: number; total: number }>();
  for (const row of rows) {
    const sum = sums.get(row.district_code) ?? { district_code: row.district_code, pending: 0, total: 0 };
    sum.pending += row.pending;
    sum.total += row.total;
    sums.set(row.district_code, sum);
  }
  return [...sums.values()].sort((a, b) => b.pending - a.pending);
}

/** Platform of an official account, for its label. */
export function platformOf(url: string): string {
  const host = new URL(url).hostname.replace(/^www\./, '');
  return { 'x.com': 'X', 'twitter.com': 'X', 'facebook.com': 'Facebook', 'instagram.com': 'Instagram', 'youtube.com': 'YouTube', 't.me': 'Telegram' }[host] ?? host;
}
