import React, { useEffect, useRef } from "react";
import * as THREE from "three";

// IRA as a hologram: a 3D projection rising out of a light beam from a projector disc.
// A rippling wireframe sphere with glowing vertices and a bright heart, tilted orbit rings with
// light travelling along them, and a scan line sweeping through it. Colour and motion follow the
// voice state, with the same palette as the floating desktop orb (electron/orb.html).
export type HoloState = "starting" | "idle" | "follow" | "hearing" | "thinking" | "speaking" | "paused" | "error" | "off";

const LOOK: Record<HoloState, { color: number; energy: number; spin: number; wobble: number; bright: number }> = {
  starting: { color: 0xffb84d, energy: 0.35, spin: 0.25, wobble: 0.04, bright: 0.8 },
  idle:     { color: 0x3fe0e8, energy: 0.25, spin: 0.18, wobble: 0.03, bright: 0.85 },
  follow:   { color: 0x5af0ff, energy: 0.45, spin: 0.25, wobble: 0.05, bright: 0.95 },
  hearing:  { color: 0x6ff7ff, energy: 1.0,  spin: 0.45, wobble: 0.10, bright: 1.15 },
  thinking: { color: 0xb18cff, energy: 0.7,  spin: 1.20, wobble: 0.06, bright: 1.05 },
  speaking: { color: 0x66f2a8, energy: 0.9,  spin: 0.35, wobble: 0.16, bright: 1.15 },
  paused:   { color: 0x8a96a3, energy: 0.1,  spin: 0.06, wobble: 0.01, bright: 0.45 },
  error:    { color: 0xff5a5a, energy: 0.8,  spin: 0.30, wobble: 0.08, bright: 1.0 },
  off:      { color: 0x7d8792, energy: 0.05, spin: 0.05, wobble: 0.01, bright: 0.35 },
};

function glowSprite(): THREE.Texture {
  const size = 128, canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0, "rgba(255,255,255,1)");
  g.addColorStop(0.25, "rgba(255,255,255,0.55)");
  g.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  return new THREE.CanvasTexture(canvas);
}

const additive = (color: THREE.Color, opacity: number) => ({
  color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthWrite: false,
});

