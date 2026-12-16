// IRA's face as points of light: a sculpted female head with eyelids, lashes, irises, brows, nose,
// full lips and a soft jaw, plus flowing hair strands. Used by HoloEntity.
// Units: the head is about 2.6 tall; +z faces the viewer.

export type Part =
  | "skin" | "back" | "lidUpL" | "lidUpR" | "lidLowL" | "lidLowR" | "lashL" | "lashR" | "irisL" | "irisR"
  | "brow" | "nose" | "lipUp" | "lipLow" | "chin";

export type Face = { base: Float32Array; parts: Part[]; weight: Float32Array };

const R = { x: 0.92, y: 1.3, z: 1.0 };
const gauss = (d: number, w: number) => Math.exp(-(d * d) / (2 * w * w));
const g2 = (dx: number, dy: number, wx: number, wy: number) => Math.exp(-(dx * dx) / (2 * wx * wx) - (dy * dy) / (2 * wy * wy));

// Half-width of the head at height y: a soft female jaw that narrows to a small chin.
export function halfWidth(y: number): number {
  const t = y / R.y;
  let w = R.x * Math.sqrt(Math.max(0, 1 - t * t));
  if (y < -0.25) w *= 1 - 0.38 * Math.min(1, (-0.25 - y) / 1.05) ** 1.4;
  return w;
}

// How far the face comes forward at (x, y): an ellipsoid plus sculpted features.
export function surfaceZ(x: number, y: number): number {
  const hw = halfWidth(y);
  const k = 1 - (x / Math.max(hw, 1e-3)) ** 2;
  if (k <= 0) return 0;
  let z = R.z * Math.sqrt(k) * Math.min(1, Math.sqrt(Math.max(0, 1 - (y / R.y) ** 2)) * 1.15);
  const ax = Math.abs(x);
  z += 0.05 * gauss(y - 0.37, 0.06) * (ax < 0.6 ? 1 : 0.3);        // brow ridge
  z -= 0.11 * g2(ax - 0.33, y - 0.2, 0.13, 0.08);                    // eye sockets
  z += 0.06 * g2(ax - 0.5, y + 0.02, 0.12, 0.1);                     // cheekbones
  const bridge = Math.min(1, Math.max(0, (0.24 - y) / 0.5));
  z += 0.2 * gauss(x, 0.06 + 0.03 * bridge) * bridge * (y > -0.32 ? 1 : 0);   // nose bridge
  z += 0.09 * g2(x, y + 0.27, 0.09, 0.06);                           // nose tip
  z -= 0.03 * g2(x, y + 0.36, 0.05, 0.03);                           // philtrum
  z += 0.07 * g2(x, y + 0.5, 0.24, 0.08);                            // lips
  z -= 0.04 * g2(x, y + 0.63, 0.18, 0.04);                           // under the lip
  z += 0.06 * g2(x, y + 0.86, 0.16, 0.1);                            // chin
  return z;
}

// The almond outline of an eye: top (or bottom) lid at t in 0..1, opening 0..1.
export function lid(side: number, t: number, upper: boolean, open = 1) {
  const cx = side * 0.33, cy = 0.2, w = 0.19;
  const x = cx + (t - 0.5) * w * (side > 0 ? 1 : -1);
  const arch = Math.sin(Math.PI * t) ** 0.85;
  const tilt = (t - 0.5) * 0.025;  // outer corners lifted a little
  const y = upper ? cy + tilt + arch * 0.055 * open : cy + tilt - arch * 0.035;
  return [x, y, surfaceZ(x, y) + 0.025] as const;
}

