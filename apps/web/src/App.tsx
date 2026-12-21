import { Route, Routes } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { WorkbenchPage } from "./pages/Workbench";
import { ProjectsPage } from "./pages/Projects";
import { ProjectDetailPage } from "./pages/ProjectDetail";
import { ProvidersPage } from "./pages/Providers";
import { ReviewPage } from "./pages/Review";
import { ProjectTasksPage } from "./pages/ProjectTasks";
import { ReviewTasksPage } from "./pages/ReviewTasks";
import { RunProgressPage } from "./pages/RunProgress";
import { AiMonitorPage } from "./pages/AiMonitor";
import { ResultsPage } from "./pages/Results";
import { ReportsPage } from "./pages/Reports";
import { SettingsPage } from "./pages/Settings";
import { OnboardingPage } from "./pages/Onboarding";
import { AlignmentEditorPage } from "./pages/AlignmentEditor";
import { AlignmentMonitorPage } from "./pages/AlignmentMonitor";
import { RecoveryReviewPage } from "./pages/RecoveryReview";
import { BatchProgressPage } from "./pages/BatchProgress";
import { LogsPage } from "./pages/Logs";

export function App() {
  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<WorkbenchPage />} />
        <Route path="/projects" element={<ProjectsPage />} />
        <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
        <Route path="/projects/:projectId/alignment" element={<AlignmentEditorPage />} />
        <Route path="/projects/:projectId/alignment-monitor" element={<AlignmentMonitorPage />} />
        <Route path="/projects/:projectId/alignment-monitor/:taskId" element={<AlignmentMonitorPage />} />
        <Route path="/projects/:projectId/recovery" element={<RecoveryReviewPage />} />
        <Route path="/projects/:projectId/tasks" element={<ProjectTasksPage />} />
        <Route path="/projects/:projectId/reports" element={<ReportsPage />} />
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/tasks" element={<ReviewTasksPage />} />
        <Route path="/batches" element={<ReviewTasksPage />} />
        <Route path="/batches/:projectId/:batchId" element={<BatchProgressPage />} />
        <Route path="/runs/:projectId/:runId" element={<RunProgressPage />} />
        <Route path="/projects/:projectId/ai-monitor" element={<AiMonitorPage />} />
        <Route path="/projects/:projectId/ai-monitor/:runId" element={<AiMonitorPage />} />
        <Route path="/projects/:projectId/results" element={<ResultsPage />} />
        <Route path="/projects/:projectId/results/:runId" element={<ResultsPage />} />
        <Route path="/results/:projectId/:runId" element={<ResultsPage />} />
        <Route path="/reports" element={<ReportsPage />} />
        <Route path="/logs" element={<LogsPage />} />
        <Route path="/providers" element={<ProvidersPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="/onboarding" element={<OnboardingPage />} />
        <Route path="*" element={<WorkbenchPage />} />
      </Routes>
    </AppShell>
  );
}
