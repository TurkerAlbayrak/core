import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Route, Routes } from "react-router";

import { ApiError } from "./api/errors";
import { Notice } from "./components/Notice";
import { ApprovalsPage } from "./features/approvals/ApprovalsPage";
import { RequireSignedOut, RequireSignIn, SessionGate } from "./features/auth/guards";
import { LoginPage } from "./features/auth/LoginPage";
import { RegisterPage } from "./features/auth/RegisterPage";
import { useSession } from "./features/auth/useSession";
import { DashboardPage } from "./features/dashboard/DashboardPage";
import { EditWorkflowPage, NewWorkflowPage } from "./features/editor/EditorPage";
import { ComparePage } from "./features/executions/ComparePage";
import { ExecutionPage } from "./features/executions/ExecutionPage";
import { ExecutionsPage } from "./features/executions/ExecutionsPage";
import { CompareVersionsPage } from "./features/versions/CompareVersionsPage";
import { VersionsPage } from "./features/versions/VersionsPage";
import { WorkflowsPage } from "./features/workflows/WorkflowsPage";
import { HomeRedirect } from "./features/workspaces/HomeRedirect";
import { MeGate } from "./features/workspaces/MeGate";
import { NewWorkspacePage } from "./features/workspaces/NewWorkspacePage";
import { WorkspaceLayout } from "./features/workspaces/WorkspaceLayout";

function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        // A 4xx answer will not change by asking again.
        retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status < 500),
      },
    },
  });
}

function Pages() {
  const [client] = useState(createQueryClient);
  return (
    <QueryClientProvider client={client}>
      <Routes>
        <Route element={<SessionGate />}>
          <Route element={<RequireSignedOut />}>
            <Route path="login" element={<LoginPage />} />
            <Route path="register" element={<RegisterPage />} />
          </Route>
          <Route element={<RequireSignIn />}>
            <Route element={<MeGate />}>
              <Route index element={<HomeRedirect />} />
              <Route path="workspaces/new" element={<NewWorkspacePage />} />
              <Route path="w/:slug" element={<WorkspaceLayout />}>
                <Route index element={<DashboardPage />} />
                <Route path="workflows" element={<WorkflowsPage />} />
                <Route path="workflows/new" element={<NewWorkflowPage />} />
                <Route path="workflows/:workflowId" element={<EditWorkflowPage />} />
                <Route path="workflows/:workflowId/versions" element={<VersionsPage />} />
                <Route
                  path="workflows/:workflowId/versions/:versionId/compare/:otherId"
                  element={<CompareVersionsPage />}
                />
                <Route path="approvals" element={<ApprovalsPage />} />
                <Route path="executions" element={<ExecutionsPage />} />
                <Route path="executions/:executionId" element={<ExecutionPage />} />
                <Route path="executions/:executionId/compare/:otherId" element={<ComparePage />} />
              </Route>
            </Route>
          </Route>
        </Route>
        <Route
          path="*"
          element={
            <Notice title="Sayfa bulunamadı">
              <Link to="/" className="text-accent underline">
                Ana sayfaya dön
              </Link>
            </Notice>
          }
        />
      </Routes>
    </QueryClientProvider>
  );
}

export function App() {
  const session = useSession();
  // Another user means a new tree and a new cache: nothing of the previous one stays visible.
  return <Pages key={session.status === "signed-in" ? session.userId : "nobody"} />;
}
