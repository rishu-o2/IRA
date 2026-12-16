import React, { useEffect, useRef } from "react";
import * as THREE from "three";

// IRA as a holographic being, made of light:
// - a face formed by a living cloud of particles (eyes that blink, brows, nose, lips whose mouth
//   opens with IRA's real voice), turning gently towards the mouse;
// - when she thinks, the particles scatter into a swirling storm and gather back into her face;
// - Iron Man style rings and arcs rotating around her;
// - a circular waveform driven by her real voice when she speaks and by the mic when she listens;
// - all rising out of a cone of light from a projector disc.
// Colours follow the voice state, with the floating desktop orb's palette.
export type EntityState = "starting" | "idle" | "follow" | "hearing" | "thinking" | "speaking" | "paused" | "error" | "off";
export type Levels = { speak: number; mic: number };

const LOOK: Record<EntityState, { color: number; bright: number; scatter: number; flow: number }> = {
  starting: { color: 0xffb84d, bright: 0.8, scatter: 0.25, flow: 0.5 },
  idle:     { color: 0x3fe0e8, bright: 0.9, scatter: 0.0, flow: 0.35 },
  follow:   { color: 0x5af0ff, bright: 1.0, scatter: 0.0, flow: 0.5 },
  hearing:  { color: 0x6ff7ff, bright: 1.15, scatter: 0.0, flow: 0.8 },
  thinking: { color: 0xb18cff, bright: 1.05, scatter: 1.0, flow: 1.4 },
  speaking: { color: 0x66f2a8, bright: 1.15, scatter: 0.0, flow: 0.6 },
  paused:   { color: 0x8a96a3, bright: 0.45, scatter: 0.0, flow: 0.1 },
  error:    { color: 0xff5a5a, bright: 1.0, scatter: 0.35, flow: 0.9 },
  off:      { color: 0x7d8792, bright: 0.35, scatter: 0.1, flow: 0.1 },
};

function glowSprite(): THREE.Texture {
  const size = 64, canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0, "rgba(255,255,255,1)");
  g.addColorStop(0.3, "rgba(255,255,255,0.6)");
  g.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  return new THREE.CanvasTexture(canvas);
}

// -- the face, as points -------------------------------------------------------------------------

type Part = "skin" | "eyeL" | "eyeR" | "brow" | "nose" | "upperLip" | "lowerLip";
const HEAD = new THREE.Vector3(1.0, 1.28, 1.02);  // ellipsoid radii

function onHead(x: number, y: number): number {
  // z of the front of the head at (x, y), slightly flattened face
  const k = 1 - (x / HEAD.x) ** 2 - (y / HEAD.y) ** 2;
  return k > 0 ? HEAD.z * Math.sqrt(k) * (1 - 0.08 * Math.max(0, 1 - Math.abs(x) * 2)) : 0;
}

function buildFace() {
  const points: number[] = [], parts: Part[] = [], weight: number[] = [];
  const add = (x: number, y: number, z: number, part: Part, w = 1) => { points.push(x, y, z); parts.push(part); weight.push(w); };
  const rand = (a: number, b: number) => a + Math.random() * (b - a);
  // skin: the whole head, denser in front where the face is
  for (let i = 0; i < 2300; i++) {
    const u = Math.random() * 2 - 1, a = Math.random() * Math.PI * 2, r = Math.sqrt(1 - u * u);
    let x = r * Math.cos(a), y = u, z = r * Math.sin(a);
    if (z < -0.2 && Math.random() < 0.55) z = -z;  // favour the front
    // leave the eyes and mouth open so the features read
    const fx = x * HEAD.x, fy = y * HEAD.y, fz = z * HEAD.z;
    const inEye = fz > 0.6 && Math.hypot(Math.abs(fx) - 0.36, fy - 0.2) < 0.15;
    const inMouth = fz > 0.6 && Math.abs(fx) < 0.3 && Math.abs(fy + 0.5) < 0.09;
    if (inEye || inMouth) continue;
    add(fx, fy, fz, "skin", fz > 0.5 ? 1 : 0.55);
  }
  // eyes: a ring and an iris each
  for (const [side, part] of [[-1, "eyeL"], [1, "eyeR"]] as const) {
    const cx = side * 0.36, cy = 0.2, cz = onHead(cx, cy) + 0.02;
    for (let i = 0; i < 46; i++) {
      const a = (i / 46) * Math.PI * 2;
      add(cx + Math.cos(a) * 0.15, cy + Math.sin(a) * 0.075, cz, part, 1.4);
    }
    for (let i = 0; i < 18; i++) {
      const a = Math.random() * Math.PI * 2, r = Math.random() * 0.045;
      add(cx + Math.cos(a) * r, cy + Math.sin(a) * r, cz + 0.02, part, 2.2);
    }
    for (let i = 0; i < 26; i++) {  // brow
      const t = i / 25, bx = cx + (t - 0.5) * 0.36, by = cy + 0.19 + Math.sin(t * Math.PI) * 0.05;
      add(bx, by, onHead(bx, by) + 0.02, "brow", 1.3);
    }
  }
  for (let i = 0; i < 34; i++) {  // nose: a ridge and a soft base
    const t = i / 33, ny = 0.12 - t * 0.36;
    add(rand(-0.015, 0.015), ny, onHead(0, ny) + 0.05 + t * 0.12, "nose", 1.3);
  }
  for (let i = 0; i < 20; i++) {
    const a = Math.PI * (0.1 + 0.8 * (i / 19)), nx = Math.cos(a) * 0.12, ny = -0.26 - Math.sin(a) * 0.02;
    add(nx, ny, onHead(nx, ny) + 0.12, "nose", 1.2);
  }
  for (let i = 0; i < 54; i++) {  // lips
    const t = i / 53, mx = (t - 0.5) * 0.56, curve = Math.sin(t * Math.PI);
    const up = -0.47 + curve * 0.035, down = -0.52 - curve * 0.035;
    add(mx, up, onHead(mx, up) + 0.03, "upperLip", 1.5);
    add(mx, down, onHead(mx, down) + 0.03, "lowerLip", 1.5);
  }
  return { base: new Float32Array(points), parts, weight };
}

