import React, { useEffect, useRef } from "react";
import * as THREE from "three";

// IRA as a JARVIS / Ultron style AI core (after OpenUltron's neural orb):
// - a sphere of thousands of drifting light particles that ripples with the mic while listening,
//   folds tighter and spins while thinking, and pulses outward with IRA's real voice when speaking;
// - a bright arc-reactor heart with a small spinning lattice inside;
// - layers of segmented arcs, tick rings and dotted rings turning at different speeds, and two
//   gyroscope rings tilted in 3D around the core;
// - a ring of waveform bars driven by her voice and the mic.
// Colours follow the voice state, with the floating desktop orb's palette.
export type CoreState = "starting" | "idle" | "follow" | "hearing" | "thinking" | "speaking" | "paused" | "error" | "off";
export type Levels = { speak: number; mic: number };

const LOOK: Record<CoreState, { color: number; bright: number; fold: number; spin: number; jitter: number }> = {
  starting: { color: 0xffb84d, bright: 0.85, fold: 0.15, spin: 0.4, jitter: 0.0 },
  idle:     { color: 0x3fe0e8, bright: 0.95, fold: 0.0, spin: 0.15, jitter: 0.0 },
  follow:   { color: 0x5af0ff, bright: 1.0, fold: 0.0, spin: 0.25, jitter: 0.0 },
  hearing:  { color: 0x6ff7ff, bright: 1.15, fold: 0.0, spin: 0.35, jitter: 0.0 },
  thinking: { color: 0xb18cff, bright: 1.1, fold: 1.0, spin: 1.6, jitter: 0.0 },
  speaking: { color: 0x66f2a8, bright: 1.15, fold: 0.0, spin: 0.3, jitter: 0.0 },
  paused:   { color: 0x8a96a3, bright: 0.45, fold: 0.1, spin: 0.05, jitter: 0.0 },
  error:    { color: 0xff5a5a, bright: 1.05, fold: 0.3, spin: 0.6, jitter: 1.0 },
  off:      { color: 0x7d8792, bright: 0.35, fold: 0.2, spin: 0.05, jitter: 0.0 },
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

export function AiCore({ state, levels }: { state: CoreState; levels: React.MutableRefObject<Levels> }) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<CoreState>(state);
  stateRef.current = state;

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);
    camera.position.set(0, 0, 11);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);
    const sprite = glowSprite();
    const color = new THREE.Color(LOOK.off.color);
    const white = new THREE.Color(0xffffff);
    const additive = (opacity: number) => ({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
    const materials: (THREE.Material & { color: THREE.Color })[] = [];
    const track = <M extends THREE.Material & { color: THREE.Color }>(m: M) => { materials.push(m); return m; };

    // -- the particle core ------------------------------------------------------------------
    const core = new THREE.Group();
    scene.add(core);
    const N = 2400, RADIUS = 1.2;
    const dir = new Float32Array(N * 3), shell = new Float32Array(N), seed = new Float32Array(N);
    for (let i = 0; i < N; i++) {
      const u = Math.random() * 2 - 1, a = Math.random() * Math.PI * 2, r = Math.sqrt(1 - u * u);
      dir.set([r * Math.cos(a), u, r * Math.sin(a)], i * 3);
      shell[i] = Math.random() < 0.82 ? 0.92 + Math.random() * 0.16 : 0.35 + Math.random() * 0.55;  // a shell, and some inside
      seed[i] = Math.random() * Math.PI * 2;
    }
    const dust = new Float32Array(N * 3);
    const dustGeometry = new THREE.BufferGeometry();
    dustGeometry.setAttribute("position", new THREE.BufferAttribute(dust, 3));
    const dustShade = new Float32Array(N * 3);
    for (let i = 0; i < N; i++) dustShade.fill(0.7 + Math.random() * 0.3, i * 3, i * 3 + 3);
    dustGeometry.setAttribute("color", new THREE.BufferAttribute(dustShade, 3));
    // a sharp dot texture (not the soft glow) so each particle reads as a crisp point of light
    const dotCanvas = document.createElement("canvas");
    dotCanvas.width = dotCanvas.height = 32;
    const dctx = dotCanvas.getContext("2d")!;
    const dg = dctx.createRadialGradient(16, 16, 0, 16, 16, 16);
    dg.addColorStop(0, "rgba(255,255,255,1)");
    dg.addColorStop(0.35, "rgba(255,255,255,0.95)");
    dg.addColorStop(0.55, "rgba(255,255,255,0.25)");
    dg.addColorStop(1, "rgba(255,255,255,0)");
    dctx.fillStyle = dg;
    dctx.fillRect(0, 0, 32, 32);
    const dotTexture = new THREE.CanvasTexture(dotCanvas);
    const dustMaterial = track(new THREE.PointsMaterial({ ...additive(1), size: 0.16, map: dotTexture, vertexColors: true }));
    core.add(new THREE.Points(dustGeometry, dustMaterial));

    // the arc-reactor heart: a white-hot centre, a coloured glow and a small spinning lattice
    const heartMaterial = new THREE.SpriteMaterial({ color: white, map: sprite, transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending, depthWrite: false });
    const heart = new THREE.Sprite(heartMaterial);
    heart.scale.setScalar(0.55);
    scene.add(heart);
    const glowMaterial = track(new THREE.SpriteMaterial({ ...additive(0.55), map: sprite }));
    const glow = new THREE.Sprite(glowMaterial);
    glow.scale.setScalar(2.2);
    scene.add(glow);
    const haloMaterial = track(new THREE.SpriteMaterial({ ...additive(0.16), map: sprite }));
    const halo = new THREE.Sprite(haloMaterial);
    halo.scale.setScalar(7.5);
    scene.add(halo);
    const latticeMaterial = track(new THREE.MeshBasicMaterial({ ...additive(0.5), wireframe: true }));
    const lattice = new THREE.Mesh(new THREE.IcosahedronGeometry(0.34, 1), latticeMaterial);
    scene.add(lattice);

    // -- rings ------------------------------------------------------------------------------
    const arc = (radius: number, from: number, to: number, opacity: number, width = 1) => {
      const pts: THREE.Vector3[] = [];
      const steps = Math.max(8, Math.round((to - from) * 40));
      for (let i = 0; i <= steps; i++) {
        const a = from + (to - from) * (i / steps);
        pts.push(new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0));
      }
      const material = track(new THREE.LineBasicMaterial(additive(opacity)));
      const group = new THREE.Group();
      // fake thickness: a few lines side by side
      for (let w = 0; w < width; w++) {
        const scale = 1 + (w - (width - 1) / 2) * 0.006;
        const line = new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts.map((p) => p.clone().multiplyScalar(scale))), material);
        group.add(line);
      }
      return { group, material, opacity };
    };
    const segments = (radius: number, count: number, fill: number, opacity: number, width = 1) =>
      Array.from({ length: count }, (_, i) => {
        const a = (i / count) * Math.PI * 2;
        return arc(radius, a, a + (Math.PI * 2 / count) * fill, opacity, width);
      });
    const tickRing = (inner: number, outer: number, count: number, every: number, opacity: number) => {
      const verts: number[] = [];
      for (let i = 0; i < count; i++) {
        const a = (i / count) * Math.PI * 2, r0 = i % every === 0 ? inner - (outer - inner) : inner;
        verts.push(Math.cos(a) * r0, Math.sin(a) * r0, 0, Math.cos(a) * outer, Math.sin(a) * outer, 0);
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.Float32BufferAttribute(verts, 3));
      const material = track(new THREE.LineBasicMaterial(additive(opacity)));
      const group = new THREE.Group();
      group.add(new THREE.LineSegments(geometry, material));
      return { group, material, opacity };
    };
    const dots = (radius: number, count: number, opacity: number) => {
      const verts: number[] = [];
      for (let i = 0; i < count; i++) {
        const a = (i / count) * Math.PI * 2;
        verts.push(Math.cos(a) * radius, Math.sin(a) * radius, 0);
      }
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.Float32BufferAttribute(verts, 3));
      const material = track(new THREE.PointsMaterial({ ...additive(opacity), size: 0.035, map: sprite }));
      const group = new THREE.Group();
      group.add(new THREE.Points(geometry, material));
      return { group, material, opacity };
    };

    const hud = new THREE.Group();
    scene.add(hud);
    type Layer = { parts: { group: THREE.Group; material: THREE.Material & { opacity: number }; opacity: number }[]; speed: number; holder: THREE.Group };
    const layers: Layer[] = [];
    const layer = (speed: number, parts: Layer["parts"]) => {
      const holder = new THREE.Group();
      parts.forEach((p) => holder.add(p.group));
      hud.add(holder);
      layers.push({ parts, speed, holder });
    };
    layer(0.05, [arc(1.72, 0, Math.PI * 2, 0.35)]);
    layer(-0.35, segments(1.86, 6, 0.72, 0.8, 3));
    layer(0.12, [tickRing(2.0, 2.06, 120, 10, 0.5)]);
    layer(0.6, [arc(2.18, 0.3, 1.3, 0.95, 4), arc(2.18, Math.PI + 0.3, Math.PI + 1.3, 0.95, 4)]);
    layer(-0.18, [arc(2.32, 0.0, 2.4, 0.45), arc(2.32, 2.9, 5.6, 0.45)]);
    layer(0.08, [dots(2.46, 90, 0.6)]);
    layer(-0.9, [arc(2.6, 0.0, 0.35, 1.0, 3), arc(2.6, 2.1, 2.3, 1.0, 3), arc(2.6, 4.2, 4.5, 1.0, 3)]);
    layer(0.03, [arc(2.75, 0, Math.PI * 2, 0.18), tickRing(2.75, 2.8, 36, 3, 0.4)]);

    // two gyroscope rings tilted in 3D around the core
    const gyros = [0, 1].map((i) => {
      const g = arc(1.55, 0, Math.PI * 2, 0.45, 2);
      const spark = new THREE.Sprite(track(new THREE.SpriteMaterial({ ...additive(1), map: sprite })));
      spark.scale.setScalar(0.26);
      spark.position.set(1.55, 0, 0);
      g.group.add(spark);
      g.group.rotation.set(i === 0 ? 1.1 : -1.0, i === 0 ? 0.4 : -0.6, 0);
      scene.add(g.group);
      return { ...g, spin: i === 0 ? 0.9 : -0.7 };
    });

    // the waveform: radial bars between the core and the rings
    const bars = 140, waveRadius = 1.42;
    const wavePositions = new Float32Array(bars * 6);
    const waveGeometry = new THREE.BufferGeometry();
    waveGeometry.setAttribute("position", new THREE.BufferAttribute(wavePositions, 3));
    const waveMaterial = track(new THREE.LineBasicMaterial(additive(0.85)));
    hud.add(new THREE.LineSegments(waveGeometry, waveMaterial));
    const bandSeeds = Array.from({ length: bars }, () => Math.random());

    const resize = () => {
      const w = mount.clientWidth || 1, h = mount.clientHeight || 1;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      // keep the whole core and its rings in view in narrow windows
      camera.position.z = w / h < 1 ? 11 / Math.max(0.55, w / h) : 11;
    };
    const observer = new ResizeObserver(resize);
    observer.observe(mount);
    resize();

    // the whole core leans a little towards the mouse, for depth
    const look = { x: 0, y: 0 };
    const onMove = (e: PointerEvent) => {
      look.x = (e.clientX / window.innerWidth - 0.5) * 2;
      look.y = (e.clientY / window.innerHeight - 0.5) * 2;
    };
    window.addEventListener("pointermove", onMove);

    let last = performance.now(), t = 0, frame = 0, flicker = 1, spinAngle = 0;
    const shown = { bright: 0.35, fold: 0.2, spin: 0.05, jitter: 0, speak: 0, mic: 0 };
    const target = new THREE.Color();

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      t += dt;
      const s = stateRef.current, want = LOOK[s] ?? LOOK.off, k = 1 - Math.exp(-dt / 0.4);
      shown.bright += (want.bright - shown.bright) * k;
      shown.fold += (want.fold - shown.fold) * (1 - Math.exp(-dt / 0.5));
      shown.spin += (want.spin - shown.spin) * k;
      shown.jitter += (want.jitter - shown.jitter) * k;
      const lv = levels.current;
      shown.speak += ((s === "speaking" ? lv.speak : 0) - shown.speak) * (1 - Math.exp(-dt / 0.06));
      shown.mic += ((s === "hearing" || s === "follow" ? lv.mic : 0) - shown.mic) * (1 - Math.exp(-dt / 0.06));
      color.lerp(target.setHex(want.color), k);
      materials.forEach((m) => m.color.copy(color));

      // the particle core: drift, ripple with the mic, pulse with her voice, fold when thinking
      spinAngle += dt * shown.spin;
      const fold = shown.fold, voice = shown.speak, mic = shown.mic;
      const pulse = 1 + voice * 0.22 + Math.sin(t * 1.6) * 0.015;
      for (let i = 0; i < N; i++) {
        const x = dir[i * 3], y = dir[i * 3 + 1], z = dir[i * 3 + 2], p = seed[i];
        // slow flowing drift over the surface
        const flow = 0.06 * Math.sin(t * 0.7 + p + y * 3) + 0.04 * Math.sin(t * 1.1 + x * 4 + p);
        // ripples: rings of waves travelling over the sphere with the mic and her voice
        const ripple = Math.sin(y * 9 - t * 9 + p * 0.3) * (mic * 0.14 + voice * 0.1);
        // thinking folds the cloud tighter into twisted bands
        const band = fold * 0.3 * Math.sin(x * 5 + t * 2) * Math.sin(z * 5 - t * 1.6);
        const jit = shown.jitter * 0.05 * (Math.random() - 0.5);
        let r = RADIUS * shell[i] * pulse * (1 - fold * 0.32) * (1 + flow * 0.4 + ripple + band) + jit;
        // a twist while thinking: rotate around the vertical axis by height
        const tw = fold * y * 1.6 + spinAngle * (shell[i] > 0.9 ? 1 : 1.6);
        const cs = Math.cos(tw), sn = Math.sin(tw);
        dust[i * 3] = (x * cs - z * sn) * r;
        dust[i * 3 + 1] = y * r;
        dust[i * 3 + 2] = (x * sn + z * cs) * r;
      }
      dustGeometry.attributes.position.needsUpdate = true;

      // the heart
      const beat = 1 + voice * 0.6 + mic * 0.3 + 0.05 * Math.sin(t * (s === "thinking" ? 8 : 2.2));
      heart.scale.setScalar(0.45 * beat);
      glow.scale.setScalar(2.0 * beat * (1 - fold * 0.25));
      lattice.rotation.x += dt * (0.6 + fold * 2.5);
      lattice.rotation.y += dt * (0.9 + fold * 3);
      lattice.scale.setScalar(1 + voice * 0.4);

      // waveform
      const energy = Math.max(voice, mic * 1.4);
      for (let i = 0; i < bars; i++) {
        const a = (i / bars) * Math.PI * 2;
        const shape = 0.5 + 0.5 * Math.sin(a * 7 + t * 7 + bandSeeds[i] * 3) * Math.sin(a * 3 - t * 4);
        const len = 0.025 + energy * (0.1 + 0.5 * shape * (0.6 + 0.4 * bandSeeds[i]));
        wavePositions.set([Math.cos(a) * waveRadius, Math.sin(a) * waveRadius, 0,
                           Math.cos(a) * (waveRadius + len), Math.sin(a) * (waveRadius + len), 0], i * 6);
      }
      waveGeometry.attributes.position.needsUpdate = true;

      // rings turn; much faster while thinking
      const hurry = s === "thinking" ? 3.5 : s === "hearing" ? 1.6 : 1;
      layers.forEach((l) => { l.holder.rotation.z += dt * l.speed * hurry; });
      gyros.forEach((g) => { g.group.rotateZ(dt * g.spin * (0.6 + fold * 2 + energy)); });

      // lean towards the mouse, and breathe
      hud.rotation.y += (look.x * 0.18 - hud.rotation.y) * (1 - Math.exp(-dt / 0.6));
      hud.rotation.x += (look.y * 0.12 - hud.rotation.x) * (1 - Math.exp(-dt / 0.6));
      core.rotation.x = hud.rotation.x * 0.5;
      scene.position.y = Math.sin(t * 0.8) * 0.04;

      // projected-light flicker
      flicker += ((Math.random() < 0.012 ? 0.55 : 0.93 + Math.random() * 0.07) - flicker) * 0.5;
      const b = shown.bright * flicker;
      dustMaterial.opacity = Math.min(1, 1.0 * b);
      heartMaterial.opacity = Math.min(1, 0.85 * b);
      glowMaterial.opacity = 0.32 * b;   // a softer glow, so the particles aren't washed out
      haloMaterial.opacity = 0.09 * b;
      latticeMaterial.opacity = 0.45 * b;
      waveMaterial.opacity = 0.85 * b;
      layers.forEach((l) => l.parts.forEach((p) => { p.material.opacity = p.opacity * b; }));
      gyros.forEach((g) => { g.material.opacity = g.opacity * b; });
      renderer.render(scene, camera);
    };
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("pointermove", onMove);
      renderer.dispose();
      sprite.dispose();
      dotTexture.dispose();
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
