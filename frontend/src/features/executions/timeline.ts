import { secondsBetween } from "../../lib/format";
import type { NodeRun } from "./queries";

export type Bar = {
  run: NodeRun;
  /** Seconds the node ran; null if it did not run here or has not finished. */
  seconds: number | null;
  /** Position and width as percentages of the whole span; null without a bar. */
  start: number | null;
  width: number;
};

/** Attempts placed on a common time axis. Reused results ran in another execution: no bar. */
export function timeline(runs: NodeRun[], now: number): { bars: Bar[]; slowest: string | null } {
  const ran = runs.filter((run) => !run.reused && run.started_at !== null);
  const starts = ran.map((run) => Date.parse(run.started_at ?? ""));
  const ends = ran.map((run) => (run.finished_at ? Date.parse(run.finished_at) : now));
  const first = Math.min(...starts);
  const span = Math.max(...ends) - first || 1;

  const bars = runs.map((run): Bar => {
    const index = ran.indexOf(run);
    const start = starts[index];
    const end = ends[index];
    if (start === undefined || end === undefined)
      return { run, seconds: null, start: null, width: 0 };
    return {
      run,
      seconds: secondsBetween(run.started_at, run.finished_at),
      start: ((start - first) / span) * 100,
      width: (Math.max(0, end - start) / span) * 100,
    };
  });
  const timed = bars.filter(({ seconds }) => seconds !== null);
  const slowest = timed.reduce<Bar | null>(
    (best, bar) => ((bar.seconds ?? 0) > (best?.seconds ?? 0) ? bar : best),
    null,
  );
  return { bars, slowest: timed.length > 1 ? (slowest?.run.id ?? null) : null };
}
