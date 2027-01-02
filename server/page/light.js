// The studio: an environment of soft boxes made at run time and two lights. Where parts meet is
// darkened afterwards, from depth (refine.js), so no light casts a shadow.
import * as THREE from 'three';

// A dim room with soft boxes, brightest up and to the left of a camera that looks along +Y. Z is up.
export function environment(renderer) {
  const room = new THREE.Scene();
  const panel = (brightness, size, x, y, z) => {
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(...size), new THREE.MeshBasicMaterial({ side: THREE.DoubleSide }));
    mesh.material.color.setScalar(brightness);
    mesh.position.set(x, y, z);
    mesh.lookAt(0, 0, 0);
    room.add(mesh);
  };
  const walls = new THREE.Mesh(new THREE.SphereGeometry(10, 32, 16), new THREE.MeshBasicMaterial({ side: THREE.BackSide, vertexColors: true }));
  const position = walls.geometry.getAttribute('position');
  const shade = new Float32Array(position.count * 3);
  // Lighter above than below, and dark beside the soft boxes: a metal shows the difference as shading.
  for (let i = 0; i < position.count; i++) shade.fill(0.1 + 0.28 * Math.max(0, position.getZ(i) / 10 + 0.3), i * 3, i * 3 + 3);
  walls.geometry.setAttribute('color', new THREE.BufferAttribute(shade, 3));
  room.add(walls);
  // Three large soft boxes: the key, one from the right, one from behind.
  panel(3.0, [8, 6], -6, -3, 6);
  panel(1.3, [3, 10], 8, -3, 1);
  panel(1.5, [10, 3], 1, 6, 5);
  // Tall narrow strips: the highlight that runs along a shaft.
  panel(7.0, [0.8, 18], -7, -6, -2);
  panel(4.5, [0.6, 18], 8, -5, -2);
  const generator = new THREE.PMREMGenerator(renderer);
  const texture = generator.fromScene(room, 0.03).texture;
  generator.dispose();
  room.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
  return texture;
}

// Low-discrepancy numbers, so that the same sample of two frames is the same.
export function halton(index, base) {
  let f = 1, out = 0;
  for (let i = index + 1; i > 0; i = Math.floor(i / base)) out += (f /= base) * (i % base);
  return out;
}

// The key comes from the upper left of the camera, the fill from above what it sees.
export function createLights(scene) {
  const key = new THREE.DirectionalLight('#ffffff', 1.5), fill = new THREE.DirectionalLight('#ffffff', 0.6);
  scene.add(key, key.target, fill, fill.target);
  return (f, r, u, center) => {
    key.position.copy(f).negate().addScaledVector(u, 0.9).addScaledVector(r, -0.7).normalize().add(center);
    fill.position.copy(f).negate().add(new THREE.Vector3(0, 0, 1)).normalize().add(center);
    for (const light of [key, fill]) { light.target.position.copy(center); light.target.updateMatrixWorld(); }
  };
}

export const SOFT = 0.25; // seconds: how softly the floor and its shadow follow what comes and goes

