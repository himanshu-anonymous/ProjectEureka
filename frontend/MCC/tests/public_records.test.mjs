import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { codeOfDistrict, districtOffice, pendingByDistrict, platformOf } from '../src/lib/publicRecords.ts';

const SRC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'src');
const read = (file) => fs.readFileSync(path.join(SRC, file), 'utf8');

describe('published records', () => {
  it('finds the district office, not a divisional or sub-office', () => {
    const offices = [
      { district_code: 'MH-07', office: 'पुणे विभाग माहिती कार्यालय', phone: '1', email: null },
      { district_code: 'MH-07', office: 'पुणे जिल्हा माहिती कार्यालय', phone: '2', email: null },
    ];
    assert.equal(districtOffice(offices, 'Pune').phone, '2');
    assert.equal(districtOffice(offices, 'mumbai-city'), undefined);
    assert.equal(codeOfDistrict('all'), undefined);
  });

  it('adds up each district and puts the most pending first', () => {
    const row = (district_code, pending, total) => ({ district_code, office: 'police', pending, total });
    assert.deepEqual(pendingByDistrict([row('MH-01', 1, 5), row('MH-07', 4, 9), row('MH-01', 2, 5)]), [
      { district_code: 'MH-07', pending: 4, total: 9 },
      { district_code: 'MH-01', pending: 3, total: 10 },
    ]);
    assert.equal(platformOf('https://www.facebook.com/x'), 'Facebook');
  });

  it('shows a source on every published panel and no invented figures', () => {
    for (const file of ['dashboard/DepartmentResolutionChart', 'dashboard/CitizenGrievanceVelocityChart', 'dashboard/OfficialHoardings', 'shared/OfficeContact']) {
      assert.ok(read(`components/${file}.tsx`).includes('<SourceNote'), file);
    }
    assert.ok(!read('components/portal/AdvertisementsScreen.tsx').includes('Verified Outdoor'));
    assert.ok(!read('components/leadership/SocialMediaAnalysis/SocialMediaAnalysis.tsx').includes('3.3M'));
  });

  it('never sends the program’s own tags to the page that checks them', () => {
    assert.ok(!/program_(tone|district)/.test(read('api/endpoints.ts') + read('components/portal/HeadlineCheck.tsx')));
  });
});
