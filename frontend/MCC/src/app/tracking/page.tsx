import { DashboardLayout } from '@/components/layout/DashboardLayout';
import { TrackingScreen } from '@/components/portal/TrackingScreen';

export default function Page() {
  return (
    <DashboardLayout>
      <TrackingScreen />
    </DashboardLayout>
  );
}
