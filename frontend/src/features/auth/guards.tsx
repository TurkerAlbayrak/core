import { Navigate, Outlet, useLocation } from "react-router";

import { restoreSession } from "../../api/session";
import { Button } from "../../components/Button";
import { Notice } from "../../components/Notice";
import { useSession } from "./useSession";

/** Wait until it is known whether the visitor is signed in. */
export function SessionGate() {
  const { status } = useSession();
  if (status === "loading") return <Notice title="Yükleniyor…" />;
  if (status === "unreachable") {
    return (
      <Notice title="Sunucuya ulaşılamadı">
        <Button onClick={() => void restoreSession()}>Tekrar dene</Button>
      </Notice>
    );
  }
  return <Outlet />;
}

export function RequireSignIn() {
  const { status } = useSession();
  const { pathname } = useLocation();
  if (status !== "signed-in") return <Navigate to="/login" replace state={{ from: pathname }} />;
  return <Outlet />;
}

/** Sign-in pages. Signing in leads back to the page that asked for it. */
export function RequireSignedOut() {
  const { status } = useSession();
  const state = useLocation().state as { from?: string } | null;
  if (status === "signed-in") return <Navigate to={state?.from ?? "/"} replace />;
  return <Outlet />;
}
