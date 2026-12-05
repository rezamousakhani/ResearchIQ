from functools import lru_cache
from pathlib import Path


_LAND_DOTS_PATH = Path(__file__).with_name("globe_land_dots.json")


@lru_cache(maxsize=1)
def interactive_globe_html() -> str:
    land_dots = _LAND_DOTS_PATH.read_text(encoding="utf-8")
    return _HTML.replace("__LAND_DOTS__", land_dots)


_HTML = r"""
<div class="researchiq-globe" id="researchiq-globe" data-state="loading" aria-hidden="true">
  <div class="globe-stars"></div>
  <canvas class="globe-orbits"></canvas>
  <canvas class="globe-earth"></canvas>
  <canvas class="globe-details"></canvas>
  <canvas class="globe-fallback"></canvas>
</div>
<style>
  html, body {
    margin: 0;
    overflow: hidden;
    background: transparent;
  }
  .researchiq-globe {
    position: relative;
    width: 100%;
    height: clamp(390px, 42vw, 560px);
    overflow: hidden;
    isolation: isolate;
    background:
      radial-gradient(ellipse at 53% 54%, rgba(12, 55, 81, .21), transparent 49%),
      radial-gradient(ellipse at 50% 50%, rgba(4, 17, 34, .15), transparent 73%);
    cursor: grab;
    touch-action: pan-y;
    -webkit-tap-highlight-color: transparent;
  }
  .researchiq-globe:active { cursor: grabbing; }
  .globe-stars {
    position: absolute;
    inset: 0;
    opacity: .46;
    background-image:
      radial-gradient(1px 1px at 12% 18%, rgba(167, 224, 240, .7) 50%, transparent 100%),
      radial-gradient(1px 1px at 77% 21%, rgba(144, 209, 229, .6) 50%, transparent 100%),
      radial-gradient(1px 1px at 88% 73%, rgba(174, 218, 234, .53) 50%, transparent 100%),
      radial-gradient(1px 1px at 24% 76%, rgba(155, 205, 223, .55) 50%, transparent 100%),
      radial-gradient(1px 1px at 66% 88%, rgba(151, 210, 230, .46) 50%, transparent 100%),
      radial-gradient(1px 1px at 43% 13%, rgba(169, 214, 231, .5) 50%, transparent 100%);
    pointer-events: none;
  }
  .researchiq-globe canvas {
    position: absolute;
    inset: 0;
    display: block;
    width: 100%;
    height: 100%;
    pointer-events: none;
  }
  .globe-orbits { z-index: 1; }
  .globe-earth { z-index: 2; }
  .globe-details { z-index: 3; }
  .globe-fallback { z-index: 2; display: none; }
  .researchiq-globe[data-state="fallback"] .globe-orbits,
  .researchiq-globe[data-state="fallback"] .globe-earth,
  .researchiq-globe[data-state="fallback"] .globe-details { display: none; }
  .researchiq-globe[data-state="fallback"] .globe-fallback { display: block; }
  @media (max-width: 760px) {
    .researchiq-globe {
      height: clamp(330px, 91vw, 430px);
      margin-top: -6px;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .researchiq-globe { cursor: default; }
    .researchiq-globe:active { cursor: default; }
  }
</style>
<script>
(() => {
  const scene = document.getElementById("researchiq-globe");
  if (!scene) return;

  const earth = scene.querySelector(".globe-earth");
  const orbits = scene.querySelector(".globe-orbits");
  const details = scene.querySelector(".globe-details");
  const fallbackCanvas = scene.querySelector(".globe-fallback");
  const landDots = new Float32Array(__LAND_DOTS__);
  const dotCount = landDots.length / 2;
  const nodes = [
    { lat: 37.77, lon: -122.42 },
    { lat: 40.71, lon: -74.00 },
    { lat: 51.51, lon: -0.13 },
    { lat: 35.68, lon: 139.69 },
    { lat: 1.35, lon: 103.82 },
    { lat: -33.87, lon: 151.21 }
  ];
  const links = [[0, 1], [1, 2], [2, 3], [3, 4], [4, 5], [0, 4], [1, 3]];
  const motionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");

  let gl = null;
  let globeProgram = null;
  let pointsProgram = null;
  let globeUniforms = null;
  let pointUniforms = null;
  let fullScreenBuffer = null;
  let landBuffer = null;
  let orbitContext = null;
  let detailContext = null;
  let fallbackContext = null;
  let width = 0;
  let height = 0;
  let centerX = 0;
  let centerY = 0;
  let radius = 0;
  let pixelRatio = 1;
  let yaw = -0.55;
  let pitch = 0.10;
  let pointerX = null;
  let pointerY = null;
  let activeTouchId = null;
  let lastTouchX = 0;
  let lastTouchY = 0;
  let dragYaw = 0;
  let dragPitch = 0;
  let animationId = 0;
  let lastFrame = 0;
  let reducedMotion = motionQuery.matches;

  const globeVertex = `
    attribute vec2 a_position;
    varying vec2 v_uv;
    void main() {
      v_uv = a_position * 0.5 + 0.5;
      gl_Position = vec4(a_position, 0.0, 1.0);
    }
  `;
  const globeFragment = `
    precision mediump float;
    varying vec2 v_uv;
    uniform vec2 u_center;
    uniform float u_radius;
    void main() {
      vec2 p = (gl_FragCoord.xy - u_center) / u_radius;
      float distanceFromCenter = length(p);
      float alpha = 1.0 - smoothstep(0.986, 1.006, distanceFromCenter);
      if (alpha <= 0.0) discard;

      float z = sqrt(max(0.0, 1.0 - dot(p, p)));
      vec3 normal = normalize(vec3(p, z));
      vec3 lightDirection = normalize(vec3(-0.46, 0.34, 0.82));
      float daylight = dot(normal, lightDirection);
      float light = smoothstep(-0.43, 0.72, daylight);
      float specular = pow(max(dot(normal, lightDirection), 0.0), 15.0);
      float rim = pow(1.0 - max(normal.z, 0.0), 3.7);
      float oceanVariation = 0.5 + 0.5 * sin(normal.x * 17.0 + normal.y * 11.0) *
                                         cos(normal.z * 13.0 - normal.y * 8.0);

      vec3 nightOcean = vec3(0.006, 0.022, 0.047);
      vec3 dayOcean = vec3(0.014, 0.078, 0.119);
      vec3 color = mix(nightOcean, dayOcean, light);
      color += vec3(0.005, 0.027, 0.043) * oceanVariation;
      color += vec3(0.16, 0.44, 0.59) * specular * 0.13;
      color += vec3(0.012, 0.105, 0.171) * rim;
      gl_FragColor = vec4(color, alpha);
    }
  `;
  const pointsVertex = `
    attribute vec2 a_geo;
    uniform vec2 u_resolution;
    uniform vec2 u_center;
    uniform float u_radius;
    uniform float u_yaw;
    uniform float u_pitch;
    uniform float u_pixel_ratio;
    varying float v_depth;
    varying float v_light;
    void main() {
      float latitude = radians(a_geo.y);
      float longitude = radians(a_geo.x);
      vec3 world = vec3(cos(latitude) * sin(longitude),
                        sin(latitude),
                        cos(latitude) * cos(longitude));
      float cp = cos(u_pitch);
      float sp = sin(u_pitch);
      world = vec3(world.x, world.y * cp - world.z * sp,
                   world.y * sp + world.z * cp);
      float cy = cos(u_yaw);
      float sy = sin(u_yaw);
      vec3 view = vec3(world.x * cy - world.z * sy,
                       world.y,
                       world.x * sy + world.z * cy);
      if (view.z <= 0.0) {
        gl_Position = vec4(3.0, 3.0, 0.0, 1.0);
        gl_PointSize = 0.0;
        v_depth = 0.0;
        v_light = 0.0;
        return;
      }
      vec2 pixel = u_center + view.xy * u_radius;
      gl_Position = vec4(pixel / u_resolution * 2.0 - 1.0, 0.0, 1.0);
      gl_PointSize = (1.05 + 0.62 * view.z) * u_pixel_ratio;
      v_depth = view.z;
      v_light = smoothstep(-0.28, 0.68,
                           dot(view, normalize(vec3(-0.46, 0.34, 0.82))));
    }
  `;
  const pointsFragment = `
    precision mediump float;
    varying float v_depth;
    varying float v_light;
    void main() {
      float distanceFromCenter = length(gl_PointCoord - vec2(0.5));
      if (distanceFromCenter > 0.5) discard;
      float edge = 1.0 - smoothstep(0.29, 0.5, distanceFromCenter);
      vec3 night = vec3(0.045, 0.22, 0.30);
      vec3 day = vec3(0.38, 0.70, 0.69);
      vec3 color = mix(night, day, v_light);
      gl_FragColor = vec4(color, (0.50 + 0.38 * v_depth) * edge);
    }
  `;

  function makeShader(type, source) {
    const shader = gl.createShader(type);
    if (!shader) throw new Error("shader allocation failed");
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      gl.deleteShader(shader);
      throw new Error("shader compilation failed");
    }
    return shader;
  }

  function makeProgram(vertexSource, fragmentSource) {
    const program = gl.createProgram();
    if (!program) throw new Error("program allocation failed");
    const vertex = makeShader(gl.VERTEX_SHADER, vertexSource);
    const fragment = makeShader(gl.FRAGMENT_SHADER, fragmentSource);
    gl.attachShader(program, vertex);
    gl.attachShader(program, fragment);
    gl.linkProgram(program);
    gl.deleteShader(vertex);
    gl.deleteShader(fragment);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      throw new Error("program linking failed");
    }
    return program;
  }

  function initializeWebGL() {
    gl = earth.getContext("webgl", {
      alpha: true,
      antialias: false,
      depth: false,
      powerPreference: "low-power",
      premultipliedAlpha: true,
      preserveDrawingBuffer: false
    });
    if (!gl) return false;

    globeProgram = makeProgram(globeVertex, globeFragment);
    pointsProgram = makeProgram(pointsVertex, pointsFragment);
    fullScreenBuffer = gl.createBuffer();
    landBuffer = gl.createBuffer();
    if (!fullScreenBuffer || !landBuffer) throw new Error("buffer allocation failed");
    gl.bindBuffer(gl.ARRAY_BUFFER, fullScreenBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([
      -1, -1, 1, -1, -1, 1, 1, 1
    ]), gl.STATIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, landBuffer);
    gl.bufferData(gl.ARRAY_BUFFER, landDots, gl.STATIC_DRAW);

    globeUniforms = {
      center: gl.getUniformLocation(globeProgram, "u_center"),
      radius: gl.getUniformLocation(globeProgram, "u_radius")
    };
    pointUniforms = {
      resolution: gl.getUniformLocation(pointsProgram, "u_resolution"),
      center: gl.getUniformLocation(pointsProgram, "u_center"),
      radius: gl.getUniformLocation(pointsProgram, "u_radius"),
      yaw: gl.getUniformLocation(pointsProgram, "u_yaw"),
      pitch: gl.getUniformLocation(pointsProgram, "u_pitch"),
      pixelRatio: gl.getUniformLocation(pointsProgram, "u_pixel_ratio")
    };
    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    return true;
  }

  function setUniforms(program, uniforms, center) {
    gl.useProgram(program);
    if (uniforms.resolution) {
      gl.uniform2f(uniforms.resolution, earth.width, earth.height);
    }
    gl.uniform2f(uniforms.center, center.x, center.y);
    gl.uniform1f(uniforms.radius, radius * pixelRatio);
  }

  function vectorFor(lat, lon, rotation = yaw, tilt = pitch) {
    const latitude = lat * Math.PI / 180;
    const longitude = lon * Math.PI / 180;
    let x = Math.cos(latitude) * Math.sin(longitude);
    let y = Math.sin(latitude);
    let z = Math.cos(latitude) * Math.cos(longitude);
    const cp = Math.cos(tilt);
    const sp = Math.sin(tilt);
    const tiltedY = y * cp - z * sp;
    const tiltedZ = y * sp + z * cp;
    y = tiltedY;
    z = tiltedZ;
    const cy = Math.cos(rotation);
    const sy = Math.sin(rotation);
    return {
      x: x * cy - z * sy,
      y,
      z: x * sy + z * cy
    };
  }

  function projectNode(node) {
    const point = vectorFor(node.lat, node.lon);
    if (point.z <= 0.025) return null;
    return {
      x: centerX + point.x * radius,
      y: centerY - point.y * radius,
      depth: point.z
    };
  }

  function resizeCanvases() {
    const rect = scene.getBoundingClientRect();
    width = Math.max(1, rect.width);
    height = Math.max(1, rect.height);
    pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5);
    centerX = width * 0.53;
    centerY = height * 0.52;
    radius = Math.min(width, height) * 0.405;

    for (const canvas of [earth, orbits, details, fallbackCanvas]) {
      canvas.width = Math.round(width * pixelRatio);
      canvas.height = Math.round(height * pixelRatio);
    }
    orbitContext = orbits.getContext("2d");
    detailContext = details.getContext("2d");
    fallbackContext = fallbackCanvas.getContext("2d");
    if (gl) gl.viewport(0, 0, earth.width, earth.height);
  }

  function drawOrbits(time) {
    if (!orbitContext) return;
    const ctx = orbitContext;
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.save();
    ctx.translate(centerX, centerY);
    ctx.rotate(-0.18);
    ctx.beginPath();
    ctx.ellipse(0, 0, radius * 1.23, radius * 0.37, 0, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(77, 174, 203, .17)";
    ctx.lineWidth = 0.8;
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(0, 0, radius * 1.17, radius * 0.29, 0, Math.PI * 0.93, Math.PI * 2.05);
    ctx.strokeStyle = "rgba(78, 177, 205, .12)";
    ctx.lineWidth = 0.65;
    ctx.stroke();
    const angle = reducedMotion ? 0.52 : time * 0.00012;
    const orbitX = Math.cos(angle) * radius * 1.23;
    const orbitY = Math.sin(angle) * radius * 0.37;
    ctx.beginPath();
    ctx.arc(orbitX, orbitY, 1.55, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(134, 220, 234, .85)";
    ctx.shadowColor = "rgba(76, 195, 220, .8)";
    ctx.shadowBlur = 7;
    ctx.fill();
    ctx.restore();
  }

  function drawDetails(time) {
    if (!detailContext) return;
    const ctx = detailContext;
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const projected = nodes.map(projectNode);

    ctx.save();
    ctx.lineWidth = 0.85;
    ctx.strokeStyle = "rgba(81, 194, 216, .38)";
    ctx.shadowColor = "rgba(61, 176, 203, .36)";
    ctx.shadowBlur = 4;
    links.forEach(([from, to], index) => {
      const start = projected[from];
      const end = projected[to];
      if (!start || !end) return;
      const dx = end.x - start.x;
      const dy = end.y - start.y;
      const distance = Math.hypot(dx, dy);
      const lift = Math.min(37, distance * 0.22);
      const control = {
        x: (start.x + end.x) * 0.5,
        y: (start.y + end.y) * 0.5 - lift
      };
      ctx.beginPath();
      ctx.moveTo(start.x, start.y);
      ctx.quadraticCurveTo(control.x, control.y, end.x, end.y);
      ctx.stroke();

      const phase = reducedMotion ? 0.5 : (time * 0.00012 + index * 0.19) % 1;
      const inverse = 1 - phase;
      const pulseX = inverse * inverse * start.x +
        2 * inverse * phase * control.x + phase * phase * end.x;
      const pulseY = inverse * inverse * start.y +
        2 * inverse * phase * control.y + phase * phase * end.y;
      ctx.beginPath();
      ctx.arc(pulseX, pulseY, 1.15, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(164, 238, 241, .92)";
      ctx.shadowBlur = 8;
      ctx.fill();
      ctx.shadowBlur = 4;
    });
    ctx.restore();

    projected.forEach((point, index) => {
      if (!point) return;
      const pulse = reducedMotion ? 0.5 : (time * 0.00055 + index * 0.8) % 1;
      const outerRadius = 2.3 + pulse * 1.6;
      ctx.beginPath();
      ctx.arc(point.x, point.y, outerRadius, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(94, 210, 228, ${0.08 + (1 - pulse) * 0.12})`;
      ctx.fill();
      ctx.beginPath();
      ctx.arc(point.x, point.y, 1.25, 0, Math.PI * 2);
      ctx.fillStyle = point.depth > 0.62
        ? "rgba(207, 249, 246, .94)"
        : "rgba(117, 219, 230, .86)";
      ctx.shadowColor = "rgba(79, 205, 225, .85)";
      ctx.shadowBlur = 7;
      ctx.fill();
      ctx.shadowBlur = 0;
    });
  }

  function drawWebGL(time) {
    if (!gl || !globeProgram || !pointsProgram) return;
    const glCenter = {
      x: centerX * pixelRatio,
      y: (height - centerY) * pixelRatio
    };
    gl.viewport(0, 0, earth.width, earth.height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);

    setUniforms(globeProgram, globeUniforms, glCenter);
    const globePosition = gl.getAttribLocation(globeProgram, "a_position");
    gl.bindBuffer(gl.ARRAY_BUFFER, fullScreenBuffer);
    gl.enableVertexAttribArray(globePosition);
    gl.vertexAttribPointer(globePosition, 2, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);

    setUniforms(pointsProgram, pointUniforms, glCenter);
    gl.uniform1f(pointUniforms.yaw, yaw);
    gl.uniform1f(pointUniforms.pitch, pitch);
    gl.uniform1f(pointUniforms.pixelRatio, pixelRatio);
    const geoPosition = gl.getAttribLocation(pointsProgram, "a_geo");
    gl.bindBuffer(gl.ARRAY_BUFFER, landBuffer);
    gl.enableVertexAttribArray(geoPosition);
    gl.vertexAttribPointer(geoPosition, 2, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.POINTS, 0, dotCount);
    drawOrbits(time);
    drawDetails(time);
  }

  function drawFallbackPaths(ctx) {
    const projected = nodes.map(projectNode);
    ctx.save();
    ctx.lineWidth = 0.9;
    ctx.strokeStyle = "rgba(81, 194, 216, .4)";
    ctx.shadowColor = "rgba(61, 176, 203, .42)";
    ctx.shadowBlur = 5;
    links.forEach(([from, to]) => {
      const start = projected[from];
      const end = projected[to];
      if (!start || !end) return;
      const distance = Math.hypot(end.x - start.x, end.y - start.y);
      ctx.beginPath();
      ctx.moveTo(start.x, start.y);
      ctx.quadraticCurveTo(
        (start.x + end.x) * 0.5,
        (start.y + end.y) * 0.5 - Math.min(37, distance * 0.22),
        end.x,
        end.y
      );
      ctx.stroke();
    });
    ctx.restore();
    projected.forEach((point) => {
      if (!point) return;
      ctx.beginPath();
      ctx.arc(point.x, point.y, 2.6, 0, Math.PI * 2);
      ctx.fillStyle = "rgba(113, 222, 232, .84)";
      ctx.shadowColor = "rgba(82, 205, 225, .9)";
      ctx.shadowBlur = 8;
      ctx.fill();
      ctx.shadowBlur = 0;
    });
  }

  function drawFallback() {
    if (!fallbackContext) return;
    const ctx = fallbackContext;
    ctx.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const ocean = ctx.createRadialGradient(
      centerX - radius * 0.34, centerY - radius * 0.42, radius * 0.04,
      centerX, centerY, radius * 1.08
    );
    ocean.addColorStop(0, "rgba(9, 48, 71, .98)");
    ocean.addColorStop(0.72, "rgba(4, 24, 44, .99)");
    ocean.addColorStop(1, "rgba(4, 21, 39, .12)");
    ctx.beginPath();
    ctx.arc(centerX, centerY, radius, 0, Math.PI * 2);
    ctx.fillStyle = ocean;
    ctx.fill();

    ctx.save();
    ctx.beginPath();
    ctx.arc(centerX, centerY, radius * 0.994, 0, Math.PI * 2);
    ctx.clip();
    for (let index = 0; index < landDots.length; index += 2) {
      const point = vectorFor(landDots[index + 1], landDots[index]);
      if (point.z <= 0) continue;
      const x = centerX + point.x * radius;
      const y = centerY - point.y * radius;
      const brightness = 0.43 + Math.max(0, point.z) * 0.30;
      ctx.fillStyle = `rgba(120, 203, 195, ${brightness})`;
      ctx.fillRect(x, y, 1.25, 1.25);
    }
    ctx.restore();

    const atmosphere = ctx.createRadialGradient(
      centerX, centerY, radius * 0.88, centerX, centerY, radius * 1.13
    );
    atmosphere.addColorStop(0, "rgba(60, 174, 208, .15)");
    atmosphere.addColorStop(0.55, "rgba(44, 156, 193, .12)");
    atmosphere.addColorStop(1, "rgba(34, 136, 179, 0)");
    ctx.beginPath();
    ctx.arc(centerX, centerY, radius * 1.13, 0, Math.PI * 2);
    ctx.fillStyle = atmosphere;
    ctx.fill();
    drawFallbackPaths(ctx);
  }

  function render(time) {
    const pointerOffsetX = pointerX === null ? 0 : (pointerX - centerX) / width * 0.18;
    const pointerOffsetY = pointerY === null ? 0 : (pointerY - centerY) / height * 0.12;
    const automaticRotation = reducedMotion ? 0 : time * 0.000035;
    const targetYaw = -0.55 + automaticRotation + pointerOffsetX + dragYaw;
    const targetPitch = 0.10 + pointerOffsetY + dragPitch;
    yaw += (targetYaw - yaw) * 0.045;
    pitch += (targetPitch - pitch) * 0.045;
    if (scene.dataset.state === "fallback") {
      drawFallback();
      return;
    }
    drawWebGL(time);
  }

  function frame(time) {
    if (document.hidden || reducedMotion) {
      animationId = 0;
      return;
    }
    if (time - lastFrame >= 33) {
      lastFrame = time;
      render(time);
    }
    animationId = window.requestAnimationFrame(frame);
  }

  function startAnimation() {
    if (!reducedMotion && !document.hidden && !animationId) {
      lastFrame = 0;
      animationId = window.requestAnimationFrame(frame);
    }
  }

  function useFallback() {
    if (animationId) window.cancelAnimationFrame(animationId);
    animationId = 0;
    scene.dataset.state = "fallback";
    resizeCanvases();
    drawFallback();
  }

  function pointerChanged() {
    if (reducedMotion) render(0);
  }

  scene.addEventListener("pointermove", (event) => {
    if (event.pointerType === "touch") {
      if (activeTouchId !== event.pointerId) return;
      const dx = event.clientX - lastTouchX;
      const dy = event.clientY - lastTouchY;
      lastTouchX = event.clientX;
      lastTouchY = event.clientY;
      dragYaw += dx / Math.max(width, 1) * 1.9;
      dragPitch = Math.max(-0.42, Math.min(0.42, dragPitch + dy / Math.max(height, 1) * 0.85));
      pointerChanged();
      return;
    }
    pointerX = event.clientX - scene.getBoundingClientRect().left;
    pointerY = event.clientY - scene.getBoundingClientRect().top;
    pointerChanged();
  }, { passive: true });

  scene.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch") return;
    activeTouchId = event.pointerId;
    lastTouchX = event.clientX;
    lastTouchY = event.clientY;
    if (scene.setPointerCapture) scene.setPointerCapture(event.pointerId);
  }, { passive: true });

  const finishTouch = (event) => {
    if (activeTouchId === event.pointerId) activeTouchId = null;
  };
  scene.addEventListener("pointerup", finishTouch, { passive: true });
  scene.addEventListener("pointercancel", finishTouch, { passive: true });
  scene.addEventListener("pointerleave", (event) => {
    if (event.pointerType !== "touch") {
      pointerX = null;
      pointerY = null;
      pointerChanged();
    }
  }, { passive: true });

  earth.addEventListener("webglcontextlost", (event) => {
    event.preventDefault();
    console.warn("ResearchIQ globe switched to its static fallback after WebGL became unavailable.");
    useFallback();
  }, false);

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (animationId) window.cancelAnimationFrame(animationId);
      animationId = 0;
    } else {
      render(performance.now());
      startAnimation();
    }
  });

  const onMotionChange = (event) => {
    reducedMotion = event.matches;
    if (reducedMotion && animationId) {
      window.cancelAnimationFrame(animationId);
      animationId = 0;
    }
    render(performance.now());
    startAnimation();
  };
  if (motionQuery.addEventListener) {
    motionQuery.addEventListener("change", onMotionChange);
  } else if (motionQuery.addListener) {
    motionQuery.addListener(onMotionChange);
  }

  try {
    const ready = initializeWebGL();
    scene.dataset.state = ready ? "webgl" : "fallback";
    resizeCanvases();
    if (ready) render(0);
    else drawFallback();
    startAnimation();
  } catch (error) {
    console.warn("ResearchIQ globe switched to its static fallback because WebGL setup failed.");
    useFallback();
  }

  if (window.ResizeObserver) {
    const observer = new ResizeObserver(() => {
      resizeCanvases();
      render(performance.now());
    });
    observer.observe(scene);
  } else {
    window.addEventListener("resize", () => {
      resizeCanvases();
      render(performance.now());
    }, { passive: true });
  }
})();
</script>
"""
