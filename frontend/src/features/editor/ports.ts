import type { NodeType } from "../workflows/queries";

/**
 * `id` is what an edge in the editor holds on to, `name` is what the definition stores.
 * They differ only for a Switch: its ports are named in the config, and renaming one must
 * not detach its edges.
 */
export type Port = { id: string; name: string };

export type Config = Record<string, unknown>;

const FALLBACK = "fallback";

function switchRules(config: Config): unknown[] {
  return Array.isArray(config.rules) ? config.rules : [];
}

/** Mirrors `SwitchNode.outputs()`. The catalog cannot describe ports that depend on a config. */
function switchPorts(config: Config): Port[] {
  const ports = switchRules(config).map((rule, index) => {
    const name = (rule as { port?: unknown } | null)?.port;
    return { id: `rule:${index}`, name: typeof name === "string" ? name : "" };
  });
  if (config.fallback_port !== null) {
    const name = config.fallback_port;
    ports.push({ id: FALLBACK, name: typeof name === "string" ? name : "fallback" });
  }
  return ports;
}

const fixed = (names: string[]): Port[] => names.map((name) => ({ id: name, name }));

export function outputPorts(type: NodeType | undefined, config: Config): Port[] {
  if (type?.type === "logic.switch") return switchPorts(config);
  return fixed(type?.output_ports ?? []);
}

export function inputPorts(type: NodeType | undefined): Port[] {
  return fixed(type?.input_ports ?? []);
}

/** Where the edges of an output port go after a config change; `null` means the port is gone. */
export function movedPort(
  type: NodeType | undefined,
  before: Config,
  after: Config,
  portId: string,
): string | null {
  if (type?.type !== "logic.switch") return portId;
  let moved = portId;
  const [was, is] = [switchRules(before), switchRules(after)];
  if (portId.startsWith("rule:") && is.length < was.length) {
    // Rules that did not change keep their identity, so the first difference is the removed one.
    const removed = was.findIndex((rule, index) => rule !== is[index]);
    const index = Number(portId.slice("rule:".length));
    if (index === removed) return null;
    if (index > removed) moved = `rule:${index - 1}`;
  }
  return switchPorts(after).some((port) => port.id === moved) ? moved : null;
}
