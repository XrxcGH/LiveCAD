// Draws many parts cheaply: one multi-draw batch for faces and one for edges, sharing geometry between
// copies. A part that needs its own material (see-through, colored faces, an open cut) leaves the batch.
import * as THREE from 'three';
import { geometryOf, lineGeometryOf } from './meshes.js';

// The same batching draws line segments when three.js is told these are lines.
class BatchedLines extends THREE.BatchedMesh {
  constructor(...args) {
    super(...args);
    Object.assign(this, { isMesh: false, isLine: true, isLineSegments: true });
  }
}

class Batch {
  constructor(group, Kind, material, geometryFor) {
    this.mesh = new Kind(64, 1024, 3072, material);
    this.mesh.frustumCulled = false;
    this.mesh.sortObjects = false;
    this.capacity = 64;
    this.geometryFor = geometryFor;
    this.ids = new Map(); // hash -> geometry id
    group.add(this.mesh);
  }

  // Makes room once for everything that is about to be added.
  reserve(meshes, instances) {
    const fresh = [...meshes].filter(m => !this.ids.has(m.hash)).map(m => this.geometryFor(m));
    const vertices = fresh.reduce((n, g) => n + g.getAttribute('position').count, 0);
    const indices = fresh.reduce((n, g) => n + (g.index?.count ?? 0), 0);
    const batch = this.mesh;
    if (vertices > batch.unusedVertexCount || indices > batch.unusedIndexCount) {
      batch.optimize();
      if (vertices > batch.unusedVertexCount || indices > batch.unusedIndexCount) {
        const grow = (size, free, need) => Math.ceil((size - free + need) * 1.3) + 64;
        batch.setGeometrySize(grow(batch._maxVertexCount, batch.unusedVertexCount, vertices), grow(batch._maxIndexCount, batch.unusedIndexCount, indices));
      }
    }
    if (instances > this.capacity) batch.setInstanceCount(this.capacity = Math.ceil(instances * 1.3));
  }

  add(mesh) {
    if (!this.ids.has(mesh.hash)) this.ids.set(mesh.hash, this.mesh.addGeometry(this.geometryFor(mesh)));
    return this.mesh.addInstance(this.ids.get(mesh.hash));
  }

  sweep(used) {
    for (const [hash, id] of this.ids) {
      if (used.has(hash)) continue;
      this.mesh.deleteGeometry(id);
      this.ids.delete(hash);
    }
  }
}

