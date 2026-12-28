const number = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 1 });

export function formatDuration(seconds: number): string {
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 60) return `${number.format(seconds)} sn`;
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)} dk ${whole % 60} sn`;
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("tr-TR", { dateStyle: "medium", timeStyle: "short" });
}

/** Between two timestamps of the API; null until both exist. */
export function secondsBetween(start: string | null, end: string | null): number | null {
  return start && end ? (Date.parse(end) - Date.parse(start)) / 1000 : null;
}
