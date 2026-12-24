import { useSyncExternalStore } from "react";

import { getSession, type Session, subscribe } from "../../api/session";

export function useSession(): Session {
  return useSyncExternalStore(subscribe, getSession);
}
