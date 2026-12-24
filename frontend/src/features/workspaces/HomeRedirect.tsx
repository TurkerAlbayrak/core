import { Navigate } from "react-router";

import { lastWorkspace } from "./lastWorkspace";
import { useLoadedMe } from "./MeGate";

/** Open the workspace used last, or the first one, or the form to create one. */
export function HomeRedirect() {
  const slugs = useLoadedMe().memberships.map(({ workspace }) => workspace.slug);
  const slug = slugs.find((candidate) => candidate === lastWorkspace()) ?? slugs[0];
  return <Navigate to={slug ? `/w/${slug}` : "/workspaces/new"} replace />;
}
