import type { ReactNode } from "react";

/** A whole-page message: loading, not found, server unreachable. */
export function Notice({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <main className="grid min-h-dvh place-content-center justify-items-center gap-4 p-6 text-center">
      <h1 className="text-xl font-semibold">{title}</h1>
      {children}
    </main>
  );
}
