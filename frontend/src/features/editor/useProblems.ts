import { createContext, use } from "react";

import type { Problem } from "./problems";

/** Problems to show now; empty until the first attempt to save. Computed once per edit. */
export const ProblemsContext = createContext<Problem[]>([]);

export function useProblems(): Problem[] {
  return use(ProblemsContext);
}