export function HoloEntity({ state, levels }: { state: EntityState; levels: React.MutableRefObject<Levels> }) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<EntityState>(state);
  stateRef.current = state;

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);
    camera.position.set(0, 0.25, 10.5);
    camera.lookAt(0, -0.15, 0);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);
    const sprite = glowSprite();
    const color = new THREE.Color(LOOK.off.color);
    const additive = (opacity: number) => ({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
    const materials: (THREE.Material & { color: THREE.Color })[] = [];
    const track = <M extends THREE.Material & { color: THREE.Color }>(m: M) => { materials.push(m); return m; };

    // -- the face ---------------------------------------------------------------------------
    const head = new THREE.Group();
    head.position.y = 0.15;
    scene.add(head);
    const face = buildFace();
    const count = face.parts.length;
    const positions = new Float32Array(face.base);
    const faceGeometry = new THREE.BufferGeometry();
    faceGeometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const shade = new Float32Array(count * 3);
    face.weight.forEach((w, i) => shade.fill(Math.min(1, 0.45 * w), i * 3, i * 3 + 3));
    faceGeometry.setAttribute("color", new THREE.BufferAttribute(shade, 3));
    const faceMaterial = track(new THREE.PointsMaterial({ ...additive(1), size: 0.055, map: sprite, vertexColors: true }));
    head.add(new THREE.Points(faceGeometry, faceMaterial));
    // per-particle motion: random phase and direction for the living cloud and the storm
    const phase = new Float32Array(count).map(() => Math.random() * Math.PI * 2);
    const drift = new Float32Array(count * 3).map(() => Math.random() * 2 - 1);
    const heartMaterial = track(new THREE.SpriteMaterial({ ...additive(0.25), map: sprite }));
    const heart = new THREE.Sprite(heartMaterial);
    heart.scale.setScalar(3.4);
    head.add(heart);

    // -- rings and arcs (they face the viewer; they don't turn with the head) ---------------
    const rings = new THREE.Group();
    rings.position.y = 0.15;
    scene.add(rings);
    const arc = (radius: number, from: number, to: number, opacity: number, dashed = false) => {
      const pts: THREE.Vector3[] = [];
      for (let i = 0; i <= 96; i++) {
        const a = from + (to - from) * (i / 96);
        pts.push(new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0));
      }
      const geometry = new THREE.BufferGeometry().setFromPoints(pts);
      const material = dashed
        ? track(new THREE.LineDashedMaterial({ ...additive(opacity), dashSize: 0.06, gapSize: 0.08 }))
        : track(new THREE.LineBasicMaterial(additive(opacity)));
      const line = new THREE.Line(geometry, material);
      if (dashed) line.computeLineDistances();
      return { line, material, opacity };
    };
    const ringLayers = [
      { group: new THREE.Group(), speed: 0.12, parts: [arc(2.05, 0, Math.PI * 2, 0.25, true)] },
      { group: new THREE.Group(), speed: -0.3, parts: [arc(2.25, 0.2, 1.6, 0.7), arc(2.25, 2.4, 3.3, 0.7), arc(2.25, 4.0, 5.6, 0.7)] },
      { group: new THREE.Group(), speed: 0.55, parts: [arc(2.45, 0, 0.6, 0.9), arc(2.45, Math.PI, Math.PI + 0.6, 0.9)] },
      { group: new THREE.Group(), speed: -0.08, parts: [arc(2.7, 0, Math.PI * 2, 0.18)] },
    ];
    const tickMaterial = track(new THREE.LineBasicMaterial(additive(0.45)));
    const ticks: number[] = [];
    for (let i = 0; i < 72; i++) {
      const a = (i / 72) * Math.PI * 2, inner = i % 6 === 0 ? 2.58 : 2.63;
      ticks.push(Math.cos(a) * inner, Math.sin(a) * inner, 0, Math.cos(a) * 2.68, Math.sin(a) * 2.68, 0);
    }
    const tickGeometry = new THREE.BufferGeometry();
    tickGeometry.setAttribute("position", new THREE.Float32BufferAttribute(ticks, 3));
    ringLayers[3].group.add(new THREE.LineSegments(tickGeometry, tickMaterial));
    ringLayers.forEach((layer) => { layer.parts.forEach((p) => layer.group.add(p.line)); rings.add(layer.group); });

    // -- the waveform: radial bars around the face ----------------------------------------------
    const bars = 120, waveRadius = 1.78;
    const wavePositions = new Float32Array(bars * 6);
    const waveGeometry = new THREE.BufferGeometry();
    waveGeometry.setAttribute("position", new THREE.BufferAttribute(wavePositions, 3));
    const waveMaterial = track(new THREE.LineBasicMaterial(additive(0.85)));
    rings.add(new THREE.LineSegments(waveGeometry, waveMaterial));
    const bandSeeds = Array.from({ length: bars }, () => Math.random());

    // -- the projector: floor rings and a cone of light --------------------------------------
    const projector = new THREE.Group();
    projector.position.y = -2.65;
    scene.add(projector);
    const discMaterials = [0.5, 0.9, 1.3].map((r, i) => {
      const m = track(new THREE.MeshBasicMaterial({ ...additive(0.45 - i * 0.1), side: THREE.DoubleSide }));
      const disc = new THREE.Mesh(new THREE.RingGeometry(r - 0.025, r, 96), m);
      disc.rotation.x = -Math.PI / 2;
      projector.add(disc);
      return m;
    });
    const beamMaterial = new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
      uniforms: { uColor: { value: color }, uStrength: { value: 0.25 } },
      vertexShader: "varying float vY; void main(){ vY = uv.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }",
      fragmentShader: "uniform vec3 uColor; uniform float uStrength; varying float vY; void main(){ gl_FragColor = vec4(uColor, pow(1.0 - vY, 1.8) * uStrength); }",
    });
    const beam = new THREE.Mesh(new THREE.CylinderGeometry(2.2, 0.45, 3.6, 64, 1, true), beamMaterial);
    beam.position.y = 1.8;
    projector.add(beam);

    const resize = () => {
      const w = mount.clientWidth || 1, h = mount.clientHeight || 1;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(mount);
    resize();

    // the head turns gently towards the mouse
    const look = { x: 0, y: 0 };
    const onMove = (e: PointerEvent) => {
      look.x = (e.clientX / window.innerWidth - 0.5) * 2;
      look.y = (e.clientY / window.innerHeight - 0.5) * 2;
    };
    window.addEventListener("pointermove", onMove);

    let last = performance.now(), t = 0, frame = 0, flicker = 1, blink = 0, nextBlink = 2;
    const shown = { ...LOOK.off, speak: 0, mic: 0 };
    const target = new THREE.Color();

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      t += dt;
      const s = stateRef.current, want = LOOK[s] ?? LOOK.off, k = 1 - Math.exp(-dt / 0.4);
      shown.bright += (want.bright - shown.bright) * k;
      shown.scatter += (want.scatter - shown.scatter) * (1 - Math.exp(-dt / 0.6));
      shown.flow += (want.flow - shown.flow) * k;
      const lv = levels.current;
      shown.speak += ((s === "speaking" ? lv.speak : 0) - shown.speak) * (1 - Math.exp(-dt / 0.06));
      shown.mic += ((s === "hearing" || s === "follow" ? lv.mic : 0) - shown.mic) * (1 - Math.exp(-dt / 0.06));
      color.lerp(target.setHex(want.color), k);
      materials.forEach((m) => m.color.copy(color));

      // blinking, now and then
      nextBlink -= dt;
      if (nextBlink <= 0) { blink = 1; nextBlink = 2.5 + Math.random() * 4; }
      blink = Math.max(0, blink - dt * 7);
      const eyeOpen = 1 - Math.sin(Math.min(1, blink) * Math.PI);
      const mouthOpen = Math.min(1, shown.speak * 1.6);

      for (let i = 0; i < count; i++) {
        const bx = face.base[i * 3], by = face.base[i * 3 + 1], bz = face.base[i * 3 + 2];
        let x = bx, y = by, z = bz;
        const part = face.parts[i];
        if (part === "eyeL" || part === "eyeR") y = 0.2 + (by - 0.2) * eyeOpen;
        else if (part === "lowerLip") y = by - mouthOpen * 0.16 * Math.sin(Math.PI * (0.5 + bx / 0.6));
        else if (part === "upperLip") y = by + mouthOpen * 0.03;
        // the living cloud: every particle flows a little around its place
        const p = phase[i], f = shown.flow;
        x += Math.sin(t * 1.3 + p) * 0.012 * f;
        y += Math.cos(t * 1.1 + p * 1.7) * 0.012 * f;
        z += Math.sin(t * 0.9 + p * 2.3) * 0.012 * f;
        // thinking: scatter into a swirling storm, then gather back
        const sc = shown.scatter;
        if (sc > 0.001) {
          const r = 1 + sc * (0.6 + 1.2 * (0.5 + 0.5 * Math.sin(t * 0.7 + p)));
          const swirl = sc * t * 0.9 * (0.5 + drift[i * 3]);
          const cs = Math.cos(swirl), sn = Math.sin(swirl);
          const sx = x * cs - z * sn, sz = x * sn + z * cs;
          x = sx * r + drift[i * 3 + 1] * sc * 0.25;
          y = y * (1 + sc * 0.35) + drift[i * 3 + 2] * sc * 0.25;
          z = sz * r;
        }
        positions[i * 3] = x; positions[i * 3 + 1] = y; positions[i * 3 + 2] = z;
      }
      faceGeometry.attributes.position.needsUpdate = true;

      // turn towards the mouse, with a slow idle sway
      head.rotation.y += ((look.x * 0.45 + Math.sin(t * 0.35) * 0.12) - head.rotation.y) * (1 - Math.exp(-dt / 0.5));
      head.rotation.x += ((look.y * 0.22 + Math.sin(t * 0.27) * 0.04) - head.rotation.x) * (1 - Math.exp(-dt / 0.5));
      head.position.y = 0.15 + Math.sin(t * 0.8) * 0.06;

      // waveform: her voice while speaking, the mic while listening, a calm hum otherwise
      const energy = Math.max(shown.speak, shown.mic * 1.4);
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * Math.PI * 2;
        const shape = 0.5 + 0.5 * Math.sin(a * 6 + t * 7 + bandSeeds[i] * 3) * Math.sin(a * 3 - t * 4);
        const len = 0.03 + 0.02 * Math.sin(t * 2 + i) * 0.5 + energy * (0.12 + 0.55 * shape * (0.6 + 0.4 * bandSeeds[i]));
        const r0 = waveRadius, r1 = waveRadius + len;
        wavePositions.set([Math.cos(a) * r0, Math.sin(a) * r0, 0, Math.cos(a) * r1, Math.sin(a) * r1, 0], i * 6);
      }
      waveGeometry.attributes.position.needsUpdate = true;

      ringLayers.forEach((layer) => { layer.group.rotation.z += dt * layer.speed * (s === "thinking" ? 3 : 1); });

      flicker += ((Math.random() < 0.012 ? 0.5 : 0.93 + Math.random() * 0.07) - flicker) * 0.5;
      const b = shown.bright * flicker;
      faceMaterial.opacity = Math.min(1, 0.95 * b);
      heartMaterial.opacity = 0.18 * b;
      waveMaterial.opacity = 0.85 * b;
      tickMaterial.opacity = 0.4 * b;
      ringLayers.forEach((layer) => layer.parts.forEach((p) => { p.material.opacity = p.opacity * b; }));
      discMaterials.forEach((m, i) => { m.opacity = (0.45 - i * 0.1) * b * (0.85 + 0.15 * Math.sin(t * 3 + i)); });
      beamMaterial.uniforms.uStrength.value = 0.24 * b;
      projector.rotation.y -= dt * 0.15;
      renderer.render(scene, camera);
    };
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("pointermove", onMove);
      renderer.dispose();
      sprite.dispose();
      scene.traverse((o) => {
        const mesh = o as THREE.Mesh;
        mesh.geometry?.dispose?.();
        const material = mesh.material as THREE.Material | THREE.Material[] | undefined;
        (Array.isArray(material) ? material : material ? [material] : []).forEach((m) => m.dispose());
      });
      renderer.domElement.remove();
    };
  }, [levels]);

  return <div ref={mountRef} className="holo-canvas" aria-hidden="true" />;
}
