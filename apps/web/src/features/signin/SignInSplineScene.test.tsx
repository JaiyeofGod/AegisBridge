import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SignInSplineScene } from "@/features/signin/SignInSplineScene";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Sign-in Spline scene", () => {
  it("keeps static artwork visible until the runtime paints", async () => {
    render(<SignInSplineScene />);
    const scene = screen.getByTestId("signin-spline-scene");
    expect(scene).toHaveAttribute("data-scene-status", "loading");
    expect(
      within(scene).getByTestId("signin-scene-fallback").parentElement,
    ).toHaveClass("opacity-100");
    expect(scene.querySelector(".duration-700")).toHaveClass("opacity-0");
    await waitFor(() =>
      expect(scene).toHaveAttribute("data-scene-status", "ready"),
    );
    expect(scene).toHaveAttribute("data-renderer", "webgpu");
    expect(scene.querySelector(".duration-700")).toHaveClass("opacity-100");
    expect(within(scene).queryByRole("status")).not.toBeInTheDocument();
  });

  it("keeps the live canvas when a background adjustment throws", async () => {
    globalThis.__aegisSplineMock = "load-adjustment-throws";
    render(<SignInSplineScene />);
    await waitFor(() =>
      expect(screen.getByTestId("signin-spline-scene")).toHaveAttribute(
        "data-scene-status",
        "ready",
      ),
    );
  });

  it("uses WebGL when WebGPU is unavailable", async () => {
    Object.defineProperty(navigator, "gpu", {
      configurable: true,
      value: undefined,
    });
    const loseContext = vi.fn();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      getExtension: () => ({ loseContext }),
    } as unknown as WebGL2RenderingContext);
    render(<SignInSplineScene />);
    await waitFor(() =>
      expect(screen.getByTestId("signin-spline-scene")).toHaveAttribute(
        "data-renderer",
        "webgl",
      ),
    );
    expect(loseContext).toHaveBeenCalledOnce();
  });

  it("rejects fallback WebGPU and retains interactive local preview", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    Object.defineProperty(navigator, "gpu", {
      configurable: true,
      value: {
        requestAdapter: async () => ({ info: { isFallbackAdapter: true } }),
      },
    });
    render(<SignInSplineScene />);
    const scene = screen.getByTestId("signin-spline-scene");
    await waitFor(() =>
      expect(scene).toHaveAttribute("data-scene-status", "error"),
    );
    expect(scene.querySelector("canvas")).not.toBeInTheDocument();
    const sprite = scene.querySelector('img[src$="orbit.webp"]');
    expect(sprite).not.toBeNull();
    fireEvent.load(sprite!);
    const slider = screen.getByRole("slider");
    fireEvent.keyDown(slider, { key: "ArrowRight" });
    expect(slider).toHaveAttribute("data-frame", "1");
    fireEvent.keyDown(slider, { key: "Home" });
    expect(slider).toHaveAttribute("data-frame", "0");
  });

  it("removes the canvas after a rejected scene load", async () => {
    globalThis.__aegisSplineMock = "error";
    render(<SignInSplineScene />);
    const scene = screen.getByTestId("signin-spline-scene");
    await waitFor(() =>
      expect(scene).toHaveAttribute("data-scene-status", "error"),
    );
    expect(scene.querySelector("canvas")).not.toBeInTheDocument();
    expect(
      within(scene).getByTestId("signin-scene-fallback"),
    ).toBeInTheDocument();
  });

  it("restores the preview after losing the live graphics context", async () => {
    render(<SignInSplineScene />);
    const scene = screen.getByTestId("signin-spline-scene");
    await waitFor(() =>
      expect(scene).toHaveAttribute("data-scene-status", "ready"),
    );
    fireEvent(scene.querySelector("canvas")!, new Event("webglcontextlost"));
    expect(scene).toHaveAttribute("data-scene-status", "error");
    expect(scene.querySelector("canvas")).not.toBeInTheDocument();
  });

  it("bounds a stalled graphics probe and ignores late completion", async () => {
    vi.useFakeTimers();
    let resolve!: (value: object) => void;
    Object.defineProperty(navigator, "gpu", {
      configurable: true,
      value: {
        requestAdapter: () =>
          new Promise<object>((r) => {
            resolve = r;
          }),
      },
    });
    render(<SignInSplineScene />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20_000);
    });
    expect(screen.getByTestId("signin-spline-scene")).toHaveAttribute(
      "data-scene-status",
      "error",
    );
    await act(async () => {
      resolve({});
    });
    expect(
      screen.getByTestId("signin-spline-scene").querySelector("canvas"),
    ).not.toBeInTheDocument();
  });
});
