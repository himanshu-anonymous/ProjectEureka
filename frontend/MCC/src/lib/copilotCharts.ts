export interface MapPlace {
  district_code: string;
  name: string;
  value: number;
}

type Row = Record<string, any>;

const LABELS = {
  en: { chart: 'View chart', table: 'View as table', bar: 'Bar', line: 'Line', pie: 'Pie', download: 'Download', choose: 'Choose a district' },
  mr: { chart: 'आलेख पाहा', table: 'तक्ता पाहा', bar: 'स्तंभ', line: 'रेषा', pie: 'वर्तुळ', download: 'डाउनलोड', choose: 'जिल्हा निवडा' },
  hi: { chart: 'चार्ट देखें', table: 'तालिका देखें', bar: 'स्तंभ', line: 'रेखा', pie: 'वृत्त', download: 'डाउनलोड', choose: 'ज़िला चुनें' },
};

export function labelsFor(language: string) {
  return LABELS[language as keyof typeof LABELS] ?? LABELS.en;
}

// MH-01 to MH-36 in order, as shape ids of the map.
const SHAPE_IDS = [
  'mumbai-city', 'mumbai-suburban', 'palghar', 'thane', 'raigad', 'ratnagiri', 'pune', 'satara', 'solapur',
  'kolhapur', 'sangli', 'sindhudurg', 'latur', 'dharashiv', 'nanded', 'hingoli', 'chhatrapati-sambhajinagar', 'jalna',
  'parbhani', 'beed', 'nashik', 'jalgaon', 'dhule', 'nandurbar', 'ahilyanagar', 'amravati', 'buldhana', 'washim',
  'yavatmal', 'akola', 'nagpur', 'wardha', 'bhandara', 'gondia', 'gadchiroli', 'chandrapur',
];

export function shapeId(districtCode: string): string | undefined {
  return SHAPE_IDS[Number(districtCode.slice(3)) - 1];
}

export function mapEntries(data: MapPlace[]): Map<string, MapPlace> {
  return new Map(data.map((place) => [shapeId(place.district_code) ?? place.district_code, place]));
}

/** Shade from 0 (none) to `levels`. The square root keeps small counts visible beside a very large one. */
export function heatLevel(value: number, max: number, levels: number): number {
  return value > 0 ? Math.max(1, Math.ceil(Math.sqrt(value / max) * levels)) : 0;
}

export function chartRows(spec: Row): { rows: Row[]; xKey: string; yKey: string } {
  const xKey = spec.x_key || spec.xKey || 'name';
  const yKey = spec.y_key || spec.yKey || 'value';
  if (Array.isArray(spec.data) && spec.data.length) return { rows: spec.data, xKey, yKey };
  const values = spec.values ?? spec.series?.[0]?.data ?? [];
  return { rows: (spec.categories ?? []).map((name: string, index: number) => ({ [xKey]: name, [yKey]: values[index] ?? 0 })), xKey, yKey };
}

/** Axis top: scores keep their fixed scale, counts end just above the largest value. */
export function axisMax(values: number[], column: string): number | undefined {
  if (!/score|index|pillar|sentiment/i.test(column)) return undefined;
  const top = Math.max(0, ...values);
  if (top <= 0) return 100;
  if (top <= 10) return Math.ceil(top * 1.15);
  return top <= 35 ? 35 : Math.max(100, Math.ceil(top));
}

export function toCsv(columns: string[], rows: Row[]): string {
  const cell = (value: unknown) => {
    const text = String(value ?? '');
    // A leading = + - or @ would run as a formula in a spreadsheet; plain numbers are safe.
    const safe = /^[=+\-@\t\r]/.test(text) && !Number.isFinite(Number(text)) ? `'${text}` : text;
    return /[",\n\r]/.test(safe) ? `"${safe.replaceAll('"', '""')}"` : safe;
  };
  return `\uFEFF${[columns, ...rows.map((row) => columns.map((column) => row[column]))].map((line) => line.map(cell).join(',')).join('\r\n')}`;
}
