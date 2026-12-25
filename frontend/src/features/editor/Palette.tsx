import { useState } from "react";

import type { NodeType } from "../workflows/queries";
import { CATEGORY_NAMES } from "./categories";
import { useEditor } from "./store";

export const DRAG_TYPE = "application/x-flowcore-node";

const CATEGORIES = Object.keys(CATEGORY_NAMES) as NodeType["category"][];

/** The node catalog. Drag an entry to the canvas, or press it to add it in the middle. */
export function Palette({ onAdd }: { onAdd: (type: NodeType) => void }) {
  const catalog = useEditor((state) => state.catalog);
  const [query, setQuery] = useState("");
  const words = query.trim().toLowerCase();
  const found = [...catalog.values()].filter(({ type, title, description }) =>
    `${type} ${title} ${description}`.toLowerCase().includes(words),
  );
  return (
    <section
      aria-label="Adımlar"
      className="flex max-h-48 shrink-0 flex-col gap-3 overflow-y-auto border-b border-line bg-surface p-3 lg:max-h-none lg:w-52 lg:border-r lg:border-b-0"
    >
      <input
        type="search"
        aria-label="Adım ara"
        placeholder="Adım ara"
        className="h-9 w-full shrink-0 rounded-md border border-line bg-surface px-2.5 text-sm"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
        }}
      />
      {found.length === 0 && <p className="text-sm text-muted">Eşleşen adım yok.</p>}
      {CATEGORIES.map((category) => {
        const types = found.filter((type) => type.category === category);
        if (types.length === 0) return null;
        return (
          <div key={category} className="grid gap-1">
            <h2 className="text-xs font-medium text-muted">{CATEGORY_NAMES[category]}</h2>
            {types.map((type) => (
              <button
                key={type.type}
                type="button"
                draggable
                title={type.description}
                className="cursor-grab rounded-md border border-line px-2.5 py-1.5 text-left text-sm hover:border-accent"
                onDragStart={(event) => {
                  event.dataTransfer.setData(DRAG_TYPE, type.type);
                  event.dataTransfer.effectAllowed = "copy";
                }}
                onClick={() => {
                  onAdd(type);
                }}
              >
                {type.title}
              </button>
            ))}
          </div>
        );
      })}
    </section>
  );
}
