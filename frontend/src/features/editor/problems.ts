import { ApiError } from "../../api/errors";
import { type Catalog, type Definition, type Graph, reachable } from "./definition";
import { check, type Path } from "./form/schema";
import { inputPorts, outputPorts } from "./ports";

/** Something that keeps the workflow from being saved. `path` points into the node's config. */
export type Problem = { nodeId: string | null; path: Path; message: string };

/** Checks that need no server. The server repeats them and also checks expressions. */
export function findProblems({ nodes, edges }: Graph, catalog: Catalog): Problem[] {
  const problems: Problem[] = [];
  const add = (nodeId: string | null, message: string, path: Path = []) =>
    problems.push({ nodeId, path, message });

  const triggers = nodes.filter((n) => catalog.get(n.data.spec.type)?.category === "trigger");
  if (triggers.length === 0) add(null, "İş akışında bir tetikleyici olmalı.");
  for (const extra of triggers.slice(1)) add(extra.id, "Yalnızca bir tetikleyici olabilir.");

  const reached = reachable(
    triggers.map(({ id }) => id),
    edges,
  );
  for (const { id, data } of nodes) {
    const type = catalog.get(data.spec.type);
    if (!type) {
      add(id, `Bilinmeyen adım türü: ${data.spec.type}`);
      continue;
    }
    if (inputPorts(type).length > 0 && !reached.has(id)) {
      const connected = edges.some((edge) => edge.target === id);
      if (!connected) add(id, "Bu adıma gelen bağlantı yok.");
      else if (triggers.length > 0) add(id, "Tetikleyiciden bu adıma ulaşılamıyor.");
    }
    const schema = type.config_schema;
    for (const { path, message } of check(schema, data.spec.config, schema)) add(id, message, path);
    const names = outputPorts(type, data.spec.config).map(({ name }) => name);
    if (new Set(names).size < names.length) add(id, "Çıkış adları birbirinden farklı olmalı.");
  }
  return problems;
}

/** Rules only the server checks, by issue code. Others keep the server's own message. */
const SERVER_MESSAGES: Record<string, string> = {
  "expression.invalid": "İfade okunamadı",
  "expression.unknown_variable": "İfadede bilinmeyen değişken var",
  "expression.unknown_node": "İfade olmayan bir adıma başvuruyor",
  "expression.not_ancestor": "İfade, bu adımdan önce çalışmayan bir adıma başvuruyor",
  "edge.incompatible_schema": "Önceki adım, bu adımın beklediği alanları üretmiyor",
};

/** The problems of a rejected save, or `null` if it failed for another reason. */
export function rejectedProblems(error: unknown, sent: Definition): Problem[] | null {
  if (!(error instanceof ApiError) || error.code !== "workflow.invalid_definition") return null;
  return error.details.map(({ loc, type, message }) => {
    const [, list, index, field, ...rest] = loc ?? [];
    const known = SERVER_MESSAGES[type ?? ""];
    const at = typeof index === "number" ? index : -1;
    const nodeId = (list === "nodes" ? sent.nodes[at]?.id : sent.edges[at]?.to) ?? null;
    return {
      nodeId,
      path: list === "nodes" && field === "config" ? rest : [],
      message: known ? `${known}: ${message}` : message,
    };
  });
}
