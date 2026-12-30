import { useEffect } from "react";
import { Link, NavLink, Outlet, useOutletContext, useParams } from "react-router";

import { Notice } from "../../components/Notice";
import { ThemeToggle } from "../../components/ThemeToggle";
import { ApprovalsLink } from "../approvals/ApprovalsLink";
import { SignOutButton } from "../auth/SignOutButton";
import { useLiveUpdates } from "../executions/useLiveUpdates";
import { rememberWorkspace } from "./lastWorkspace";
import { useLoadedMe } from "./MeGate";
import type { Membership } from "./queries";
import { WorkspaceSwitcher } from "./WorkspaceSwitcher";

const NAV_LINK =
  "rounded-md px-3 py-2 text-sm font-medium aria-[current=page]:bg-canvas aria-[current=page]:text-accent";

/** Frame of every page inside a workspace. The workspace comes from the URL. */
export function WorkspaceLayout() {
  const { slug } = useParams();
  const me = useLoadedMe();
  const membership = me.memberships.find(({ workspace }) => workspace.slug === slug);
  const found = membership?.workspace.slug;

  useLiveUpdates(membership?.workspace.id);

  useEffect(() => {
    if (found) rememberWorkspace(found);
  }, [found]);

  if (!membership) {
    return (
      <Notice title="Workspace bulunamadı">
        <p className="text-muted">Silinmiş olabilir ya da üyesi değilsiniz.</p>
        <Link to="/" className="text-accent underline">
          Workspace'lerime dön
        </Link>
      </Notice>
    );
  }

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[16rem_1fr]">
      <aside className="flex flex-col gap-4 border-b border-line bg-surface p-4 md:border-r md:border-b-0">
        <p className="px-1 text-lg font-semibold text-accent">FlowCore</p>
        <WorkspaceSwitcher memberships={me.memberships} current={membership.workspace.slug} />
        <nav aria-label="Ana menü" className="grid gap-1">
          <NavLink to={`/w/${membership.workspace.slug}`} end className={NAV_LINK}>
            Genel bakış
          </NavLink>
          <NavLink to={`/w/${membership.workspace.slug}/workflows`} className={NAV_LINK}>
            İş akışları
          </NavLink>
          <NavLink to={`/w/${membership.workspace.slug}/executions`} className={NAV_LINK}>
            Çalıştırmalar
          </NavLink>
          <ApprovalsLink workspace={membership.workspace} className={NAV_LINK} />
        </nav>
        <div className="grid gap-2 md:mt-auto">
          <div className="px-1 text-sm">
            <p className="truncate font-medium">{me.display_name}</p>
            <p className="truncate text-muted">{me.email}</p>
          </div>
          <ThemeToggle />
          <SignOutButton />
        </div>
      </aside>
      <main className="min-w-0">
        <Outlet context={membership} />
      </main>
    </div>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useWorkspace(): Membership {
  return useOutletContext<Membership>();
}
