import type { NodeType } from "../features/workflows/queries";
import catalog from "./catalog.json";

/** Some entries of the real node catalog (`GET /api/v1/nodes`). */
export const NODE_TYPES = catalog as unknown as NodeType[];
export const CATALOG = new Map(NODE_TYPES.map((type) => [type.type, type]));