// The finish travels in the alpha of the batch's per-part color: metalness in tenths, then roughness.
const finishCode = (rough, metal) => Math.floor(metal * 10) + rough * 0.9;
// Set by the viewer: one over the distance of a long lens, so that reflections on a large flat face
// change gently across it even in an orthographic view. 0 in perspective, which does so by itself.
export const LENS = { value: 0 };
const LIGHTS = THREE.ShaderChunk.lights_fragment_begin.replace('vec3( 0, 0, 1 )', 'normalize( vec3( vViewPosition.xy * lens, 1.0 ) )');
// A flat face turned to the light in the default view is drawn in exactly its color, whatever its
// finish: the light is divided by what such a face (normal up and toward the eye) would receive. Other
// faces come out lighter or darker than that.
const CALIBRATE = `
  {
    // World up as this view sees it (the top face), held to views from above.
    vec3 up = normalize(vec3(0.0, max(viewMatrix[2].y, 0.0), max(viewMatrix[2].z, 0.4)));
    // Through a lens, mostly toward this pixel: a metal keeps its color across the frame, and a little shading.
    vec3 eye = isOrthographic ? vec3(0.0, 0.0, 1.0) : normalize(mix(vec3(0.0, 0.0, 1.0), geometryViewDir, 0.75));
    const vec3 luma = vec3(0.2126, 0.7152, 0.0722);
    PhysicalMaterial white = material;
    white.specularColorBlended = vec3(1.0);
    vec3 matte = getIBLIrradiance(up) * RECIPROCAL_PI;
    vec3 mirror = getIBLRadiance(eye, up, material.roughness);
    for (int i = 0; i < NUM_DIR_LIGHTS; i++) {
      vec3 light = directionalLights[i].color * saturate(dot(up, directionalLights[i].direction));
      matte += light * RECIPROCAL_PI;
      mirror += light * BRDF_GGX(directionalLights[i].direction, eye, up, white);
    }
    // A plastic keeps only a little of its sheen, or black would not stay black.
    outgoingLight = (totalDiffuse + totalSpecular * mix(0.3, 1.0, metalnessFactor)) / mix(dot(matte, luma), dot(mirror, luma), metalnessFactor)
      + totalEmissiveRadiance;
    // A fill that goes round with the camera: of its color as drawn, a side turned to the viewer shows
    // about 90%, the other side 75%, the top all of it. It only lifts, so highlights stay.
    vec3 world = viewMatrix[2].xyz;
    float facing = dot(normal, vec3(0.0, -world.z, world.y)), upward = dot(normal, world);
    float tone = mix(0.81 + 0.06 * facing - 0.11 * normal.x, 1.0, saturate(upward)) - 0.2 * saturate(-upward);
    // A metal is lifted less, so that its reflections stay.
    outgoingLight += 0.85 * (1.0 - 0.55 * metalnessFactor) * max(diffuseColor.rgb * pow(tone, 2.2) - outgoingLight, 0.0);
    // A soft gradient over metal, the way that its reflection of the lights already runs, so that a large face is not one flat tone.
    vec2 across = vViewPosition.xy * (lens > 0.0 ? lens : 1.0 / vViewPosition.z);
    outgoingLight *= 1.0 + 0.9 * metalnessFactor * (across.y - across.x);
    // Black anodize and black oxide would be one flat black: they are lifted a little, with a soft broad light from
    // the upper left and a fainter one from the right, so that a cylinder reads as round.
    float dark = 1.0 - smoothstep(0.03, 0.1, dot(diffuseColor.rgb, luma));
    float left = saturate(dot(normal, normalize(vec3(-0.5, -0.2, 0.84)))), right = saturate(dot(normal, normalize(vec3(0.75, -0.25, 0.61))));
    outgoingLight += dark * (0.004 + 0.012 * left * left + 0.08 * pow(left, 12.0) + 0.04 * pow(right, 20.0));
  }
`;
function batchMaterial(settings) {
  const material = new THREE.MeshStandardMaterial(settings);
  material.onBeforeCompile = shader => {
    shader.uniforms.lens = LENS;
    shader.fragmentShader = 'uniform float lens;\n' + shader.fragmentShader.replace('#include <lights_fragment_begin>', LIGHTS)
      .replace('#include <opaque_fragment>', CALIBRATE + '#include <opaque_fragment>');
    // Only a batch has a fourth channel, its finish. A part drawn alone has just its color.
    const when = code => `\n#if defined( USE_COLOR_ALPHA )\n  ${code}\n#endif`;
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <color_fragment>', '\n#if defined( USE_COLOR ) || defined( USE_COLOR_ALPHA )\n  diffuseColor.rgb *= vColor.rgb;\n#endif')
      .replace('#include <roughnessmap_fragment>', '#include <roughnessmap_fragment>' + when('roughnessFactor = fract(vColor.a) / 0.9;'))
      .replace('#include <metalnessmap_fragment>', '#include <metalnessmap_fragment>' + when('metalnessFactor = floor(vColor.a) / 10.0;'));
  };
  return material;
}
const SURFACE = { side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 };

// three.js frees a shader program with the last material that used it and compiles it again for the next, and the
// window stands still meanwhile. So the first of each kind that is done with is kept, and the others are freed.
export function keeper() {
  const kept = new Map();
  return material => {
    const kind = `${material.type} ${material.transparent} ${material.vertexColors} ${material.clippingPlanes?.length ?? 0}`;
    if (!kept.has(kind)) kept.set(kind, material);
    else if (kept.get(kind) !== material) material.dispose();
  };
}

export class Assembly {
  constructor(scene, { dashed = false } = {}) {
    this.group = new THREE.Group();
    scene.add(this.group);
    this.faceMaterial = batchMaterial(SURFACE);
    // The blend factors count only while the viewer draws a moving frame: one sample makes the lines darker than
    // the resting average of many, and at 0.9 of their strength they match it (two models, both themes).
    this.lineMaterial = dashed ? new THREE.LineDashedMaterial() : new THREE.LineBasicMaterial({ vertexColors: true,
      blendSrc: THREE.ConstantAlphaFactor, blendDst: THREE.OneMinusConstantAlphaFactor, blendAlpha: 0.9 });
    // three.js leaves batching out of its dashed shader.
    if (dashed) this.lineMaterial.onBeforeCompile = shader => {
      shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\n#include <batching_pars_vertex>')
        .replace('#include <begin_vertex>', '#include <batching_vertex>\n#include <begin_vertex>');
    };
    this.faces = new Batch(this.group, THREE.BatchedMesh, this.faceMaterial, geometryOf);
    this.lines = new Batch(this.group, BatchedLines, this.lineMaterial, lineGeometryOf);
    this.faces.mesh.layers.enable(1); // layer 1: casts the ground shadow
    this.slots = new Map(); // ref -> { hash, face, line, solo }
    this.free = keeper();
    this.parts = [];
  }