export function HoloCore({ state }: { state: HoloState }) {
  const mountRef = useRef<HTMLDivElement | null>(null);
  const stateRef = useRef<HoloState>(state);
  stateRef.current = state;

  useEffect(() => {
    const mount = mountRef.current;
    if (!mount) return;
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(32, 1, 0.1, 100);
    camera.position.set(0, 0.45, 10.2);
    camera.lookAt(0, -0.2, 0);
    const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    mount.appendChild(renderer.domElement);

    const color = new THREE.Color(LOOK.off.color);
    const sprite = glowSprite();
    const holo = new THREE.Group();
    scene.add(holo);

    // The sphere: wireframe that ripples, with a dot at every vertex.
    const sphereGeometry = new THREE.IcosahedronGeometry(1.35, 4);
    const base = (sphereGeometry.attributes.position.array as Float32Array).slice();
    const wireMaterial = new THREE.MeshBasicMaterial({ ...additive(color, 0.22), wireframe: true });
    holo.add(new THREE.Mesh(sphereGeometry, wireMaterial));
    const dotMaterial = new THREE.PointsMaterial({ ...additive(color, 0.9), size: 0.075, map: sprite, sizeAttenuation: true });
    holo.add(new THREE.Points(sphereGeometry, dotMaterial));

    // Its bright heart, and a soft halo around everything.
    const heartMaterial = new THREE.SpriteMaterial({ ...additive(color, 0.9), map: sprite });
    const heart = new THREE.Sprite(heartMaterial);
    heart.scale.setScalar(1.4);
    holo.add(heart);
    const haloMaterial = new THREE.SpriteMaterial({ ...additive(color, 0.25), map: sprite });
    const halo = new THREE.Sprite(haloMaterial);
    halo.scale.setScalar(6.5);
    holo.add(halo);

    // Orbit rings, each tilted differently, with a light travelling along it.
    const orbits = [
      { radius: 2.0, tilt: [1.2, 0.0, 0.25], speed: 0.9 },
      { radius: 2.3, tilt: [1.45, 0.6, -0.2], speed: -0.6 },
      { radius: 2.6, tilt: [1.7, -0.5, 0.1], speed: 0.4 },
    ].map(({ radius, tilt, speed }) => {
      const group = new THREE.Group();
      group.rotation.set(tilt[0], tilt[1], tilt[2]);
      const ringMaterial = new THREE.LineBasicMaterial(additive(color, 0.35));
      const points = Array.from({ length: 161 }, (_, i) => {
        const a = (i / 160) * Math.PI * 2;
        return new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0);
      });
      group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(points), ringMaterial));
      const spark = new THREE.Sprite(new THREE.SpriteMaterial({ ...additive(color, 1), map: sprite }));
      spark.scale.setScalar(0.32);
      group.add(spark);
      holo.add(group);
      return { group, ringMaterial, spark, radius, speed, angle: Math.random() * Math.PI * 2 };
    });

    // A scan line sweeping up and down through the projection.
    const scanMaterial = new THREE.MeshBasicMaterial({ ...additive(color, 0.18), side: THREE.DoubleSide });
    const scan = new THREE.Mesh(new THREE.RingGeometry(1.2, 1.55, 96), scanMaterial);
    scan.rotation.x = Math.PI / 2;
    holo.add(scan);

    // The projector: rings on the floor and a cone of light rising into the hologram.
    const floorY = -2.45;
    const projector = new THREE.Group();
    projector.position.y = floorY;
    scene.add(projector);
    const discMaterials = [0.55, 0.95, 1.35].map((r, i) => {
      const m = new THREE.MeshBasicMaterial({ ...additive(color, 0.5 - i * 0.12), side: THREE.DoubleSide });
      const disc = new THREE.Mesh(new THREE.RingGeometry(r - 0.025, r, 96), m);
      disc.rotation.x = -Math.PI / 2;
      projector.add(disc);
      return m;
    });
    const beamMaterial = new THREE.ShaderMaterial({
      transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, side: THREE.DoubleSide,
      uniforms: { uColor: { value: color.clone() }, uStrength: { value: 0.35 } },
      vertexShader: "varying float vY; void main(){ vY = uv.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.0); }",
      fragmentShader: "uniform vec3 uColor; uniform float uStrength; varying float vY; void main(){ float a = pow(1.0 - vY, 1.6) * uStrength; gl_FragColor = vec4(uColor, a); }",
    });
    const beam = new THREE.Mesh(new THREE.CylinderGeometry(2.1, 0.5, 4.2, 64, 1, true), beamMaterial);
    beam.position.y = 2.1;
    beamMaterial.uniforms.uColor.value = color;
    projector.add(beam);

    // Drifting motes of light inside the beam.
    const motes = new THREE.BufferGeometry();
    const moteCount = 90, motePositions = new Float32Array(moteCount * 3), moteSpeed = new Float32Array(moteCount);
    for (let i = 0; i < moteCount; i++) {
      const y = Math.random() * 4.2, r = (0.5 + (y / 4.2) * 1.6) * Math.sqrt(Math.random()), a = Math.random() * Math.PI * 2;
      motePositions.set([Math.cos(a) * r, y, Math.sin(a) * r], i * 3);
      moteSpeed[i] = 0.2 + Math.random() * 0.5;
    }
    motes.setAttribute("position", new THREE.BufferAttribute(motePositions, 3));
    const moteMaterial = new THREE.PointsMaterial({ ...additive(color, 0.7), size: 0.06, map: sprite });
    projector.add(new THREE.Points(motes, moteMaterial));

    const resize = () => {
      const w = mount.clientWidth || 1, h = mount.clientHeight || 1;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    };
    const observer = new ResizeObserver(resize);
    observer.observe(mount);
    resize();

    let shown = { ...LOOK.off }, last = performance.now(), t = 0, frame = 0, flicker = 1;
    const target = new THREE.Color();
    const positions = sphereGeometry.attributes.position as THREE.BufferAttribute;

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      t += dt;
      const want = LOOK[stateRef.current] ?? LOOK.off;
      const k = 1 - Math.exp(-dt / 0.35);  // glide between states
      shown = { color: 0, energy: shown.energy + (want.energy - shown.energy) * k, spin: shown.spin + (want.spin - shown.spin) * k,
                wobble: shown.wobble + (want.wobble - shown.wobble) * k, bright: shown.bright + (want.bright - shown.bright) * k };
      color.lerp(target.setHex(want.color), k);
      // Materials copy a colour when made, so give every part the current one.
      scene.traverse((o) => {
        const material = (o as THREE.Mesh).material as THREE.Material & { color?: THREE.Color } | undefined;
        if (material && material.color) material.color.copy(color);
      });

      // Ripple the sphere: layered waves, stronger while IRA listens or speaks.
      const talk = stateRef.current === "speaking" ? 0.6 + 0.4 * Math.sin(t * 9) * Math.sin(t * 3.7) : 1;
      for (let i = 0; i < positions.count; i++) {
        const x = base[i * 3], y = base[i * 3 + 1], z = base[i * 3 + 2];
        const wave = Math.sin(x * 2.6 + t * 2.1) * Math.cos(y * 2.2 - t * 1.7) * Math.sin(z * 2.4 + t * 1.3);
        const s = 1 + wave * shown.wobble * talk;
        positions.setXYZ(i, x * s, y * s, z * s);
      }
      positions.needsUpdate = true;

      // Hologram flicker: tiny random brightness drops, rarely a deeper one.
      flicker += ((Math.random() < 0.015 ? 0.55 : 0.92 + Math.random() * 0.08) - flicker) * 0.5;
      const b = shown.bright * flicker;
      wireMaterial.opacity = 0.42 * b;
      dotMaterial.opacity = 1.0 * b;
      heartMaterial.opacity = (0.45 + 0.35 * shown.energy) * b;
      heart.scale.setScalar(1.1 + 0.35 * shown.energy + 0.12 * Math.sin(t * (stateRef.current === "speaking" ? 11 : 2.5)));
      haloMaterial.opacity = 0.22 * b;
      scanMaterial.opacity = 0.16 * b;
      beamMaterial.uniforms.uStrength.value = 0.32 * b;
      moteMaterial.opacity = 0.6 * b;
      discMaterials.forEach((m, i) => { m.opacity = (0.5 - i * 0.12) * b * (0.85 + 0.15 * Math.sin(t * 3 + i)); });

      holo.rotation.y += dt * shown.spin;
      holo.position.y = 0.12 * Math.sin(t * 0.9);  // floats gently
      orbits.forEach((o) => {
        o.angle += dt * o.speed * (0.6 + shown.energy * 1.6) * (stateRef.current === "thinking" ? 2.5 : 1);
        o.spark.position.set(Math.cos(o.angle) * o.radius, Math.sin(o.angle) * o.radius, 0);
        o.ringMaterial.opacity = 0.55 * b;
        (o.spark.material as THREE.SpriteMaterial).opacity = b;
      });
      scan.position.y = Math.sin(t * 0.8) * 1.3;
      const scanR = Math.sqrt(Math.max(0, 1.35 * 1.35 - scan.position.y * scan.position.y)) / 1.4 + 0.05;
      scan.scale.setScalar(scanR);
      for (let i = 0; i < moteCount; i++) {
        let y = motePositions[i * 3 + 1] + dt * moteSpeed[i] * (0.5 + shown.energy);
        if (y > 4.2) y = 0;
        motePositions[i * 3 + 1] = y;
      }
      motes.attributes.position.needsUpdate = true;
      projector.rotation.y -= dt * 0.15;
      renderer.render(scene, camera);
    };
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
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
  }, []);

  return <div ref={mountRef} className="holo-canvas" aria-hidden="true" />;
}
