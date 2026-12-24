import type { ReactNode } from "react";

/** A small workflow: one trigger, two parallel steps, one join. */
function WorkflowDrawing() {
  return (
    <svg viewBox="0 0 320 180" aria-hidden="true" className="w-full max-w-md">
      <g fill="none" stroke="currentColor" strokeWidth="2" opacity="0.6">
        <path d="M80 90C120 90 100 40 140 40M80 90c40 0 20 50 60 50" />
        <path d="M200 40c40 0 20 50 60 50M200 140c40 0 20-50 60-50" />
      </g>
      <g fill="currentColor">
        <circle cx="60" cy="90" r="20" />
        <rect x="140" y="22" width="60" height="36" rx="8" />
        <rect x="140" y="122" width="60" height="36" rx="8" />
        <rect x="260" y="70" width="40" height="40" rx="8" />
      </g>
    </svg>
  );
}

export function AuthLayout({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid min-h-dvh md:grid-cols-2">
      <div className="hidden flex-col justify-between bg-[#0b4f4a] p-10 text-white md:flex">
        <p className="text-lg font-semibold">FlowCore</p>
        <WorkflowDrawing />
        <p className="max-w-sm">İş akışlarını tasarlayın, çalıştırın ve izleyin.</p>
      </div>
      <main className="grid content-center p-6">
        <div className="mx-auto grid w-full max-w-sm gap-6">
          <h1 className="text-2xl font-semibold">{title}</h1>
          {children}
        </div>
      </main>
    </div>
  );
}
