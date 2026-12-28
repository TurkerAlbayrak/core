import { type Status, STATUS_NAMES } from "./status";

const COLORS: Partial<Record<Status, string>> = {
  running: "text-accent",
  succeeded: "text-success",
  failed: "text-failure",
};

/** Shapes differ as well as colours, so a status never depends on telling red from green. */
function Shape({ status }: { status: Status }) {
  switch (status) {
    case "succeeded":
      return <path d="M4.5 8.5l2.5 2.5 4.5-5.5" />;
    case "failed":
      return <path d="M5.5 5.5l5 5m0-5l-5 5" />;
    case "running":
      return null;
    case "skipped":
      return <path d="M5.5 5.5L8 8l-2.5 2.5M9 5.5L11.5 8 9 10.5" />;
    case "cancelled":
      return <path d="M5 8h6" />;
    default:
      return <path d="M8 5v3.2l2 1.3" />;
  }
}

export function StatusIcon({ status, hidden = false }: { status: Status; hidden?: boolean }) {
  const running = status === "running";
  return (
    <svg
      viewBox="0 0 16 16"
      className={`size-4 shrink-0 ${COLORS[status] ?? "text-muted"} ${running ? "motion-safe:animate-spin" : ""}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...(hidden ? { "aria-hidden": true } : { role: "img", "aria-label": STATUS_NAMES[status] })}
    >
      <circle cx={8} cy={8} r={6.75} strokeDasharray={running ? "28 14.4" : undefined} />
      <Shape status={status} />
    </svg>
  );
}

export function StatusLabel({ status }: { status: Status }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <StatusIcon status={status} hidden />
      {STATUS_NAMES[status]}
    </span>
  );
}
