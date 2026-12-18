import { useEffect, useRef, useState } from "react";
import type { Application } from "@splinetool/runtime";

import { SignInSceneFallback } from "@/features/signin/SignInSceneFallback";
import { SignInOrbitFallback } from "@/features/signin/SignInOrbitFallback";
import {
  SPLINE_SCENE_CODE_URL,
  SPLINE_WASM_PATH,
} from "@/features/signin/spline";

type SceneStatus = "loading" | "ready" | "error";
type Renderer = "webgpu" | "webgl";
const LOAD_TIMEOUT = 20_000;

async function selectRenderer(): Promise<Renderer | null> {
  try {
    const gpu = (
      navigator as Navigator & {
        gpu?: {
          requestAdapter: () => Promise<{
            info?: { isFallbackAdapter?: boolean };
          } | null>;
        };
      }
    ).gpu;
    const adapter = await gpu?.requestAdapter();
    // Software WebGPU is too expensive for a sign-in screen on a VM.
    if (adapter && !adapter.info?.isFallbackAdapter) return "webgpu";
  } catch {
    // Try WebGL if WebGPU initialization fails.
  }
  try {
    const context = document.createElement("canvas").getContext("webgl2", {
      failIfMajorPerformanceCaveat: true,
    });
    if (context) {
      context.getExtension("WEBGL_lose_context")?.loseContext();
      return "webgl";
    }
  } catch {
    // No hardware renderer: the local orbit preview is still interactive.
  }
  return null;
}

// Runtime 2.0.258 exposes controls through Application.controls. Its orbit
// control shape is not separately typed; keep this scene-specific adjustment
// guarded and regression-tested against the pinned runtime.
function centerOrbit(
  app: Application,
  width: number,
  height: number,
  initial: boolean,
) {
  const orbit = app.controls?.orbitControls;
  const camera = orbit?.object;
  if (
    !camera?.isOrthographicCamera ||
    !orbit.target ||
    typeof orbit.setTarget !== "function"
  ) {
    throw new Error("Unsupported brand camera");
  }
  if (initial) {
    const { x, y, z } = camera.position;
    const target = orbit.target;
    const offset = { x: x - target.x, y: y - target.y, z: z - target.z };
    // Keep the authored viewing direction; move the orbit pivot to the
    // center of the hexagonal platform instead of the exported distant pivot.
    orbit.setTarget(0, 150, 0);
    camera.position.set(offset.x, offset.y + 150, offset.z);
  }
  // Fit the original scene within the smaller dimension of the card.
  camera.zoom = 0.0094797825375451 * Math.min(width / 900, height / 600);
  camera.updateProjectionMatrix();
  orbit.update();
  app.requestRender();
}

export function SignInSplineScene() {
  const [status, setStatus] = useState<SceneStatus>("loading");
  const [renderer, setRenderer] = useState<Renderer | null>(null);
  const hostRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    let active = true;
    let application: Application | undefined;
    let observer: ResizeObserver | undefined;
    let canvas: HTMLCanvasElement | undefined;
    let timeout: number | undefined;
    const controller = new AbortController();

    const release = () => {
      if (timeout !== undefined) window.clearTimeout(timeout);
      controller.abort();
      observer?.disconnect();
      const app = application;
      application = undefined;
      try {
        app?.dispose();
      } catch {
        /* Still remove the failed canvas. */
      }
      canvas?.remove();
    };
    const fail = () => {
      if (!active) return;
      active = false;
      release();
      setRenderer(null);
      setStatus("error");
    };

    timeout = window.setTimeout(fail, LOAD_TIMEOUT);
    void (async () => {
      const backend = await selectRenderer();
      if (!active) return;
      if (!backend) {
        fail();
        return;
      }
      const { Application } = await import("@splinetool/runtime");
      if (!active) return;
      canvas = document.createElement("canvas");
      canvas.className = "block h-full w-full bg-transparent";
      canvas.addEventListener("webglcontextlost", fail, { once: true });
      host.appendChild(canvas);
      const app = new Application(canvas, {
        renderer: backend,
        wasmPath: SPLINE_WASM_PATH,
        htmlContentMode: "none",
      });
      application = app;
      await app.load(SPLINE_SCENE_CODE_URL, undefined, {
        signal: controller.signal,
      });
      if (!active) return;
      try {
        app.setBackgroundColor("rgba(0,0,0,0)");
      } catch {
        /* Scene is already loaded. */
      }
      const resize = (initial: boolean) => {
        const width = host.clientWidth;
        const height = host.clientHeight;
        if (!width || !height) return;
        centerOrbit(app, width, height, initial);
      };
      // Only reveal after the runtime has had an opportunity to paint.
      const onRendered = () => {
        if (!active) return;
        if (timeout !== undefined) window.clearTimeout(timeout);
        setRenderer(backend);
        setStatus("ready");
        app.removeEventListener("rendered", onRendered);
      };
      app.addEventListener("rendered", onRendered);
      resize(true);
      if (typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(() => {
          if (!active) return;
          try {
            resize(false);
          } catch {
            fail();
          }
        });
        observer.observe(host);
      }
    })().catch(fail);
    return () => {
      active = false;
      release();
    };
  }, []);

  return (
    <div
      className="relative h-full w-full overflow-hidden bg-transparent"
      data-testid="signin-spline-scene"
      data-scene-status={status}
      data-renderer={renderer ?? "none"}
      data-embed-mode="react-spline"
    >
      <div
        className={`absolute inset-0 z-0 transition-opacity duration-500 ${
          status === "ready" ? "pointer-events-none opacity-0" : "opacity-100"
        }`}
      >
        {status === "error" ? <SignInOrbitFallback /> : <SignInSceneFallback />}
      </div>
      <div
        ref={hostRef}
        className={`absolute inset-0 z-10 bg-transparent transition-opacity duration-700 ${
          status === "ready" ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
      />
      {status === "loading" ? (
        <p className="sr-only" role="status">
          Loading brand scene
        </p>
      ) : null}
    </div>
  );
}