// The soft shadow on the ground in the Studio look: the model seen from below, darker where it is
// nearer the ground, then blurred. Meshes on layer 1 cast it.
export function createGround(renderer, scene) {
  const target = options => new THREE.WebGLRenderTarget(512, 512, { depthBuffer: true, ...options });
  // `soft` is the shadow as shown. In a film it follows the new one over some frames.
  const shadow = target(), half = target(), soft = target({ type: THREE.HalfFloatType, depthBuffer: false });
  const material = new THREE.MeshBasicMaterial({ map: soft.texture, transparent: true, depthWrite: false, toneMapped: false, opacity: 0.55 });
  const mesh = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), material);
  mesh.visible = false;
  scene.add(mesh);
  // Looking up, the picture is mirrored from left to right.
  const uv = mesh.geometry.getAttribute('uv');
  for (let i = 0; i < uv.count; i++) uv.setX(i, 1 - uv.getX(i));

  const camera = new THREE.OrthographicCamera();
  camera.layers.set(1);
  camera.up.set(0, 1, 0);
  // The darkest wins: that is the nearest, unless it is still fading in (`share`, set by assembly.js).
  const depth = new THREE.ShaderMaterial({
    uniforms: { share: { value: 1 } },
    vertexShader: THREE.ShaderLib.depth.vertexShader,
    fragmentShader: `uniform float share; varying vec2 vHighPrecisionZW;
      void main() {
        float z = 0.5 * vHighPrecisionZW.x / vHighPrecisionZW.y + 0.5;
        gl_FragColor = vec4(0.0, 0.0, 0.0, share * (0.25 + 0.75 * pow(1.0 - z, 2.0)));
      }`,
    side: THREE.DoubleSide, depthTest: false, depthWrite: false, blending: THREE.CustomBlending, blendEquation: THREE.MaxEquation,
  });
  const blur = new THREE.ShaderMaterial({
    uniforms: { map: { value: null }, step: { value: new THREE.Vector2() } },
    vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
    fragmentShader: `uniform sampler2D map; uniform vec2 step; varying vec2 vUv;
      void main() {
        float a = 0.0, total = 0.0;
        for (int i = -12; i <= 12; i++) {
          float w = exp(-float(i * i) / 50.0);
          a += w * texture2D(map, vUv + step * float(i)).a;
          total += w;
        }
        gl_FragColor = vec4(0.0, 0.0, 0.0, a / total);
      }`,
    depthTest: false, depthWrite: false,
  });
  const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), blur);
  const flat = new THREE.OrthographicCamera();
  const follow = new THREE.MeshBasicMaterial({ map: shadow.texture, toneMapped: false, depthTest: false, depthWrite: false,
    blending: THREE.CustomBlending, blendSrc: THREE.ConstantAlphaFactor, blendDst: THREE.OneMinusConstantAlphaFactor });
  const copy = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), follow);
  copy.position.z = -0.5; // in front of `flat`, which looks down -Z from the origin
  let held = null, mid = null; // the box that the floor as shown stands for, and one that it follows

  return {
    mesh,
    // Is the floor as shown where a floor for `box` would be, or is there none yet?
    near(box) {
      const by = box.getSize(new THREE.Vector3()).length() * 0.002;
      return !held || [held, mid].every(b => b.min.distanceTo(box.min) <= by && b.max.distanceTo(box.max) <= by);
    },
    // Answers what puts the floor as shown back after a picture that drew its own.
    keep() {
      const was = held && [held.clone(), mid.clone()];
      return () => { if (was) [held, mid] = was; };
    },
    // Draws the shadow of what stands in `box`. Call when that changed. `share` below 1 goes only that far from
    // the last floor and shadow to the new ones, so that neither jumps: the floor follows a box that follows the
    // new one, and so starts and stops gently. An empty box lets the shadow go.
    update(box, share = 1) {
      if (box.isEmpty() && (!held || share >= 1)) return;
      if (!held || share >= 1) { held = box.clone(); mid = box.clone(); share = 1; }
      else {
        if (!box.isEmpty()) { mid.min.lerp(box.min, share); mid.max.lerp(box.max, share); }
        held.min.lerp(mid.min, share);
        held.max.lerp(mid.max, share);
      }
      box = held;
      const size = box.getSize(new THREE.Vector3()), center = box.getCenter(new THREE.Vector3());
      const side = Math.max(size.x, size.y, size.z * 0.5) * 1.6, height = Math.max(size.z, side * 0.1);
      mesh.position.set(center.x, center.y, box.min.z - side * 0.001);
      mesh.scale.set(side, side, 1);
      mesh.updateMatrixWorld();
      Object.assign(camera, { left: -side / 2, right: side / 2, top: side / 2, bottom: -side / 2, near: 0, far: height });
      camera.position.set(center.x, center.y, box.min.z - height * 0.001);
      camera.lookAt(center.x, center.y, box.max.z + 1);
      camera.updateProjectionMatrix();

      scene.overrideMaterial = depth;
      renderer.setRenderTarget(shadow);
      renderer.clear();
      renderer.render(scene, camera);
      scene.overrideMaterial = null;
      for (const reach of [2.2, 0.8]) {
        for (const [from, to, x, y] of [[shadow, half, reach, 0], [half, shadow, 0, reach]]) {
          blur.uniforms.map.value = from.texture;
          blur.uniforms.step.value.set(x / 512, y / 512);
          renderer.setRenderTarget(to);
          renderer.render(quad, flat);
        }
      }
      follow.blendAlpha = share;
      renderer.autoClear = false;
      renderer.setRenderTarget(soft);
      renderer.render(copy, flat);
      renderer.autoClear = true;
      renderer.setRenderTarget(null);
    },
    dispose() {
      shadow.dispose();
      half.dispose();
      soft.dispose();
    },
  };
}
