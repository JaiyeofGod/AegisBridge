/**
 * Locally rendered still of the original Spline artwork, not a substitute
 * design. It remains visible on devices without WebGPU or with reduced motion.
 */
export function SignInSceneFallback() {
  return (
    <div
      className="relative h-full w-full overflow-hidden bg-transparent"
      data-testid="signin-scene-fallback"
      aria-hidden
    >
      <img
        src="/scenes/aegisbridge-signin-poster.webp"
        alt=""
        className="h-full w-full object-contain"
        draggable={false}
      />
    </div>
  );
}
