import type { SubmitEvent } from "react";
import { Link, useNavigate } from "react-router";

import { fieldErrors } from "../../api/errors";
import { Button } from "../../components/Button";
import { Field } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { formText } from "../../lib/form";
import { SignOutButton } from "../auth/SignOutButton";
import { useLoadedMe } from "./MeGate";
import { useCreateWorkspace } from "./queries";

export function NewWorkspacePage() {
  const { memberships } = useLoadedMe();
  const navigate = useNavigate();
  const create = useCreateWorkspace();

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    create.mutate(formText(new FormData(event.currentTarget), "name"), {
      onSuccess: ({ workspace }) => void navigate(`/w/${workspace.slug}`),
    });
  }

  return (
    <main className="mx-auto grid min-h-dvh w-full max-w-sm content-center gap-6 p-6">
      <div className="grid gap-2">
        <h1 className="text-2xl font-semibold">Yeni workspace</h1>
        <p className="text-muted">
          İş akışları, üyeler ve API anahtarları bir workspace içinde tutulur.
        </p>
      </div>
      <form onSubmit={submit} className="grid gap-4">
        <FormError error={create.error} />
        <Field
          label="Ad"
          name="name"
          required
          maxLength={100}
          error={fieldErrors(create.error).name}
        />
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Oluşturuluyor…" : "Workspace oluştur"}
        </Button>
      </form>
      {memberships.length > 0 ? (
        <Link to="/" className="text-sm text-accent underline">
          Vazgeç
        </Link>
      ) : (
        <SignOutButton />
      )}
    </main>
  );
}
