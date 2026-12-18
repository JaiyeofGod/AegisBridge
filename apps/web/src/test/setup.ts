import "@testing-library/jest-dom/vitest";
import { configure, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

import { clearCsrfToken } from "@/services/csrf";
import { installApiFetch } from "@/test/api-fixtures";

configure({ asyncUtilTimeout: 10_000 });

beforeEach(() => {
  clearCsrfToken();
  installApiFetch();
  Object.defineProperty(navigator, "gpu", {
    configurable: true,
    value: { requestAdapter: async () => ({}) },
  });
});

afterEach(() => {
  cleanup();
  clearCsrfToken();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "gpu");
  delete globalThis.__aegisSplineMock;
});

type SplineMockMode = "ready" | "error" | "load-adjustment-throws" | "hang";

declare global {
  var __aegisSplineMock: SplineMockMode | undefined;
}

// jsdom has no GPU. Exercise the application lifecycle without invoking a GPU.
vi.mock("@splinetool/runtime", () => ({
  Application: class MockApplication {
    constructor(public canvas: HTMLCanvasElement) {}
    async load() {
      if (globalThis.__aegisSplineMock === "error")
        throw new Error("Scene load rejected");
      if (globalThis.__aegisSplineMock === "hang") await new Promise(() => {});
    }
    addEventListener(_event: string, cb: () => void) {
      queueMicrotask(cb);
    }
    setBackgroundColor() {
      if (globalThis.__aegisSplineMock === "load-adjustment-throws")
        throw new Error("Background adjustment failed");
    }
    removeEventListener() {}
    dispose() {}
  },
}));
