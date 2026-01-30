"use client";

import { useParams, useSearchParams, useRouter } from "next/navigation";
import { DashboardEditorView } from "@/components/bi/editor";

export default function InsightsDashboardPage() {
  const params = useParams();
  const searchParams = useSearchParams();
  const router = useRouter();
  const dashboardId = params.id as string;

  // Extract drill parameters from URL for display
  const drillFrom = searchParams.get("drill_from");

  const handleBack = () => {
    if (drillFrom) {
      // Go back to the source dashboard
      router.push(`/insights/${drillFrom}`);
    } else {
      // Go back to home/insights tab
      router.push("/");
    }
  };

  return (
    <div className="h-screen">
      <DashboardEditorView
        dashboardId={dashboardId}
        onBack={handleBack}
      />
    </div>
  );
}
