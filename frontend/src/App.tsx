import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Route, Routes } from "react-router";

import { ApiError } from "./api/errors";
import { Notice } from "./components/Notice";
import { RequireSignedOut, RequireSignIn, SessionGate } from "./features/auth/guards";
import { LoginPage } from "./features/auth/LoginPage";
import { RegisterPage } from "./features/auth/RegisterPage";
import { SignOutButton } from "./features/auth/SignOutButton";
import { useSession } from "./features/auth/useSession";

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
            <Route index element={<SignOutButton />} />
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
