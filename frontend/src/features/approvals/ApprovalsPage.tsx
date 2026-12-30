import { Link, useSearchParams } from "react-router";

import { errorMessage } from "../../api/errors";
import { Button } from "../../components/Button";
import { formatDateTime } from "../../lib/format";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { ApprovalCard } from "./ApprovalCard";
import { type Approval, DECIDED, PENDING, useApprovals } from "./queries";

const STATUS_NAMES: Record<Approval["status"], string> = {
  pending: "Karar bekliyor",
  approved: "Onaylandı",
  rejected: "Reddedildi",
  expired: "Süresi doldu",
  cancelled: "Geri çekildi",
};

const TAB =
  "rounded-md px-3 py-2 text-sm font-medium aria-[current=page]:bg-surface aria-[current=page]:text-accent";

export function ApprovalsPage() {
  const { workspace } = useWorkspace();
  const [params] = useSearchParams();
  const history = params.get("view") === "history";
  const approvals = useApprovals(workspace.id, { statuses: history ? DECIDED : PENDING });
  const items = approvals.data?.pages.flatMap((page) => page.data) ?? [];

  return (
    <div className="grid max-w-4xl gap-6 p-6 md:p-10">
      <h1 className="text-2xl font-semibold">Onaylar</h1>
      <nav aria-label="Onay görünümü" className="flex gap-1">
        <Link to="?" aria-current={history ? undefined : "page"} className={TAB}>
          Bekleyenler
        </Link>
        <Link to="?view=history" aria-current={history ? "page" : undefined} className={TAB}>
          Geçmiş
        </Link>
      </nav>
      {approvals.isPending && <p className="text-muted">Yükleniyor…</p>}
      {approvals.isError && (
        <div className="grid justify-items-start gap-3">
          <p role="alert" className="text-danger">
            {errorMessage(approvals.error)}
          </p>
          <Button variant="quiet" onClick={() => void approvals.refetch()}>
            Tekrar dene
          </Button>
        </div>
      )}
      {approvals.isSuccess && items.length === 0 && (
        <p className="text-muted">
          {history ? "Henüz verilmiş bir karar yok." : "Karar bekleyen bir onay yok."}
        </p>
      )}
      {items.length > 0 && (
        <ul
          aria-label={history ? "Geçmiş onaylar" : "Bekleyen onaylar"}
          className={
            history ? "divide-y divide-line rounded-md border border-line bg-surface" : "grid gap-4"
          }
        >
          {items.map((approval) => (
            <li key={approval.id}>
              {history ? (
                <Decided approval={approval} />
              ) : (
                <ApprovalCard approval={approval}>
                  <Origin approval={approval} />
                </ApprovalCard>
              )}
            </li>
          ))}
        </ul>
      )}
      {approvals.hasNextPage && (
        <Button
          variant="quiet"
          className="justify-self-start"
          disabled={approvals.isFetchingNextPage}
          onClick={() => void approvals.fetchNextPage()}
        >
          Daha fazla göster
        </Button>
      )}
    </div>
  );
}

function Origin({ approval }: { approval: Approval }) {
  const { workspace } = useWorkspace();
  return (
    <p className="text-sm text-muted">
      <Link
        to={`/w/${workspace.slug}/executions/${approval.execution_id}`}
        className="text-accent underline"
      >
        {approval.workflow_name}
      </Link>
      , <time dateTime={approval.created_at}>{formatDateTime(approval.created_at)}</time>
    </p>
  );
}

function Decided({ approval }: { approval: Approval }) {
  return (
    <div className="grid gap-1 px-4 py-3">
      <p className="flex flex-wrap justify-between gap-x-6">
        <span className="min-w-0 font-medium break-words">{approval.title}</span>
        <span className="text-sm">{STATUS_NAMES[approval.status]}</span>
      </p>
      <Origin approval={approval} />
      {approval.decided_at && (
        <p className="text-sm text-muted">
          {approval.decided_by_name && `${approval.decided_by_name}, `}
          <time dateTime={approval.decided_at}>{formatDateTime(approval.decided_at)}</time>
        </p>
      )}
      {approval.comment && (
        <p className="max-w-prose text-sm break-words whitespace-pre-wrap">{approval.comment}</p>
      )}
    </div>
  );
}
