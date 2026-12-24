import createClient from "openapi-fetch";

import { toApiError } from "./errors";
import type { paths } from "./schema";
import { authorizedFetch } from "./session";

export const api = createClient<paths>({
  baseUrl: window.location.origin,
  fetch: authorizedFetch,
});

/** Take the payload out of the `{data, meta}` envelope, or throw an `ApiError`. */
export async function unwrap<T>(
  call: Promise<{ data?: { data: T }; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await call;
  if (!data) throw toApiError(error, response);
  return data.data;
}
