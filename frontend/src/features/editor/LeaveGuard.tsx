import { useEffect, useRef } from "react";
import { useBlocker } from "react-router";

import { Button } from "../../components/Button";
import { snapshot, useEditorStore } from "./store";

/** Asks before unsaved changes are left behind, inside the app and when the tab closes. */
export function LeaveGuard() {
  const store = useEditorStore();
  const blocker = useBlocker(({ currentLocation, nextLocation }) => {
    // Showing or closing a run changes only the query string and keeps the editor.
    if (currentLocation.pathname === nextLocation.pathname) return false;
    const state = store.getState();
    return snapshot(state) !== state.saved;
  });
  const stay = useRef<HTMLButtonElement>(null);
  const blocked = blocker.state === "blocked";

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      const state = store.getState();
      if (snapshot(state) !== state.saved) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
    };
  }, [store]);

  useEffect(() => {
    if (blocked) stay.current?.focus();
  }, [blocked]);

  if (blocker.state !== "blocked") return null;
  return (
    <div
      role="alertdialog"
      aria-label="Kaydedilmemiş değişiklikler"
      className="flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-3"
    >
      <p className="mr-auto text-sm">Kaydedilmemiş değişiklikler var. Çıkarsanız kaybolur.</p>
      <Button variant="quiet" onClick={blocker.proceed}>
        Kaydetmeden çık
      </Button>
      <button
        ref={stay}
        type="button"
        className="h-10 rounded-md bg-accent px-4 text-sm font-medium text-on-accent"
        onClick={blocker.reset}
      >
        Düzenlemeye dön
      </button>
    </div>
  );
}
