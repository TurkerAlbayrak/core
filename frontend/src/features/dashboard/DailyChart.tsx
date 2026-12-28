import { useState } from "react";

import type { Overview } from "./queries";

type Day = Overview["daily"][number];

const PLOT_HEIGHT = 160;
const SERIES = [
  ["succeeded", "Başarılı", "bg-success"],
  ["failed", "Başarısız", "bg-failure"],
] as const;

/** The next 1, 2 or 5 times a power of ten, so the axis ends on a round number. */
function axisEnd(highest: number): number {
  const power = 10 ** Math.floor(Math.log10(Math.max(highest, 1)));
  return ([1, 2, 5, 10].find((step) => step * power >= highest) ?? 10) * power;
}

function dayName(date: string): string {
  // Without a time the date would be read as UTC, which may be another day here.
  return new Date(`${date}T00:00`).toLocaleDateString("tr-TR", { day: "numeric", month: "short" });
}

/** Finished executions per day, stacked by outcome. */
export function DailyChart({ days }: { days: Day[] }) {
  const [hovered, setHovered] = useState<number | null>(null);
  const end = axisEnd(Math.max(...days.map((day) => day.succeeded + day.failed)));
  const ticks = end % 2 === 0 ? [end, end / 2, 0] : [end, 0];
  const labelEvery = Math.ceil(days.length / 7);
  const shown = hovered === null ? undefined : days[hovered];

  return (
    <figure className="grid gap-3">
      <figcaption className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <span className="font-medium">Günlük sonuçlar</span>
        <span className="flex gap-4 text-sm text-muted">
          {SERIES.map(([key, name, color]) => (
            <span key={key} className="flex items-center gap-1.5">
              <span aria-hidden className={`size-2.5 rounded-xs ${color}`} />
              {name}
            </span>
          ))}
        </span>
      </figcaption>

      <div aria-hidden className="grid grid-cols-[auto_1fr] gap-x-2 text-xs text-muted">
        <div className="relative w-8 tabular-nums" style={{ height: PLOT_HEIGHT }}>
          {ticks.map((tick) => (
            <span
              key={tick}
              className="absolute right-0 translate-y-1/2"
              style={{ bottom: (tick / end) * PLOT_HEIGHT }}
            >
              {tick.toLocaleString("tr-TR")}
            </span>
          ))}
        </div>
        <div
          className="relative"
          onPointerLeave={() => {
            setHovered(null);
          }}
        >
          {ticks.map((tick) => (
            <div
              key={tick}
              className="absolute inset-x-0 border-t border-line"
              style={{ bottom: (tick / end) * PLOT_HEIGHT }}
            />
          ))}
          <div className="relative flex" style={{ height: PLOT_HEIGHT }}>
            {days.map((day, index) => (
              <div
                key={day.date}
                className={`flex flex-1 flex-col items-center justify-end gap-0.5 ${index === hovered ? "bg-line/40" : ""}`}
                onPointerEnter={() => {
                  setHovered(index);
                }}
              >
                {[...SERIES]
                  .reverse()
                  .filter(([key]) => day[key] > 0)
                  .map(([key, , color], position) => (
                    <div
                      key={key}
                      className={`w-3/5 max-w-6 ${color} ${position === 0 ? "rounded-t-sm" : ""}`}
                      // A single failure must stay visible next to thousands of successes.
                      style={{ height: Math.max(2, (day[key] / end) * (PLOT_HEIGHT - 2)) }}
                    />
                  ))}
              </div>
            ))}
          </div>
          {shown && hovered !== null && (
            <div
              className="pointer-events-none absolute bottom-full mb-1 rounded-md border border-line bg-surface px-3 py-2 whitespace-nowrap text-ink"
              // Moves from left- to right-aligned across the chart, so it never sticks out.
              style={{
                left: `${((hovered + 0.5) / days.length) * 100}%`,
                transform: `translateX(-${((hovered + 0.5) / days.length) * 100}%)`,
              }}
            >
              <p className="font-medium">{dayName(shown.date)}</p>
              {SERIES.map(([key, name, color]) => (
                <p key={key} className="flex items-center gap-1.5">
                  <span className={`size-2 rounded-xs ${color}`} />
                  {name}: {shown[key].toLocaleString("tr-TR")}
                </p>
              ))}
            </div>
          )}
        </div>
        <div />
        <div className="flex pt-1.5">
          {days.map((day, index) => (
            <span key={day.date} className="flex w-0 flex-1 justify-center whitespace-nowrap">
              {(days.length - 1 - index) % labelEvery === 0 && dayName(day.date)}
            </span>
          ))}
        </div>
      </div>

      <details className="text-sm">
        <summary className="cursor-pointer text-muted">Tablo olarak göster</summary>
        <table className="mt-2 w-full max-w-md tabular-nums">
          <thead className="text-left text-muted">
            <tr>
              <th className="py-1 font-normal">Gün</th>
              {SERIES.map(([key, name]) => (
                <th key={key} className="py-1 text-right font-normal">
                  {name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {days.map((day) => (
              <tr key={day.date} className="border-t border-line">
                <th className="py-1 text-left font-normal">{dayName(day.date)}</th>
                {SERIES.map(([key]) => (
                  <td key={key} className="py-1 text-right">
                    {day[key].toLocaleString("tr-TR")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
