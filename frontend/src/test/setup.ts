import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { FakeSocket } from "./live";

// jsdom has no matchMedia.
vi.stubGlobal("matchMedia", (query: string) => ({
  matches: false,
  media: query,
  addEventListener: () => undefined,
  removeEventListener: () => undefined,
}));

// Nor does it lay anything out, so there are no sizes to observe. Assigned rather than
// stubbed: stubs are removed after each test.
globalThis.ResizeObserver = class {
  observe = () => undefined;
  unobserve = () => undefined;
  disconnect = () => undefined;
};

globalThis.WebSocket = FakeSocket as unknown as typeof WebSocket;

afterEach(() => {
  FakeSocket.opened = [];
  cleanup();
  localStorage.clear();
});
