import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { ShaderPass } from "three/addons/postprocessing/ShaderPass.js";
const HOME_POSITION = new THREE.Vector3(0, 0.5, 5.5);
const MIN_DISTANCE = 0.6;
const MAX_DISTANCE = 40;
function createOrbScene(container, options = {}) {
  const transparent = !!options.transparent;
  const width = Math.max(1, container.clientWidth);
  const height = Math.max(1, container.clientHeight);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(55, width / height, 0.1, 500);
  camera.position.copy(HOME_POSITION);
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: transparent });
  renderer.setClearColor(0x000000, transparent ? 0 : 1);
  renderer.setSize(width, height);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = transparent ? 0.56 : 0.78;
  container.appendChild(renderer.domElement);
  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(
    new THREE.Vector2(width, height),
    transparent ? 0.42 : 1.35,
    // strength
    transparent ? 0.22 : 0.35,
    // radius
    transparent ? 0.48 : 0.22
    // threshold
  );
  composer.addPass(bloom);
  const chromaticShader = {
    uniforms: {
      tDiffuse: { value: null },
      uTime: { value: 0 },
      uIntensity: { value: transparent ? 1.8e-3 : 3e-3 },
      uTransparent: { value: transparent ? 1 : 0 }
    },
    vertexShader: `
      varying vec2 vUv;
      void main() {
        vUv = uv;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
      }
    `,
    fragmentShader: `
      uniform sampler2D tDiffuse;
      uniform float uTime;
      uniform float uIntensity;
      uniform float uTransparent;
      varying vec2 vUv;
      void main() {
        vec2 dir = vUv - vec2(0.5);
        float d = length(dir);
        float offset = uIntensity * d;
        // Slight flicker
        float flicker = 1.0 + 0.012 * sin(uTime * 30.0) * sin(uTime * 7.3);
        vec4 cr = texture2D(tDiffuse, vUv + dir * offset);
        vec4 cg = texture2D(tDiffuse, vUv);
        vec4 cb = texture2D(tDiffuse, vUv - dir * offset * 0.5);
        gl_FragColor = vec4(cr.r, cg.g * 1.05, cb.b * 0.6,
          mix(1.0, cg.a, uTransparent)) * flicker;
        // Apple Intelligence Pearl / Cyan / Soft Indigo aura
        gl_FragColor.rgb = mix(gl_FragColor.rgb, gl_FragColor.rgb * vec3(0.88, 0.96, 1.20), 0.34);
      }
    `
  };
  const chromaticPass = new ShaderPass(chromaticShader);
  composer.addPass(chromaticPass);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.04;
  controls.minDistance = MIN_DISTANCE;
  controls.maxDistance = MAX_DISTANCE;
  controls.zoomSpeed = 1.4;
  controls.enablePan = false;
  const C_BRIGHT = 0x7dd3fc;
  const C_MID = 0x818cf8;
  const C_DIM = 0x4338ca;
  const C_FAINT = 0x1e293b;
  const C_HOT = 0xf0f9ff;
  // JARVIS state colors
  const C_LISTEN = 0x06b6d4;   // cyan
  const C_SPEAK  = 0xfbbf24;   // amber
  const C_THINK  = 0x8b5cf6;   // indigo
  const C_SLEEP  = 0x64748b;   // slate
  const C_MUTE   = 0x94a3b8;   // muted gray
  let currentColor = C_BRIGHT;
  let targetColor = C_BRIGHT;
  const orbGroup = new THREE.Group();
  scene.add(orbGroup);
  function lineMat(color, opacity = 1) {
    return new THREE.LineBasicMaterial({
      color,
      transparent: true,
      opacity,
      blending: THREE.AdditiveBlending,
      depthWrite: false
    });
  }
  function latRing(radius, lat, segs = 120) {
    const r = radius * Math.cos(lat);
    const y = radius * Math.sin(lat);
    const pts = [];
    for (let i = 0; i <= segs; i++) {
      const a = i / segs * Math.PI * 2;
      pts.push(new THREE.Vector3(r * Math.cos(a), y, r * Math.sin(a)));
    }
    return new THREE.BufferGeometry().setFromPoints(pts);
  }
  function meridian(radius, lon, segs = 120) {
    const pts = [];
    for (let i = 0; i <= segs; i++) {
      const lat = i / segs * Math.PI - Math.PI / 2;
      pts.push(
        new THREE.Vector3(
          radius * Math.cos(lat) * Math.cos(lon),
          radius * Math.sin(lat),
          radius * Math.cos(lat) * Math.sin(lon)
        )
      );
    }
    return new THREE.BufferGeometry().setFromPoints(pts);
  }
  const outerShell = new THREE.Group();
  const R1 = 2;
  for (let i = -15; i <= 15; i++) {
    const lat = i / 15 * (Math.PI / 2) * 0.95;
    const opacity = i % 3 === 0 ? 0.5 : 0.12;
    const color = i % 3 === 0 ? C_MID : C_FAINT;
    outerShell.add(new THREE.Line(latRing(R1, lat), lineMat(color, opacity)));
  }
  for (let i = 0; i < 24; i++) {
    const lon = i / 24 * Math.PI * 2;
    const isMajor = i % 6 === 0;
    outerShell.add(
      new THREE.Line(
        meridian(R1, lon),
        lineMat(isMajor ? C_MID : C_FAINT, isMajor ? 0.6 : 0.1)
      )
    );
  }
  const CROSS_LINES = 18;
  const CROSS_SPREAD = 0.25;
  for (let i = 0; i < 4; i++) {
    const lon = i / 4 * Math.PI * 2;
    for (let j = 0; j < CROSS_LINES; j++) {
      const t = j / (CROSS_LINES - 1) * 2 - 1;
      const offset = t * CROSS_SPREAD / 2;
      const falloff = 1 - Math.abs(t) * 0.7;
      const opacity = 0.85 * falloff;
      const color = Math.abs(t) < 0.3 ? C_BRIGHT : C_MID;
      outerShell.add(
        new THREE.Line(meridian(R1, lon + offset, 200), lineMat(color, opacity))
      );
    }
  }
  const EQ_LINES = 20;
  const EQ_SPREAD = 0.35;
  for (let j = 0; j < EQ_LINES; j++) {
    const t = j / (EQ_LINES - 1) * 2 - 1;
    const offset = t * EQ_SPREAD / 2;
    const falloff = 1 - Math.abs(t) * 0.65;
    const opacity = 0.8 * falloff;
    const color = Math.abs(t) < 0.3 ? C_BRIGHT : C_MID;
    outerShell.add(
      new THREE.Line(latRing(R1, offset, 200), lineMat(color, opacity))
    );
  }
  orbGroup.add(outerShell);
  const panelGroup = new THREE.Group();
  function createSpherePanel(latCenter, lonCenter, latSpan, lonSpan, radius, divisions = 4) {
    const group = new THREE.Group();
    const mat = lineMat(C_DIM, 0.25);
    for (let i = 0; i <= divisions; i++) {
      const lat = latCenter - latSpan / 2 + i / divisions * latSpan;
      const pts = [];
      for (let j = 0; j <= divisions * 4; j++) {
        const lon = lonCenter - lonSpan / 2 + j / (divisions * 4) * lonSpan;
        pts.push(
          new THREE.Vector3(
            radius * Math.cos(lat) * Math.cos(lon),
            radius * Math.sin(lat),
            radius * Math.cos(lat) * Math.sin(lon)
          )
        );
      }
      group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
    }
    for (let j = 0; j <= divisions; j++) {
      const lon = lonCenter - lonSpan / 2 + j / divisions * lonSpan;
      const pts = [];
      for (let i = 0; i <= divisions * 4; i++) {
        const lat = latCenter - latSpan / 2 + i / (divisions * 4) * latSpan;
        pts.push(
          new THREE.Vector3(
            radius * Math.cos(lat) * Math.cos(lon),
            radius * Math.sin(lat),
            radius * Math.cos(lat) * Math.sin(lon)
          )
        );
      }
      group.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), mat));
    }
    return group;
  }
  for (let i = 0; i < 30; i++) {
    const lat = (Math.random() - 0.5) * Math.PI * 0.8;
    const lon = Math.random() * Math.PI * 2;
    const size = 0.15 + Math.random() * 0.25;
    const panel = createSpherePanel(
      lat,
      lon,
      size,
      size,
      R1 + 0.01,
      3 + Math.floor(Math.random() * 3)
    );
    panelGroup.add(panel);
  }
  orbGroup.add(panelGroup);
  const shell2 = new THREE.Group();
  const R2 = 2.12;
  for (let i = 0; i < 16; i++) {
    const lat = (Math.random() - 0.5) * Math.PI * 0.85;
    const startLon = Math.random() * Math.PI * 2;
    const arcLen = 0.3 + Math.random() * 1.2;
    const pts = [];
    const segs = 60;
    const r = R2 * Math.cos(lat);
    const y = R2 * Math.sin(lat);
    for (let j = 0; j <= segs; j++) {
      const a = startLon + j / segs * arcLen;
      pts.push(new THREE.Vector3(r * Math.cos(a), y, r * Math.sin(a)));
    }
    shell2.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_MID, 0.2 + Math.random() * 0.3)
      )
    );
  }
  for (let i = 0; i < 12; i++) {
    const lon = Math.random() * Math.PI * 2;
    const startLat = (Math.random() - 0.5) * Math.PI * 0.8;
    const arcLen = 0.3 + Math.random() * 0.8;
    const pts = [];
    const segs = 40;
    for (let j = 0; j <= segs; j++) {
      const lat = startLat + j / segs * arcLen;
      pts.push(
        new THREE.Vector3(
          R2 * Math.cos(lat) * Math.cos(lon),
          R2 * Math.sin(lat),
          R2 * Math.cos(lat) * Math.sin(lon)
        )
      );
    }
    shell2.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_DIM, 0.15 + Math.random() * 0.2)
      )
    );
  }
  orbGroup.add(shell2);
  const innerCore = new THREE.Group();
  const R3 = 0.9;
  for (let s = 0; s < 8; s++) {
    const pts = [];
    const turns = 3 + Math.random() * 2;
    const segs = 300;
    const phase = s / 8 * Math.PI * 2;
    for (let i = 0; i <= segs; i++) {
      const t = i / segs;
      const lat = t * Math.PI - Math.PI / 2;
      const lon = t * turns * Math.PI * 2 + phase;
      pts.push(
        new THREE.Vector3(
          R3 * Math.cos(lat) * Math.cos(lon),
          R3 * Math.sin(lat),
          R3 * Math.cos(lat) * Math.sin(lon)
        )
      );
    }
    innerCore.add(
      new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(pts),
        lineMat(C_BRIGHT, 0.3 + Math.random() * 0.2)
      )
    );
  }
  for (let i = -6; i <= 6; i++) {
    const lat = i / 6 * (Math.PI / 2) * 0.9;
    innerCore.add(new THREE.Line(latRing(R3, lat, 80), lineMat(C_DIM, 0.2)));
  }
  for (let i = 0; i < 12; i++) {
    const lon = i / 12 * Math.PI * 2;
    innerCore.add(new THREE.Line(meridian(R3, lon, 80), lineMat(C_DIM, 0.15)));
  }
  orbGroup.add(innerCore);
  const coreR = 0.25;
  const icoGeo = new THREE.IcosahedronGeometry(coreR, 1);
  const icoEdges = new THREE.EdgesGeometry(icoGeo);
  const icoWireMat = lineMat(C_HOT, 0.9);
  const icoWire = new THREE.LineSegments(icoEdges, icoWireMat);
  orbGroup.add(icoWire);
  const coreSphereMat = new THREE.MeshBasicMaterial({
    color: C_HOT,
    transparent: true,
    opacity: 0.15,
    blending: THREE.AdditiveBlending
  });
  const coreSphere = new THREE.Mesh(new THREE.SphereGeometry(0.15, 16, 16), coreSphereMat);
  orbGroup.add(coreSphere);
  const glowSphereMat = new THREE.MeshBasicMaterial({
    color: C_MID,
    transparent: true,
    opacity: 0.04,
    blending: THREE.AdditiveBlending
  });
  const glowSphere = new THREE.Mesh(new THREE.SphereGeometry(0.5, 16, 16), glowSphereMat);
  orbGroup.add(glowSphere);
  const codeSnippets = [
    "sys.init()",
    "0xFF3A",
    "malloc()",
    ">> SCAN",
    "void*",
    "ACK",
    "SYNC OK",
    "ptr_ref",
    "exec()",
    "hash256",
    "::bind",
    "core.0",
    "01101001",
    "10110100",
    ">>> RDY",
    "HEAP 4K",
    "TCP/SYN",
    "mutex.lk",
    "IRQ 0x7",
    "DMA xfer",
    "REG EAX",
    "FAULT 0",
    "kernel.d",
    "pipe |>",
    "chmod +x",
    "fork()",
    "SIGTERM",
    "eth0: UP",
    "AES-256",
    "RSA 4096",
    "TLS 1.3",
    "HTTP/2",
    "latency",
    "200 OK",
    "PATCH /",
    "fn main",
    "use std",
    "impl Orb",
    "async {}",
    "spawn()",
    "arc::new",
    ".unwrap"
  ];
  function makeTextSprite(text, size = 0.08) {
    const c = document.createElement("canvas");
    c.width = 256;
    c.height = 32;
    const ctx = c.getContext("2d");
    ctx.font = "bold 14px Courier New";
    const alpha = 0.35 + Math.random() * 0.55;
    ctx.fillStyle = `rgba(255, ${130 + Math.random() * 80 | 0}, ${20 + Math.random() * 30 | 0}, ${alpha})`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, 128, 16);
    const tex = new THREE.CanvasTexture(c);
    tex.minFilter = THREE.LinearFilter;
    const s = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: tex,
        transparent: true,
        blending: THREE.AdditiveBlending,
        depthWrite: false
      })
    );
    s.scale.set(size * 5, size * 0.7, 1);
    return s;
  }
  function scatterText(count, sizeFn, rFn, speedScale) {
    const group = new THREE.Group();
    for (let i = 0; i < count; i++) {
      const sp = makeTextSprite(
        codeSnippets[Math.floor(Math.random() * codeSnippets.length)],
        sizeFn()
      );
      const phi = Math.acos(2 * Math.random() - 1);
      const theta = Math.random() * Math.PI * 2;
      const r = rFn();
      sp.position.set(
        r * Math.sin(phi) * Math.cos(theta),
        r * Math.cos(phi),
        r * Math.sin(phi) * Math.sin(theta)
      );
      sp.userData = {
        phi,
        theta,
        r,
        speed: (speedScale[0] + Math.random() * speedScale[1]) * (Math.random() > 0.5 ? 1 : -1)
      };
      group.add(sp);
    }
    return group;
  }
  const textOuter = scatterText(
    1200,
    () => 0.04 + Math.random() * 0.04,
    () => R1 + 0.03 + Math.random() * 0.08,
    [2e-4, 8e-4]
  );
  orbGroup.add(textOuter);
  const textInner = scatterText(
    100,
    () => 0.03 + Math.random() * 0.03,
    () => R3 + 0.02,
    [5e-4, 1e-3]
  );
  orbGroup.add(textInner);
  const textAmbient = scatterText(
    400,
    () => 0.03,
    () => R3 + 0.2 + Math.random() * (R1 - R3 - 0.3),
    [3e-4, 6e-4]
  );
  orbGroup.add(textAmbient);
  const debrisGeos = [
    new THREE.IcosahedronGeometry(0.012, 0),
    new THREE.IcosahedronGeometry(0.02, 0),
    new THREE.IcosahedronGeometry(0.03, 1),
    new THREE.IcosahedronGeometry(8e-3, 0),
    new THREE.TetrahedronGeometry(0.015, 0),
    new THREE.OctahedronGeometry(0.018, 0)
  ];
  const debris = [];
  for (let i = 0; i < 250; i++) {
    const geo = debrisGeos[Math.floor(Math.random() * debrisGeos.length)];
    const mat = new THREE.MeshBasicMaterial({
      color: Math.random() > 0.7 ? C_BRIGHT : C_MID,
      transparent: true,
      opacity: 0.3 + Math.random() * 0.6,
      blending: THREE.AdditiveBlending
    });
    const mesh = new THREE.Mesh(geo, mat);
    const orbitR = 1.2 + Math.random() * 4;
    const speed = (0.08 + Math.random() * 0.6) * (Math.random() > 0.5 ? 1 : -1);
    const tiltX = (Math.random() - 0.5) * Math.PI * 0.9;
    const tiltZ = (Math.random() - 0.5) * Math.PI * 0.5;
    const phase = Math.random() * Math.PI * 2;
    mesh.userData = { orbitR, speed, tiltX, tiltZ, phase };
    debris.push(mesh);
    orbGroup.add(mesh);
    if (Math.random() > 0.85) {
      const trailPts = [];
      for (let j = 0; j <= 15; j++) {
        const a = -(j / 15) * 0.3;
        trailPts.push(
          new THREE.Vector3(
            orbitR * Math.cos(a + phase),
            orbitR * 0.08 * Math.sin(a * 3),
            orbitR * Math.sin(a + phase)
          )
        );
      }
      const trail = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints(trailPts),
        lineMat(C_FAINT, 0.08)
      );
      mesh.add(trail);
    }
  }
  const dustCount = 2e3;
  const dustPos = new Float32Array(dustCount * 3);
  for (let i = 0; i < dustCount; i++) {
    const rr = 0.5 + Math.pow(Math.random(), 0.6) * 7;
    const theta = Math.random() * Math.PI * 2;
    const phi = Math.acos(2 * Math.random() - 1);
    dustPos[i * 3] = rr * Math.sin(phi) * Math.cos(theta);
    dustPos[i * 3 + 1] = rr * Math.cos(phi);
    dustPos[i * 3 + 2] = rr * Math.sin(phi) * Math.sin(theta);
  }
  const dustGeo = new THREE.BufferGeometry();
  dustGeo.setAttribute("position", new THREE.Float32BufferAttribute(dustPos, 3));
  const dotC = document.createElement("canvas");
  dotC.width = dotC.height = 64;
  const dCtx = dotC.getContext("2d");
  const g = dCtx.createRadialGradient(32, 32, 0, 32, 32, 32);
  g.addColorStop(0, "rgba(255,170,48,1)");
  g.addColorStop(0.2, "rgba(255,120,20,0.6)");
  g.addColorStop(0.5, "rgba(200,80,0,0.15)");
  g.addColorStop(1, "rgba(100,40,0,0)");
  dCtx.fillStyle = g;
  dCtx.fillRect(0, 0, 64, 64);
  const dustMat = new THREE.PointsMaterial({
    map: new THREE.CanvasTexture(dotC),
    size: 0.04,
    transparent: true,
    opacity: 0.5,
    blending: THREE.AdditiveBlending,
    depthWrite: false,
    sizeAttenuation: true,
    color: C_BRIGHT
  });
  const dustPoints = new THREE.Points(dustGeo, dustMat);
  orbGroup.add(dustPoints);
  function makeScanRing(radius, thickness = 0.015) {
    const geo = new THREE.RingGeometry(radius - thickness, radius + thickness, 120);
    const mat = new THREE.MeshBasicMaterial({
      color: C_BRIGHT,
      transparent: true,
      opacity: 0,
      blending: THREE.AdditiveBlending,
      side: THREE.DoubleSide,
      depthWrite: false
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.rotation.x = Math.PI / 2;
    return mesh;
  }
  const scanRing1 = makeScanRing(R1, 0.01);
  const scanRing2 = makeScanRing(R1 * 0.7, 8e-3);
  orbGroup.add(scanRing1, scanRing2);
  // Pulse rings that expand when speaking / listening
  const pulseRing1 = makeScanRing(R1 * 1.05, 0.02);
  const pulseRing2 = makeScanRing(R1 * 1.15, 0.02);
  pulseRing1.material.opacity = 0;
  pulseRing2.material.opacity = 0;
  orbGroup.add(pulseRing1, pulseRing2);
  let pulseActive = false;
  let pulsePhase = 0;
  for (let i = 0; i < 15; i++) {
    const phi = Math.acos(2 * Math.random() - 1);
    const theta = Math.random() * Math.PI * 2;
    const r = R1 + 0.02;
    const hexGeo = new THREE.CircleGeometry(0.03 + Math.random() * 0.02, 6);
    const hexEdges = new THREE.EdgesGeometry(hexGeo);
    const hex = new THREE.LineSegments(hexEdges, lineMat(C_MID, 0.5));
    hex.position.set(
      r * Math.sin(phi) * Math.cos(theta),
      r * Math.cos(phi),
      r * Math.sin(phi) * Math.sin(theta)
    );
    hex.lookAt(0, 0, 0);
    outerShell.add(hex);
  }
  const sphericalScratch = new THREE.Spherical();
  const offsetScratch = new THREE.Vector3();
  function rotateBy(deltaTheta, deltaPhi) {
    offsetScratch.copy(camera.position).sub(controls.target);
    sphericalScratch.setFromVector3(offsetScratch);
    sphericalScratch.theta -= deltaTheta;
    sphericalScratch.phi = THREE.MathUtils.clamp(
      sphericalScratch.phi - deltaPhi,
      0.05,
      Math.PI - 0.05
    );
    sphericalScratch.makeSafe();
    offsetScratch.setFromSpherical(sphericalScratch);
    camera.position.copy(controls.target).add(offsetScratch);
    camera.lookAt(controls.target);
  }
  function zoomBy(factor) {
    offsetScratch.copy(camera.position).sub(controls.target);
    const dist = THREE.MathUtils.clamp(
      offsetScratch.length() * factor,
      MIN_DISTANCE,
      MAX_DISTANCE
    );
    offsetScratch.setLength(dist);
    camera.position.copy(controls.target).add(offsetScratch);
  }
  function resetView() {
    camera.position.copy(HOME_POSITION);
    controls.target.set(0, 0, 0);
    camera.lookAt(controls.target);
    controls.update();
  }
  const clock = new THREE.Clock();
  let flickerTimer = 0;
  let rafId = 0;
  let disposed = false;
  // JARVIS state + audio motion, reverse-engineered from original JARVIS
  // gui/reactor.py (spin rate by state) and core/avatar.py (_glow envelope with
  // fast attack / lazy release, integrated phases so state changes never jump).
  let audioLevel = 0;
  let envelope = 0;
  let spin = 0;
  let motionClock = 0;
  let scanPhase1 = 0;
  let scanPhase2 = 2;
  let jarvisState = "IDLE";
  let muted = false;
  let lastFrame = performance.now();
  function animate() {
    if (disposed) return;
    rafId = requestAnimationFrame(animate);
    const t = clock.getElapsedTime();
    const now = performance.now();
    const dt = Math.min(0.10, Math.max(0.001, (now - lastFrame) / 1000));
    lastFrame = now;
    const st = String(jarvisState || "").toUpperCase();
    const listening = st.includes("LISTEN") || st.includes("AWAKE") || st === "ACTIVE";
    const speaking = st === "SPEAKING";
    // Interpolate orb color toward target based on state
    const dr = ((targetColor >> 16) & 0xff) - ((currentColor >> 16) & 0xff);
    const dg = ((targetColor >> 8) & 0xff) - ((currentColor >> 8) & 0xff);
    const db = (targetColor & 0xff) - (currentColor & 0xff);
    currentColor = (((currentColor >> 16) & 0xff) + dr * 0.08 << 16)
                 | (((currentColor >> 8) & 0xff) + dg * 0.08 << 8)
                 | ((currentColor & 0xff) + db * 0.08);
    const thinking = st === "THINKING" || st === "PROCESSING";
    const asleep = st === "SLEEPING" || st === "STANDBY" || st === "OFFLINE";
    const amp = muted ? 0 : Math.max(0, Math.min(1, Number(audioLevel) || 0));
    // core/avatar.py _glow: 0.35 attack / 0.10 release
    envelope += (amp - envelope) * (amp > envelope ? 0.35 : 0.10);
    // gui/reactor.py step(): 0.12 muted, 0.38 idle, +1.5 thinking, +0.8 speaking
    const rate = muted ? 0.12
      : 0.38 + (thinking ? 1.5 : 0) + (speaking ? 0.8 : 0)
        + (listening ? 0.35 + envelope * 1.4 : 0) - (asleep ? 0.22 : 0);
    spin += dt * rate;
    const step = dt * 60 * (0.55 + rate * 0.75 + envelope * (speaking ? 1.6 : 0.7));
    motionClock += dt * (1 + rate * 0.35 + envelope * (speaking ? 1.2 : 0.6));
    scanPhase1 += dt * (0.4 + (thinking ? 1.3 : 0) + envelope * (speaking ? 1.6 : 0.9));
    scanPhase2 += dt * (0.6 + (thinking ? 1.8 : 0) + envelope * (speaking ? 2.0 : 1.1));
    // Visible voice motion: listening follows mic amplitude, speaking pulses
    // syllable-like harmonics, thinking sweeps, sleep stays nearly still.
    const pulse = muted ? 0
      : speaking ? Math.pow(Math.max(0, Math.sin(motionClock * (7 + envelope * 9))), 2) * envelope
      : listening ? (0.10 + envelope * 0.85) * (0.65 + 0.35 * Math.sin(motionClock * 3.2))
      : thinking ? 0.16 + 0.10 * Math.sin(motionClock * 8)
      : asleep ? 0.02 : 0;
    outerShell.rotation.y += 15e-4 * step;
    outerShell.rotation.x = Math.sin(motionClock * 0.08) * (0.05 + pulse * 0.06);
    panelGroup.rotation.y += 18e-4 * step;
    panelGroup.rotation.x = Math.sin(motionClock * 0.08 + 0.5) * (0.04 + pulse * 0.05);
    shell2.rotation.y -= 1e-3 * step;
    shell2.rotation.z = Math.sin(motionClock * 0.12) * (0.03 + pulse * 0.05);
    innerCore.rotation.y -= 5e-3 * step;
    innerCore.rotation.z += 2e-3 * step;
    innerCore.rotation.x = Math.cos(motionClock * 0.1) * (0.08 + pulse * 0.07);
    icoWire.rotation.x += 8e-3 * step;
    icoWire.rotation.y += 0.012 * step;
    orbGroup.scale.setScalar(1 + pulse * 0.055 + envelope * 0.025);
    const wave1 = Math.sin(t * 1.2);
    const wave3 = Math.pow(Math.max(0, Math.sin(t * 0.4)), 5);
    const wave4 = Math.pow(Math.max(0, Math.sin(t * 0.7 + 2)), 8);
    const fadeOut = Math.pow(Math.max(0, Math.sin(t * 0.25)), 3);
    const surge = wave3 * 1.5 + wave4 * 2 + pulse * (speaking ? 1.7 : listening ? 0.95 : 0.18);
    const coreScale = 1 + surge + Math.sin(t * 5) * 0.05;
    coreSphere.scale.setScalar(coreScale);
    const coreOpacity = Math.max(
      0,
      (0.08 + wave1 * 0.05 + surge * 0.2 + envelope * 0.18) * (1 - fadeOut * 0.95)
    );
    coreSphereMat.opacity = Math.min(0.85, coreOpacity);
    glowSphere.scale.setScalar(1 + surge * 0.8);
    glowSphereMat.opacity = Math.max(0, (0.03 + surge * 0.08 + envelope * 0.07) * (1 - fadeOut * 0.9));
    icoWire.scale.setScalar(1 + surge * 0.6);
    icoWireMat.opacity = Math.min(1, 0.5 + surge * 0.4 + envelope * 0.2);
    debris.forEach((d) => {
      const u = d.userData;
      const a = motionClock * u.speed + u.phase;
      d.position.set(
        u.orbitR * Math.cos(a) * Math.cos(u.tiltX),
        u.orbitR * Math.sin(u.tiltX) * Math.sin(a * 0.8) + Math.sin(a * 0.3 + u.tiltZ) * 0.2,
        u.orbitR * Math.sin(a) * Math.cos(u.tiltZ)
      );
      d.rotation.x += 0.015 * step;
      d.rotation.z += 0.01 * step;
    });
    const driftGroups = [
      [textOuter, 1],
      [textInner, 2],
      [textAmbient, 1.2]
    ];
    for (const [group, mult] of driftGroups) {
      group.children.forEach((sp) => {
        const u = sp.userData;
        u.theta += u.speed * mult * step;
        sp.position.set(
          u.r * Math.sin(u.phi) * Math.cos(u.theta),
          u.r * Math.cos(u.phi),
          u.r * Math.sin(u.phi) * Math.sin(u.theta)
        );
      });
    }
    const scanY1 = Math.sin(scanPhase1) * R1;
    scanRing1.position.y = scanY1;
    const scanS1 = Math.sqrt(Math.max(0, R1 * R1 - scanY1 * scanY1)) / R1;
    scanRing1.scale.set(scanS1, scanS1, 1);
    scanRing1.material.opacity = (0.2 + envelope * 0.35 + pulse * 0.25) * scanS1;
    const scanY2 = Math.sin(scanPhase2) * R3;
    scanRing2.position.y = scanY2;
    const scanS2 = Math.sqrt(Math.max(0, R3 * R3 - scanY2 * scanY2)) / R3;
    scanRing2.scale.set(scanS2, scanS2, 1);
    scanRing2.material.opacity = (0.15 + envelope * 0.3) * scanS2;
    dustPoints.rotation.y += 2e-4 * step;
    flickerTimer += dt;
    if (flickerTimer > 0.1) {
      flickerTimer = 0;
      panelGroup.children.forEach((p) => {
        if (Math.random() > (speaking ? 0.88 : 0.95)) {
          p.visible = !p.visible;
        }
      });
    }
    bloom.strength = (transparent ? 0.50 : 1.25) + Math.sin(t * 0.8) * 0.09
      + envelope * (speaking ? 0.65 : 0.35) + pulse * 0.25;
    chromaticPass.uniforms.uTime.value = t;
    // Apply state-based color to core materials
    const col = new THREE.Color(currentColor);
    icoWire.material.color = col;
    coreSphere.material.color = col;
    glowSphere.material.color = col;
    scanRing1.material.color = col;
    scanRing2.material.color = col;
    // Pulse rings — expand and fade when speaking/listening
    if (pulseActive) {
      pulsePhase += dt * 2;
      const s1 = 1 + pulsePhase;
      const s2 = 1 + pulsePhase * 0.7;
      pulseRing1.scale.set(s1, s1, 1);
      pulseRing2.scale.set(s2, s2, 1);
      pulseRing1.material.color = col;
      pulseRing2.material.color = col;
      const o1 = Math.max(0, 0.5 - pulsePhase * 0.5);
      const o2 = Math.max(0, 0.35 - pulsePhase * 0.35);
      pulseRing1.material.opacity = o1;
      pulseRing2.material.opacity = o2;
      if (pulsePhase > 1.2) {
        pulseRing1.material.opacity = 0;
        pulseRing2.material.opacity = 0;
        pulseActive = false;
      }
    }
    controls.update();
    composer.render();
  }
  animate();
  function onResize() {
    const w = container.clientWidth;
    const h = container.clientHeight;
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    renderer.setSize(w, h);
    composer.setSize(w, h);
  }
  window.addEventListener("resize", onResize);
  function dispose() {
    disposed = true;
    cancelAnimationFrame(rafId);
    window.removeEventListener("resize", onResize);
    controls.dispose();
    scene.traverse((obj) => {
      const mesh = obj;
      if (mesh.geometry) mesh.geometry.dispose();
      const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
      for (const mat of mats) {
        if (!mat) continue;
        const anyMat = mat;
        anyMat.map?.dispose();
        mat.dispose();
      }
    });
    composer.dispose();
    renderer.dispose();
    renderer.domElement.remove();
  }
  // State-based color shift — speaking = amber, listening = cyan, thinking = indigo
  function setOrbColor(state, isMuted) {
    const st = String(state || "IDLE").toUpperCase();
    if (isMuted) { targetColor = C_MUTE; return; }
    if (st.includes("SPEAK")) targetColor = C_SPEAK;
    else if (st.includes("LISTEN") || st.includes("AWAKE") || st === "ACTIVE") targetColor = C_LISTEN;
    else if (st === "THINKING" || st === "PROCESSING") targetColor = C_THINK;
    else if (st === "SLEEPING" || st === "STANDBY" || st === "OFFLINE") targetColor = C_SLEEP;
    else targetColor = C_BRIGHT;
  }
  function pulseOn() { pulseActive = true; pulsePhase = 0; }
  function pulseOff() { pulseActive = false; pulseRing1.material.opacity = 0; pulseRing2.material.opacity = 0; }
  return {
    rotateBy,
    zoomBy,
    zoomIn: () => zoomBy(0.65),
    zoomOut: () => zoomBy(1.55),
    resetView,
    setAudioLevel: (level) => {
      audioLevel = Math.max(0, Math.min(1, Number(level) || 0));
    },
    setJarvisState: (state) => {
      jarvisState = String(state || "IDLE").toUpperCase();
      setOrbColor(state, muted);
    },
    setMuted: (isMuted) => {
      muted = !!isMuted;
      setOrbColor(jarvisState, muted);
    },
    pulse: () => pulseOn(),
    dispose
  };
}
export {
  createOrbScene
};
