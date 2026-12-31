import type { Change } from "./changes";

const MAX_VALUE = 300;

type Props = {
  label: string;
  changes: Change[];
  /** How many changes were looked for at most. */
  limit: number;
};

/** Two JSON values side by side, only where they differ. */
export function ChangesTable({ label, changes, limit }: Props) {
  return (
    <div className="grid gap-2">
      <table aria-label={label} className="w-full table-fixed text-left text-xs">
        <thead className="text-muted">
          <tr>
            <th scope="col" className="py-1 pr-4 font-medium">
              Alan
            </th>
            <th scope="col" className="py-1 pr-4 font-medium">
              A
            </th>
            <th scope="col" className="py-1 font-medium">
              B
            </th>
          </tr>
        </thead>
        <tbody className="align-top font-mono">
          {changes.map(({ path, before, after }) => (
            <tr key={path} className="border-t border-line">
              <th scope="row" className="py-1 pr-4 font-normal break-words">
                {path}
              </th>
              <td className="py-1 pr-4 break-words">{show(before)}</td>
              <td className="py-1 break-words">{show(after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {changes.length === limit && (
        <p className="text-muted">Yalnızca ilk {limit} fark gösteriliyor.</p>
      )}
    </div>
  );
}

function show(value: unknown): string {
  if (value === undefined) return "—";
  const text = JSON.stringify(value);
  return text.length > MAX_VALUE ? `${text.slice(0, MAX_VALUE)}…` : text;
}
