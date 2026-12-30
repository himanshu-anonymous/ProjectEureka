import { DashboardLayout } from '@/components/layout/DashboardLayout';
import { DepartmentsScreen } from '@/components/portal/DepartmentsScreen';

export default function Page() {
  return (
    <DashboardLayout>
      <DepartmentsScreen />
    </DashboardLayout>
  );
}
