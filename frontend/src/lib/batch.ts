/**
 * Collect items and hand them over together, at most once per `ms` and never while the
 * previous run is still busy.
 */
export function batch<T>(ms: number, run: (items: ReadonlySet<T>) => Promise<unknown>) {
  let items = new Set<T>();
  let timer: ReturnType<typeof setTimeout> | undefined;
  let busy = false;

  const schedule = () => {
    if (busy || timer !== undefined || items.size === 0) return;
    timer = setTimeout(() => {
      timer = undefined;
      const taken = items;
      items = new Set();
      busy = true;
      void run(taken).finally(() => {
        busy = false;
        schedule();
      });
    }, ms);
  };

  return {
    add: (item: T) => {
      items.add(item);
      schedule();
    },
    cancel: () => {
      clearTimeout(timer);
      timer = undefined;
      items.clear();
    },
  };
}
