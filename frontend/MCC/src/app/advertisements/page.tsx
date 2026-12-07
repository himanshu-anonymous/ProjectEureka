import { Suspense } from 'react';
import { DashboardLayout } from '@/components/layout/DashboardLayout';
import { AdvertisementsScreen } from '@/components/portal/AdvertisementsScreen';
import { PressReleasesSkeleton } from '@/components/skeletons/PressReleasesSkeleton';

export default function AdvertisementsPage() {
  return (
    <DashboardLayout>
      <Suspense fallback={<PressReleasesSkeleton />}>
        <AdvertisementsScreen />
      </Suspense>
    </DashboardLayout>
  );
}
