import { type ReactNode, useId, useState } from "react";

import { Button } from "../../components/Button";
import { FormError } from "../../components/FormError";
import { formatDateTime } from "../../lib/format";
import { canDecideApprovals } from "../workspaces/roles";
import { useWorkspace } from "../workspaces/WorkspaceLayout";
import { type Approval, useDecide } from "./queries";

const ON_TIMEOUT: Record<Approval["on_timeout"], string> = {
  fail: "çalıştırma başarısız olur",
  reject: "reddedilmiş sayılır",
  approve: "onaylanmış sayılır",
};

/** A question waiting for an answer. `children` says where it comes from. */
export function ApprovalCard({ approval, children }: { approval: Approval; children?: ReactNode }) {
  const { workspace, role } = useWorkspace();
  const decide = useDecide(workspace.id, approval.id);
  const [comment, setComment] = useState("");
  const id = useId();
  const answer = (approve: boolean) => {
    decide.mutate({ approve, comment });
  };
  return (
    <article
      aria-labelledby={`${id}-title`}
      className="grid gap-4 rounded-md border border-line bg-surface p-4"
    >
      <div className="grid gap-1">
        <h3 id={`${id}-title`} className="font-semibold break-words">
          {approval.title}
        </h3>
        {children}
        {approval.expires_at && (
          <p className="text-sm text-muted">
            Son karar zamanı {formatDateTime(approval.expires_at)}. Karar verilmezse{" "}
            {ON_TIMEOUT[approval.on_timeout]}.
          </p>
        )}
      </div>
      {approval.message && (
        <p className="max-w-prose break-words whitespace-pre-wrap">{approval.message}</p>
      )}
      {canDecideApprovals(role) ? (
        <div className="grid gap-3">
          <label htmlFor={`${id}-comment`} className="text-sm font-medium">
            Yorum (isteğe bağlı)
          </label>
          <textarea
            id={`${id}-comment`}
            rows={2}
            maxLength={2000}
            value={comment}
            onChange={(event) => {
              setComment(event.target.value);
            }}
            className="max-w-prose rounded-md border border-line bg-surface px-3 py-2"
          />
          <FormError error={decide.error} />
          <div className="flex flex-wrap gap-2">
            <Button
              disabled={decide.isPending}
              onClick={() => {
                answer(true);
              }}
            >
              Onayla
            </Button>
            <Button
              variant="quiet"
              disabled={decide.isPending}
              onClick={() => {
                answer(false);
              }}
            >
              Reddet
            </Button>
          </div>
        </div>
      ) : (
        <p className="text-sm text-muted">Karar vermek için onaylayan yetkisi gerekir.</p>
      )}
    </article>
  );
}
