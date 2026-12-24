import { errorMessage } from "../api/errors";

export function FormError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-danger px-3 py-2 text-sm text-danger">
      {errorMessage(error)}
    </p>
  );
}