export function buildFace(): Face {
  const pts: number[] = [], parts: Part[] = [], weight: number[] = [];
  const add = (x: number, y: number, z: number, part: Part, w: number) => { pts.push(x, y, z); parts.push(part); weight.push(w); };
  const jitter = () => (Math.random() - 0.5) * 0.012;

  // skin: a dense jittered grid over the front, skipping the open eyes and mouth
  for (let y = -1.2; y <= 1.22; y += 0.03) {
    const hw = halfWidth(y);
    for (let x = -hw; x <= hw; x += 0.03) {
      const jx = x + jitter(), jy = y + jitter();
      const ax = Math.abs(jx);
      if (g2(ax - 0.33, jy - 0.2, 0.1, 0.045) > 0.55) continue;       // eye opening
      if (g2(jx, jy + 0.5, 0.2, 0.03) > 0.6) continue;                 // mouth line
      const z = surfaceZ(jx, jy);
      if (z <= 0.05) continue;
      const edge = 1 - Math.min(1, ax / Math.max(hw, 0.01)) ** 6;    // fade towards the sides
      const feature = 0.55 + 0.5 * g2(ax - 0.5, jy + 0.02, 0.12, 0.1) + 0.6 * gauss(jx, 0.05) * (jy < 0.24 && jy > -0.32 ? 1 : 0);
      if (Math.random() < 0.72) add(jx, jy, z, jy < -0.75 ? "chin" : "skin", feature * (0.45 + 0.55 * edge));
    }
  }
  // the back and sides of the head, sparse, so turning shows a real 3D shape
  for (let i = 0; i < 1400; i++) {
    const u = Math.random() * 2 - 1, a = Math.random() * Math.PI * 2;
    const y = u * R.y, hw = halfWidth(y);
    add(Math.cos(a) * hw, y, Math.sin(a) * R.z * Math.sqrt(Math.max(0, 1 - u * u)) * (Math.sin(a) > 0 ? 0.55 : 1), "back", 0.35);
  }
  // eyes: almond lids, lashes on the upper lid (longer at the outer corner), iris and pupil
  for (const side of [-1, 1]) {
    const L = side < 0 ? "L" : "R";
    for (let i = 0; i <= 44; i++) {
      const t = i / 44;
      add(...lid(side, t, true), `lidUp${L}` as Part, 1.6);
      add(...lid(side, t, false), `lidLow${L}` as Part, 1.0);
    }
    for (let i = 0; i < 14; i++) {
      const t = 0.12 + (i / 13) * 0.82, outer = side > 0 ? t : 1 - t;
      const [x, y, z] = lid(side, t, true);
      for (let s = 1; s <= 4; s++) {
        const len = (0.018 + 0.03 * outer) * (s / 4);
        add(x + side * len * 0.55, y + len, z + len * 0.4, `lash${L}` as Part, 1.3);
      }
    }
    const cx = side * 0.33, cy = 0.2;
    for (let i = 0; i < 30; i++) {
      const a = (i / 30) * Math.PI * 2;
      add(cx + Math.cos(a) * 0.05, cy + Math.sin(a) * 0.05, surfaceZ(cx, cy) + 0.04, `iris${L}` as Part, 1.7);
    }
    for (let i = 0; i < 12; i++) {
      const a = Math.random() * Math.PI * 2, r = Math.random() * 0.018;
      add(cx + Math.cos(a) * r, cy + Math.sin(a) * r, surfaceZ(cx, cy) + 0.045, `iris${L}` as Part, 2.4);
    }
    // a thin, arched brow
    for (let i = 0; i <= 40; i++) {
      const t = i / 40, bx = side * (0.15 + t * 0.34);
      const by = 0.37 + Math.sin(Math.min(1, t * 1.25) * Math.PI * 0.85) * 0.06 - t * 0.02;
      const thick = 1 - t * 0.6;
      add(bx, by + (Math.random() - 0.5) * 0.012 * thick, surfaceZ(bx, by) + 0.02, "brow", 1.2 + 0.4 * thick);
    }
  }
  // nose: the bridge's two edges, the tip, the wings and the nostrils
  for (let i = 0; i <= 40; i++) {
    const t = i / 40, y = 0.18 - t * 0.44, spread = 0.03 + t * 0.03;
    for (const sx of [-1, 1]) add(sx * spread, y, surfaceZ(sx * spread, y) + 0.01, "nose", 1.1 + t * 0.4);
  }
  for (let i = 0; i <= 36; i++) {
    const a = Math.PI * (0.05 + 0.9 * (i / 36)), x = Math.cos(a) * 0.115, y = -0.29 - Math.sin(a) * 0.03;
    add(x, y, surfaceZ(x, y) + 0.02, "nose", 1.5);
  }
  for (const sx of [-1, 1]) for (let i = 0; i < 10; i++) {
    const a = (i / 10) * Math.PI * 2, x = sx * 0.045 + Math.cos(a) * 0.022, y = -0.315 + Math.sin(a) * 0.01;
    add(x, y, surfaceZ(x, y) + 0.015, "nose", 1.8);
  }
  // full lips with a cupid's bow, filled with light
  for (let i = 0; i <= 60; i++) {
    const t = i / 60, x = (t - 0.5) * 0.5, c = Math.sin(Math.PI * t);
    const bow = 0.022 * c - 0.016 * gauss(t - 0.5, 0.06) + 0.01 * (gauss(t - 0.4, 0.05) + gauss(t - 0.6, 0.05));
    const upTop = -0.455 + bow, mid = -0.5, lowBottom = -0.5 - 0.075 * c ** 0.9;
    for (let s = 0; s <= 3; s++) {
      const yu = mid + (upTop - mid) * (s / 3), yl = mid + (lowBottom - mid) * (s / 3);
      add(x, yu, surfaceZ(x, yu) + 0.02, "lipUp", s === 3 || s === 0 ? 1.7 : 1.1);
      add(x, yl, surfaceZ(x, yl) + 0.02, "lipLow", s === 3 || s === 0 ? 1.7 : 1.1);
    }
  }
  // the jawline, from ear to chin to ear
  for (let i = 0; i <= 70; i++) {
    const t = i / 70, y = -0.2 - Math.sin(t * Math.PI) * 0.0 - (1 - Math.abs(t - 0.5) * 2) * 0.95;
    const x = (t - 0.5) * 2 * halfWidth(Math.max(y, -1.25)) * 0.98;
    add(x, y, Math.max(0.05, surfaceZ(x, y)), "chin", 1.2);
  }
  return { base: new Float32Array(pts), parts, weight: new Float32Array(weight) };
}

