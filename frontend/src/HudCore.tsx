import React from "react";

// The holographic core in the middle of IRA's HUD. Its colour and motion follow the voice state,
// with the same palette as the floating desktop orb (electron/orb.html), so both always agree.
export type CoreState = "starting" | "idle" | "follow" | "hearing" | "thinking" | "speaking" | "paused" | "error" | "off";

const TICKS = Array.from({ length: 60 }, (_, i) => i);

export function HudCore({ state, label, detail }: { state: CoreState; label: string; detail: string }) {
  return (
    <div className={`hud-core core-${state}`} role="img" aria-label={`IRA is ${label.toLowerCase()}`}>
      <svg viewBox="0 0 400 400" className="core-svg" aria-hidden="true">
        <defs>
          <radialGradient id="core-fill" cx="42%" cy="38%" r="62%">
            <stop offset="0%" stopColor="#ffffff" stopOpacity="0.95" />
            <stop offset="35%" stopColor="var(--core)" stopOpacity="0.9" />
            <stop offset="100%" stopColor="var(--core-deep)" stopOpacity="1" />
          </radialGradient>
          <radialGradient id="core-halo" cx="50%" cy="50%" r="50%">
            <stop offset="45%" stopColor="var(--core)" stopOpacity="0.35" />
            <stop offset="100%" stopColor="var(--core)" stopOpacity="0" />
          </radialGradient>
        </defs>
        <circle cx="200" cy="200" r="190" fill="url(#core-halo)" className="core-halo" />
        <g className="ring ring-ticks">
          {TICKS.map((i) => (
            <line key={i} x1="200" y1="22" x2="200" y2={i % 5 === 0 ? 38 : 30}
              transform={`rotate(${i * 6} 200 200)`} />
          ))}
        </g>
        <circle cx="200" cy="200" r="150" className="ring ring-dashed" />
        <g className="ring ring-arcs">
          <path d="M 200 72 A 128 128 0 0 1 328 200" />
          <path d="M 200 328 A 128 128 0 0 1 72 200" />
        </g>
        <circle cx="200" cy="200" r="112" className="ring ring-thin" />
        <circle cx="200" cy="200" r="78" className="core-ripple ripple-a" />
        <circle cx="200" cy="200" r="78" className="core-ripple ripple-b" />
        <circle cx="200" cy="200" r="78" fill="url(#core-fill)" className="core-ball" />
      </svg>
      <div className="core-readout" aria-live="polite">
        <span className="core-label">{label}</span>
        <span className="core-detail">{detail}</span>
      </div>
    </div>
  );
}
