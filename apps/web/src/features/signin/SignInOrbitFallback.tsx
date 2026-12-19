import { useRef, useState } from "react";

import { SignInSceneFallback } from "@/features/signin/SignInSceneFallback";

const FRAMES = 24;
const SPRITE = "/scenes/aegisbridge-signin-orbit.webp";
const wrap = (n: number) => ((n % FRAMES) + FRAMES) % FRAMES;

/** Real views rendered from the original local scene, not a software 3D engine. */
export function SignInOrbitFallback() {
  const [frame, setFrame] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const drag = useRef<{ x: number; frame: number; id: number } | null>(null);

  return (
    <div
      className="absolute inset-0 grid place-items-center [container-type:size]"
      data-testid="signin-orbit-fallback"
    >
      {/* Retain the local still if the sprite cannot load. */}
      {!loaded && <SignInSceneFallback />}
      <img
        src={SPRITE}
        alt=""
        className="hidden"
        onLoad={() => setLoaded(true)}
      />
      {loaded && (
        <div
          role="slider"
          tabIndex={0}
          aria-label="Rotate artwork preview"
          aria-valuemin={0}
          aria-valuemax={FRAMES - 1}
          aria-valuenow={frame}
          aria-valuetext={`${frame * 15} degrees`}
          title="Drag to rotate the artwork"
          data-frame={frame}
          className="aspect-[3/2] w-[min(100cqw,150cqh)] touch-pan-y cursor-grab select-none outline-offset-4 active:cursor-grabbing"
          style={{
            backgroundImage: `url(${SPRITE})`,
            backgroundSize: "600% 400%",
            backgroundPosition: `${(frame % 6) * 20}% ${Math.floor(frame / 6) * (100 / 3)}%`,
          }}
          onPointerDown={(event) => {
            if (event.button !== 0) return;
            drag.current = { x: event.clientX, frame, id: event.pointerId };
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            const start = drag.current;
            if (start?.id === event.pointerId)
              setFrame(
                wrap(start.frame + Math.round((start.x - event.clientX) / 14)),
              );
          }}
          onLostPointerCapture={() => {
            drag.current = null;
          }}
          onPointerCancel={() => {
            drag.current = null;
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
              event.preventDefault();
              setFrame((current) =>
                wrap(current + (event.key === "ArrowRight" ? 1 : -1)),
              );
            }
            if (event.key === "Home" || event.key === "End") {
              event.preventDefault();
              setFrame(event.key === "Home" ? 0 : FRAMES - 1);
            }
          }}
        />
      )}
    </div>
  );
}
