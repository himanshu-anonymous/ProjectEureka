import { DashboardLayout } from '@/components/layout/DashboardLayout';
import { BriefsScreen } from '@/components/portal/BriefsScreen';

export default function Page() {
  return (
    <DashboardLayout>
      <BriefsScreen />
    </DashboardLayout>
  );
}
