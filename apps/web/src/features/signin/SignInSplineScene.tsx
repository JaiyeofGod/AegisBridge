import {
  Component,
  lazy,
  Suspense,
  useEffect,
  useState,
  type ErrorInfo,
  type ReactNode,
} from "react";
import type { Application } from "@splinetool/runtime";

import { SignInSceneFallback } from "@/features/signin/SignInSceneFallback";
import { SPLINE_SCENE_CODE_URL, SPLINE_WASM_PATH } from "@/features/signin/spline";

type SceneStatus = "loading" | "ready" | "error";

const Spline = lazy(() => import("@splinetool/react-spline"));

function supportsWebGL2(): boolean {
  try {
    const context = document.createElement("canvas").getContext("webgl2");
    if (!context) return false;
    // Release the temporary probe; the runtime will create its own context.
    context.getExtension("WEBGL_lose_context")?.loseContext();
    return true;
  } catch {
    return false;
  }
}

type SceneErrorBoundaryProps = {
  onError: () => void;
  children: ReactNode;
};

type SceneErrorBoundaryState = { failed: boolean };

class SceneErrorBoundary extends Component<SceneErrorBoundaryProps, SceneErrorBoundaryState> {
  state: SceneErrorBoundaryState = { failed: false };

  static getDerivedStateFromError(): SceneErrorBoundaryState {
    return { failed: true };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    this.props.onError();
  }

  render() {
    if (this.state.failed) return null;
    return this.props.children;
  }
}

/**
 * Spline may inject an empty sandbox iframe with an opaque sheet.
 * Hide those overlays so the WebGL canvas remains visible in the card.
 */
function neutralizeHtmlOverlay(root: HTMLElement) {
  root.querySelectorAll("iframe").forEach((iframe) => {
    iframe.style.display = "none";
    iframe.style.pointerEvents = "none";
    iframe.setAttribute("aria-hidden", "true");
  });
}

/**
 * Official @splinetool/react-spline runtime using the self-hosted .splinecode.
 * Mounts immediately so ParentSize can measure the explicit card box.
 *
 * Camera framing, light rigs, and pointer behavior are authored in the Spline
 * editor. This export does not expose a safe runtime variable or follow event
 * for those, so the React layer only reveals the canvas after load.
 */
export function SignInSplineScene() {
  const [status, setStatus] = useState<SceneStatus>("loading");
  const [canRender, setCanRender] = useState(false);

  useEffect(() => {
    // The authored Both (Auto) export supports either graphics backend.
    // Retain the poster only when neither is usable.
    let active = true;
    const gpu = (
      navigator as Navigator & {
        gpu?: { requestAdapter: () => Promise<unknown> };
      }
    ).gpu;
    const finish = (available: boolean) => {
      if (!active) return;
      active = false;
      window.clearTimeout(timeout);
      if (available || supportsWebGL2()) setCanRender(true);
      else setStatus("error");
    };
    const timeout = window.setTimeout(() => finish(false), 5000);
    Promise.resolve()
      .then(() => gpu?.requestAdapter())
      .then((adapter) => finish(Boolean(adapter)))
      .catch(() => finish(false));
    return () => {
      active = false;
      window.clearTimeout(timeout);
    };
  }, []);

  const handleLoad = (app: Application) => {
    try {
      app.setBackgroundColor("rgba(0,0,0,0)");
      const root = app.canvas.parentElement;
      if (root) {
        neutralizeHtmlOverlay(root);
      }
    } catch {
      // The scene has already loaded. A background or overlay adjustment must
      // not be reported as a load failure, or the runtime will hide the canvas.
    } finally {
      setStatus("ready");
    }
  };

  const showFallback = status !== "ready";

  return (
    <div
      className="relative h-full w-full overflow-hidden bg-transparent"
      data-testid="signin-spline-scene"
      data-scene-status={status}
      data-embed-mode="react-spline"
    >
      <div
        className={`absolute inset-0 z-0 transition-opacity duration-500 ${
          showFallback ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
      >
        <SignInSceneFallback />
      </div>

      {status !== "error" ? (
        <div
          className={`absolute inset-0 z-10 bg-transparent transition-opacity duration-700 [&_iframe]:hidden ${
            status === "ready" ? "opacity-100" : "opacity-0"
          }`}
        >
          <SceneErrorBoundary onError={() => setStatus("error")}>
            <Suspense fallback={null}>
              {canRender ? (
                <Spline
                  scene={SPLINE_SCENE_CODE_URL}
                  wasmPath={SPLINE_WASM_PATH}
                  onLoad={handleLoad}
                  className="h-full w-full bg-transparent [&_canvas]:block [&_canvas]:h-full [&_canvas]:w-full [&_canvas]:bg-transparent"
                  style={{ background: "transparent", width: "100%", height: "100%" }}
                />
              ) : null}
            </Suspense>
          </SceneErrorBoundary>
        </div>
      ) : null}

      {status === "loading" ? (
        <p className="sr-only" role="status">
          Loading brand scene
        </p>
      ) : null}
    </div>
  );
}
