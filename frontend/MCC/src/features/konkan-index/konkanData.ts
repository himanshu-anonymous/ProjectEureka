export interface KonkanPilotDistrict {
  rank: number;
  id: string;
  name: string;
  nameMr: string;
  releases: number;
  tat: number;
  sentiment: number;
  crisisSLA: number;
  scores: {
    volume: number;
    speed: number;
    sentiment: number;
    crisis: number;
  };
  cpi: number;
  highlight?: string;
}

export const KONKAN_PILOT_DISTRICTS: KonkanPilotDistrict[] = [
  {
    rank: 1,
    id: 'thane',
    name: 'Thane',
    nameMr: 'ठाणे',
    releases: 462,
    tat: 38,
    sentiment: 87,
    crisisSLA: 100,
    scores: { volume: 25.0, speed: 25.0, sentiment: 21.75, crisis: 25.0 },
    cpi: 96.75,
  },
  {
    rank: 2,
    id: 'raigad',
    name: 'Raigad',
    nameMr: 'रायगड',
    releases: 295,
    tat: 44,
    sentiment: 81,
    crisisSLA: 98,
    scores: { volume: 24.2, speed: 23.5, sentiment: 20.2, crisis: 24.5 },
    cpi: 92.4,
  },
  {
    rank: 3,
    id: 'palghar',
    name: 'Palghar',
    nameMr: 'पालघर',
    releases: 310,
    tat: 41,
    sentiment: 76,
    crisisSLA: 89,
    scores: { volume: 23.8, speed: 24.1, sentiment: 19.0, crisis: 22.25 },
    cpi: 89.15,
  },
  {
    rank: 4,
    id: 'ratnagiri',
    name: 'Ratnagiri',
    nameMr: 'रत्नागिरी',
    releases: 224,
    tat: 52,
    sentiment: 83,
    crisisSLA: 86,
    scores: { volume: 22.5, speed: 22.0, sentiment: 20.8, crisis: 21.5 },
    cpi: 86.8,
  },
  {
    rank: 5,
    id: 'sindhudurg',
    name: 'Sindhudurg',
    nameMr: 'सिंधुदुर्ग',
    releases: 191,
    tat: 43,
    sentiment: 80,
    crisisSLA: 100,
    scores: { volume: 15.92, speed: 24.0, sentiment: 20.0, crisis: 25.0 },
    cpi: 84.92,
    highlight: '-9.08 Volume Gap',
  },
];