// Hair: strands of light growing from a parting along the top of the head, curving over the skull
// and falling softly past the shoulders, with gentle waves and uneven lengths. Each strand is a
// list of points; the renderer sways their lower parts.
export function buildHair(): Float32Array[] {
  const strands: Float32Array[] = [];
  const steps = 40;
  for (let i = 0; i < 170; i++) {
    const side = i % 2 === 0 ? 1 : -1;
    const zp = 0.3 - Math.random() * 1.15;                   // where on the parting, front to back
    const slice = Math.sqrt(Math.max(0.05, 1 - (zp / R.z) ** 2));
    const reach = 1.0 + Math.random() * 0.25;                 // how far over the skull before it falls
    const fall = 1.5 + Math.random() * 1.3;                   // how long the falling part is
    const wavePhase = Math.random() * Math.PI * 2, waveSize = 0.02 + Math.random() * 0.035;
    const out = 0.05 + Math.random() * 0.05;                  // a little above the scalp
    const pts: number[] = [];
    let endX = 0, endY = 0, endZ = 0;
    for (let s = 0; s <= steps; s++) {
      const t = s / steps;
      const overT = Math.min(1, t / 0.32), a = overT * reach;
      let x: number, y: number, z: number;
      if (t <= 0.32) {
        // over the skull, on an ellipse a little bigger than the head at this depth
        x = side * Math.sin(a) * (R.x * slice + out);
        y = Math.cos(a) * (R.y * slice + out);
        z = zp * (1 - 0.15 * overT);
        endX = x; endY = y; endZ = z;
      } else {
        // falling: straight down with a soft wave, drifting slightly out and back
        const d = (t - 0.32) / 0.68;
        x = endX + side * (d * d * 0.32 + Math.sin(d * 5 + wavePhase) * waveSize * d);
        y = endY - d * fall;
        z = endZ - d * 0.25 + Math.cos(d * 4 + wavePhase) * waveSize * 0.5;
      }
      pts.push(x, y, z);
    }
    strands.push(new Float32Array(pts));
  }
  return strands;
}
