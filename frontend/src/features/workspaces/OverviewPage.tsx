import { ROLE_NAMES } from "./roles";
import { useWorkspace } from "./WorkspaceLayout";

export function OverviewPage() {
  const { workspace, role } = useWorkspace();
  const facts = [
    ["Rolünüz", ROLE_NAMES[role]],
    ["Kısa ad", workspace.slug],
    ["Eşzamanlı çalıştırma sınırı", workspace.concurrency_limit],
    ["Oluşturulma", new Date(workspace.created_at).toLocaleDateString("tr-TR")],
  ] as const;

  return (
    <div className="grid max-w-2xl gap-6 p-6 md:p-10">
      <h1 className="text-2xl font-semibold break-words">{workspace.name}</h1>
      <dl className="divide-y divide-line rounded-md border border-line bg-surface">
        {facts.map(([name, value]) => (
          <div key={name} className="flex justify-between gap-6 px-4 py-3">
            <dt className="text-muted">{name}</dt>
            <dd className="min-w-0 text-right font-medium break-words">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
