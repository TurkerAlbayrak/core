const KEY = "flowcore.workspace";

/** Only a hint for where to start; the list from the API decides what can be opened. */
export function lastWorkspace(): string | null {
  return localStorage.getItem(KEY);
}

export function rememberWorkspace(slug: string): void {
  localStorage.setItem(KEY, slug);
}