  // Swap in another set of parts, touching only what differs.
  show(parts) {
    this.parts = parts;
    const next = new Map(parts.map(p => [p.ref, p]));
    for (const [ref, slot] of this.slots) if (next.get(ref)?.mesh.hash !== slot.hash) this.remove(ref);
    const meshes = new Set(parts.map(p => p.mesh));
    this.faces.reserve(meshes, parts.length);
    this.lines.reserve(meshes, parts.length);
    for (const part of parts) {
      if (!this.slots.has(part.ref)) {
        this.slots.set(part.ref, { hash: part.mesh.hash, face: this.faces.add(part.mesh), line: part.mesh.lines.length ? this.lines.add(part.mesh) : null, solo: null });
      }
    }
    const used = new Set([...meshes].map(m => m.hash));
    this.faces.sweep(used);
    this.lines.sweep(used);
  }

  remove(ref) {
    const slot = this.slots.get(ref);
    this.faces.mesh.deleteInstance(slot.face);
    if (slot.line !== null) this.lines.mesh.deleteInstance(slot.line);
    this.drop(slot);
    this.slots.delete(ref);
  }

  drop(slot) {
    if (!slot.solo) return;
    const { mesh, front, lines } = slot.solo;
    mesh.geometry.dispose();
    this.free(mesh.material);
    // one that never showed has no program to keep
    if (front.visible) this.free(front.material);
    else front.material.dispose();
    lines.geometry.dispose();
    this.free(lines.material);
    this.group.remove(mesh, front, lines);
    slot.solo = null;
  }

