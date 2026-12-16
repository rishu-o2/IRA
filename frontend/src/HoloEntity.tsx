import React, { useEffect, useRef } from "react";
import * as THREE from "three";
import { buildFace, buildHair, type Part } from "./HoloFace";

// IRA as a holographic being, made of light:
// - a sculpted female face formed by a living cloud of particles (almond eyes that blink and look
//   around, lashes, brows, nose, full lips and a jaw that open with IRA's real voice) and flowing
//   hair made of light strands; she looks around on her own, nods while speaking and turns towards
//   the mouse;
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

export function HoloEntity({ state, levels }: { state: EntityState; levels: React.MutableRefObject<Levels> }) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<EntityState>(state);
  stateRef.current = state;

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(30, 1, 0.1, 100);
    camera.position.set(0, 0.1, 10.6);
    camera.lookAt(0, -0.2, 0);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);
    const sprite = glowSprite();
    const color = new THREE.Color(LOOK.off.color);
    const additive = (opacity: number) => ({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false });
    const materials: (THREE.Material & { color: THREE.Color })[] = [];
    const track = <M extends THREE.Material & { color: THREE.Color }>(m: M) => { materials.push(m); return m; };

    // -- the face ---------------------------------------------------------------------------
    const HEAD_SCALE = 1.22;
    const head = new THREE.Group();
    head.position.y = 0.12;
    head.scale.setScalar(HEAD_SCALE);
    scene.add(head);
    const face = buildFace();
    const count = face.parts.length;
    const positions = new Float32Array(face.base);
    const faceGeometry = new THREE.BufferGeometry();
    faceGeometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    const shade = new Float32Array(count * 3);
    const baseShade = new Float32Array(count).map((_, i) => Math.min(1, 0.55 * face.weight[i]));
    baseShade.forEach((w, i) => shade.fill(w, i * 3, i * 3 + 3));
    const shadeAttr = new THREE.BufferAttribute(shade, 3);
    faceGeometry.setAttribute("color", shadeAttr);
    const faceMaterial = track(new THREE.PointsMaterial({ ...additive(1), size: 0.04, map: sprite, vertexColors: true }));
    head.add(new THREE.Points(faceGeometry, faceMaterial));
    const isEye = (p: Part) => p === "irisL" || p === "irisR";
    const eyeSide = (p: Part) => (p.endsWith("L") ? -1 : 1);

    // hair: strands of light, drawn as flowing particles with a faint line through each
    const hairStrands = buildHair();
    const perStrand = hairStrands[0].length / 3;
    const hairBase = new Float32Array(hairStrands.length * perStrand * 3);
    hairStrands.forEach((strand, i) => hairBase.set(strand, i * perStrand * 3));
    const hairPositions = new Float32Array(hairBase);
    const hairGeometry = new THREE.BufferGeometry();
    hairGeometry.setAttribute("position", new THREE.BufferAttribute(hairPositions, 3));
    const hairShade = new Float32Array(hairPositions.length);
    for (let i = 0; i < hairStrands.length * perStrand; i++) {
      const tt = (i % perStrand) / (perStrand - 1);
      hairShade.fill(0.42 * (1 - tt * 0.6) * (0.55 + 0.45 * Math.random()), i * 3, i * 3 + 3);  // fading towards the ends
    }
    hairGeometry.setAttribute("color", new THREE.BufferAttribute(hairShade, 3));
    const hairMaterial = track(new THREE.PointsMaterial({ ...additive(0.9), size: 0.026, map: sprite, vertexColors: true }));
    head.add(new THREE.Points(hairGeometry, hairMaterial));
    const hairLineMaterial = track(new THREE.LineBasicMaterial(additive(0.12)));
    const hairLines = hairStrands.map((_, i) => {
      const geometry = new THREE.BufferGeometry();
      geometry.setAttribute("position", new THREE.BufferAttribute(hairPositions.subarray(i * perStrand * 3, (i + 1) * perStrand * 3), 3));
      head.add(new THREE.Line(geometry, hairLineMaterial));
      return geometry;
    });
    const hairPhase = hairStrands.map((_, i) => i * 0.37 + Math.random());
    // per-particle motion: random phase and direction for the living cloud and the storm
    const phase = new Float32Array(count).map(() => Math.random() * Math.PI * 2);
    const drift = new Float32Array(count * 3).map(() => Math.random() * 2 - 1);
    const heartMaterial = track(new THREE.SpriteMaterial({ ...additive(0.25), map: sprite }));
    const heart = new THREE.Sprite(heartMaterial);
    heart.scale.setScalar(3.0);
    head.add(heart);

    // -- rings and arcs (they face the viewer; they don't turn with the head) ---------------
    const rings = new THREE.Group();
    rings.position.y = 0.12;
    rings.scale.setScalar(1.12);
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
    const bars = 120, waveRadius = 2.0;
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
    const look = { x: 0, y: 0, at: -100 };
    const onMove = (e: PointerEvent) => {
      look.x = (e.clientX / window.innerWidth - 0.5) * 2;
      look.y = (e.clientY / window.innerHeight - 0.5) * 2;
      look.at = performance.now() / 1000;
    };
    // where she looks on her own: a new spot every few seconds, sometimes far enough to show her profile
    const gaze = { yaw: 0, pitch: 0, next: 1.5 };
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
      const mouthOpen = Math.min(1, shown.speak * 1.5);
      // her eyes lead the head: irises shift towards where she is about to look
      const irisX = Math.max(-1, Math.min(1, (gaze.yaw - head.rotation.y) * 2.5 + head.rotation.y * 0.6)) * 0.022;
      const irisY = Math.max(-1, Math.min(1, gaze.pitch * -3)) * 0.012;

      for (let i = 0; i < count; i++) {
        const bx = face.base[i * 3], by = face.base[i * 3 + 1], bz = face.base[i * 3 + 2];
        let x = bx, y = by, z = bz;
        const part = face.parts[i];
        if (part === "lidUpL" || part === "lidUpR" || part === "lashL" || part === "lashR") {
          y = by - (by - 0.185) * (1 - eyeOpen) * 1.05;        // the upper lid comes down to blink
        } else if (isEye(part)) {
          x = bx + irisX; y = by + irisY;
          shade.fill(baseShade[i] * eyeOpen, i * 3, i * 3 + 3);   // hidden while the eye is shut
        } else if (by < -0.5 && bz > 0.2 && part !== "back") {
          y = by - mouthOpen * 0.085 * Math.min(1, (-0.5 - by) * 6 + 0.35);  // the jaw drops as she speaks
        } else if (part === "lipUp") {
          y = by + mouthOpen * 0.012;
        }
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
      shadeAttr.needsUpdate = true;

      // hair sways more towards the ends; in a thinking storm it streams out
      for (let strand = 0; strand < hairStrands.length; strand++) {
        const hp = hairPhase[strand];
        for (let s2 = 0; s2 < perStrand; s2++) {
          const j = (strand * perStrand + s2) * 3, tt = s2 / (perStrand - 1), sway = tt * tt;
          const wave = Math.sin(t * 0.9 + hp + tt * 2.5) * 0.06 * sway * (0.5 + shown.flow);
          const storm = shown.scatter * sway * 0.6;
          hairPositions[j] = hairBase[j] * (1 + storm) + wave;
          hairPositions[j + 1] = hairBase[j + 1] + Math.cos(t * 0.7 + hp) * 0.02 * sway;
          hairPositions[j + 2] = hairBase[j + 2] + wave * 0.6 - storm * 0.3;
        }
      }
      hairGeometry.attributes.position.needsUpdate = true;
      hairLines.forEach((g) => { g.attributes.position.needsUpdate = true; });

      // where to look: the mouse when it moved in the last few seconds, else her own choice
      gaze.next -= dt;
      if (gaze.next <= 0) {
        const profile = Math.random() < 0.25;   // now and then turn far enough to show her profile
        gaze.yaw = (Math.random() * 2 - 1) * (profile ? 0.95 : 0.4);
        gaze.pitch = (Math.random() * 2 - 1) * 0.12;
        gaze.next = profile ? 2 + Math.random() * 1.5 : 2.5 + Math.random() * 3.5;
        if (s === "speaking" || s === "hearing") { gaze.yaw *= 0.35; }   // she faces you while you talk
      }
      const mouseFresh = now / 1000 - look.at < 3;
      const wantYaw = mouseFresh ? look.x * 0.5 : gaze.yaw;
      const wantPitch = (mouseFresh ? look.y * 0.2 : gaze.pitch) + Math.sin(t * 5.2) * 0.045 * shown.speak;  // nods while speaking
      head.rotation.y += (wantYaw - head.rotation.y) * (1 - Math.exp(-dt / 0.7));
      head.rotation.x += (wantPitch - head.rotation.x) * (1 - Math.exp(-dt / 0.35));
      head.rotation.z = Math.sin(t * 0.4) * 0.025 - head.rotation.y * 0.05;  // a slight, natural tilt
      head.position.y = 0.12 + Math.sin(t * 0.8) * 0.05;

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