  // Own copies of the buffers, so that disposing them frees nothing another part draws from.
  solo(part, slot) {
    if (slot.solo) return slot.solo;
    const { positions, normals, index, lines } = part.mesh;
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute('position', new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute('normal', new THREE.BufferAttribute(normals, 3));
    geometry.setAttribute('color', new THREE.BufferAttribute(new Float32Array(positions.length), 3));
    geometry.setIndex(new THREE.BufferAttribute(index, 1));
    const mesh = new THREE.Mesh(geometry, batchMaterial({ vertexColors: true, ...SURFACE }));
    // In the ground shadow a part counts for as much as it shows (light.js).
    const share = (material, value) => { if (material.uniforms?.share) { material.uniforms.share.value = value; material.uniformsNeedUpdate = true; } };
    mesh.onBeforeRender = (renderer, scene, camera, g, material) => share(material, mesh.material.opacity);
    mesh.onAfterRender = (renderer, scene, camera, g, material) => share(material, 1);
    // Only its depth, drawn first: a part that fades looks solid, and does not show its insides.
    const front = new THREE.Mesh(geometry, new THREE.MeshBasicMaterial({ colorWrite: false, transparent: true, ...SURFACE, polygonOffsetFactor: 1.5, polygonOffsetUnits: 4 }));
    const lineGeometry = new THREE.BufferGeometry().setAttribute('position', new THREE.BufferAttribute(lines, 3))
      .setAttribute('color', lineGeometryOf(part.mesh).getAttribute('color').clone());
    const segments = new THREE.LineSegments(lineGeometry, new THREE.LineBasicMaterial({ vertexColors: true }));
    for (const o of [mesh, front, segments]) { o.matrixAutoUpdate = false; this.group.add(o); }
    return slot.solo = { mesh, front, lines: segments, painted: '' };
  }

  // Fill a solo part's vertex colors: its own, then each colored face over it.
  paint(part, solo, base, faces) {
    const key = `${base} ${[...faces]}`;
    if (key === solo.painted) return;
    solo.painted = key;
    const attribute = solo.mesh.geometry.getAttribute('color'), color = new THREE.Color(base);
    const fill = v => attribute.setXYZ(v, color.r, color.g, color.b);
    for (let v = 0; v < attribute.count; v++) fill(v);
    for (const [f, css] of faces) {
      const face = part.mesh.faces[f];
      if (!face) continue;
      color.set(css);
      for (let i = face.start; i < face.start + face.count; i++) fill(part.mesh.index[i]);
    }
    attribute.needsUpdate = true;
  }

  // Edges are a very dark tone of the part, a little lighter than it on black parts. As a part gets
  // small on screen they soften toward its color. `pixels(part)` is its size on screen.
  fadeEdges(pixels) {
    for (const part of this.parts) {
      const slot = this.slots.get(part.ref);
      const covered = part.mesh.inked * part.mesh.across / Math.max(pixels(part), 1);
      const crisp = Math.min(1, Math.max(0, (0.45 - covered) / 0.3));
      const base = scratch.set(slot.color);
      const dark = base.r * 0.21 + base.g * 0.72 + base.b * 0.07 < 0.08;
      if (dark) ink.copy(base).lerp(white, 0.09);
      else ink.copy(base).multiplyScalar(0.05);
      const color = base.lerp(ink, 0.45 + 0.55 * crisp);
      if (slot.line !== null) this.lines.mesh.setColorAt(slot.line, color);
      slot.solo?.lines.material.color.copy(color);
    }
  }

  // One part's place, color and visibility. `alone` ({ opacity, faces, fading }) takes it out of the batch.
  style(part, { color, rough = 0.5, metal = 0 }, edgeColor, edges, alone) {
    const slot = this.slots.get(part.ref);
    const batched = part.visible && !alone;
    slot.color = color;
    this.faces.mesh.setMatrixAt(slot.face, part.world);
    scratch.set(color);
    this.faces.mesh.setColorAt(slot.face, rgba.set(scratch.r, scratch.g, scratch.b, finishCode(rough, metal)));
    this.faces.mesh.setVisibleAt(slot.face, batched);
    if (slot.line !== null) {
      this.lines.mesh.setMatrixAt(slot.line, part.world);
      this.lines.mesh.setColorAt(slot.line, scratch.set(edgeColor ?? color));
      this.lines.mesh.setVisibleAt(slot.line, batched);
    }
    if (!alone || !part.visible) return this.drop(slot);
    const solo = this.solo(part, slot);
    this.paint(part, solo, color, alone.faces);
    for (const o of [solo.mesh, solo.front, solo.lines]) { o.matrix.copy(part.world); o.matrixWorldNeedsUpdate = true; }
    // After the ground shadow (0): the depth of all that fades, then the parts.
    solo.front.visible = !!alone.fading;
    solo.front.renderOrder = 1;
    solo.mesh.renderOrder = solo.lines.renderOrder = alone.fading ? 2 : 0;
    const set = (material, opacity) => {
      const see = opacity < 1;
      if (material.transparent !== see || (material.clippingPlanes?.length ?? 0) !== alone.clip.length) material.needsUpdate = true;
      Object.assign(material, { opacity, transparent: see, depthWrite: !see, clippingPlanes: alone.clip });
    };
    set(solo.mesh.material, alone.opacity);
    set(solo.lines.material, alone.edgeOpacity);
    solo.mesh.material.visible = alone.fill;
    solo.lines.material.visible = edges;
    solo.lines.material.color.set(edgeColor ?? color);
    Object.assign(solo.mesh.material, { roughness: rough, metalness: metal });
    if (alone.opacity >= 1 || alone.fading) solo.mesh.layers.enable(1); else solo.mesh.layers.disable(1);
  }

  // What all batched parts share.
  material({ opacity = 1, fill = true, edges = true, edgeOpacity = 1, clip }) {
    const set = (material, value, visible) => {
      const see = value < 1;
      if (material.transparent !== see || (material.clippingPlanes?.length ?? 0) !== clip.length) material.needsUpdate = true;
      Object.assign(material, { opacity: value, transparent: see, depthWrite: !see, clippingPlanes: clip, visible });
    };
    set(this.faceMaterial, opacity, fill);
    set(this.lineMaterial, edgeOpacity, edges);
    if (opacity >= 1 && fill) this.faces.mesh.layers.enable(1); else this.faces.mesh.layers.disable(1);
  }
}
const scratch = new THREE.Color(), ink = new THREE.Color(), white = new THREE.Color(1, 1, 1), rgba = new THREE.Vector4();
