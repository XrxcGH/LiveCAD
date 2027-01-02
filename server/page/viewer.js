// The scene: draws the shared view of the shown build, and what it added and removed while comparing.
// For the rest of the page, besides what app.js calls: v.helpers (a group for origin and planes, never
// picked), v.studio (true: gradient and floor shadow, the look of films and pictures; then call v.apply),
// v.background(top, bottom) (null goes back to --canvas), v.triangles, v.frameMs. Colors come from CSS.
// v.stage(items, keep) shows other meshes in place of the parts not in `keep`, for steps.js; null ends that. With
// `held`, `keep` is instead the parts that do not show yet, for making.js.
import * as THREE from 'three';
import { TransformControls } from './vendor/TransformControls.js';
import { LineSegments2 } from './vendor/LineSegments2.js';
import { LineSegmentsGeometry } from './vendor/LineSegmentsGeometry.js';
import { LineMaterial } from './vendor/LineMaterial.js';
import { basis, vec } from './camera.js';
import { Assembly, keeper, LENS } from './assembly.js';
import { createCaps } from './section.js';
import { createGround, createLights, environment, halton, SOFT } from './light.js';
import { createRefiner } from './refine.js';
import { cast } from './pick.js';
import { faceGeometry, geometryOf } from './meshes.js';
import { splitRef, moveOf } from './refs.js';
import { placer } from './joints.js';

const FOV = 30, DEG = Math.PI / 180;
// Above this many triangles, frames are cheaper and there are fewer of them.
const HEAVY = 600_000;
// Pictures and films use this behind the model, whatever the window's theme.
export const STUDIO = { light: ['#f2f5f8', '#c2ccd8'], dark: ['#4b5561', '#22272d'] };
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const reduced = matchMedia('(prefers-reduced-motion: reduce)');

export function createViewer(canvas, onRender, onGizmo, onCut) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: false });
  renderer.localClippingEnabled = true;
  renderer.setClearColor('#000000', 0);
  const refiner = createRefiner(renderer);
  const scene = new THREE.Scene();
  const ortho = new THREE.OrthographicCamera(), persp = new THREE.PerspectiveCamera(FOV);
  scene.environment = environment(renderer);
  scene.environmentIntensity = 0.85;
  // A GPU reset or sleep can drop the context. three.js rebuilds its own state, but not what was set or drawn here.
  canvas.addEventListener('webglcontextrestored', () => {
    renderer.setClearColor('#000000', 0);
    scene.environment = environment(renderer);
    grounded = false;
    v.request();
  });
  const light = createLights(scene);
  const ground = createGround(renderer, scene);
  let grounded = false; // whether the ground shadow shows the model as it is now
  // In the window the floor follows softly: `sinking` is when it was last on its way, 0 at rest. `fresh`: the next
  // floor is there at once, as after another model or when Studio comes on.
  let sinking = 0, fresh = true;
  const helpers = new THREE.Group();
  scene.add(helpers);
  const main = new Assembly(scene), added = new Assembly(scene), removed = new Assembly(scene, { dashed: true });
  const stage = new Assembly(scene);
  let staged = null; // { items, keep, held }
  const overlays = new THREE.Group(), glows = new THREE.Group(), marks = new THREE.Group(), centerMark = new THREE.Group();
  scene.add(overlays, glows, marks, centerMark);
  const plane = new THREE.Plane();
  const caps = createCaps(scene, plane);
  const raycaster = new THREE.Raycaster();

  const v = {
    cam: { position: [300, -300, 300], target: [0, 0, 0], up: [0, 0, 1], height: 150, projection: 'orthographic' },
    model: null, diff: null, view: null, studio: false, ease: 1, hover: null, size: [1, 1], frameMs: 0, triangles: 0, helpers,
    // app.js answers with a part's color, opacity and face colors.
    lookOf: () => ({ color: '#b9c0ca', opacity: 1, faces: new Map() }),
  };
  let camera = ortho, queued = 0, faded = '', settle = 0, refining = 0, ratio = 1;

  const center = new THREE.Vector3(), extent = new THREE.Vector3();
  let radius = 100;

  function place(w, h) {
    const cam = v.cam, { f, u } = basis(cam), target = vec(cam.target);
    const box = v.model?.box;
    if (box && !box.isEmpty()) {
      box.getCenter(center);
      radius = Math.max(box.getSize(extent).length() / 2, 1e-3) * (1 + (v.view?.explode ?? 0) * 1.5);
    } else {
      center.copy(target);
      radius = cam.height;
    }
    // Kept tight around the model: the occlusion reads depth.
    const reach = radius * 3 + center.distanceTo(target);
    camera = cam.projection === 'perspective' ? persp : ortho;
    const fov = cam.fov ?? FOV;
    const dist = camera === persp ? cam.height / 2 / Math.tan(fov * DEG / 2) : Math.max(reach, cam.height * 2);
    camera.position.copy(target).addScaledVector(f, -dist);
    camera.up.copy(u);
    camera.lookAt(target);
    if (camera === persp) Object.assign(persp, { fov, aspect: w / h, near: Math.max(dist - reach, dist / 500), far: dist + reach });
    else Object.assign(ortho, { left: -cam.height * w / h / 2, right: cam.height * w / h / 2, top: cam.height / 2, bottom: -cam.height / 2, near: 0, far: dist + reach });
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    if (gizmo) gizmo.camera = camera;
  }

  // Wireframe and translucent views are read by their edges, so those keep the ink apply() gave them.
  function fade(h) {
    const view = v.view;
    if (!view || view.mode === 'wireframe' || view.mode === 'xray') return;
    const key = camera === ortho ? `${v.cam.height} ${h}` : `${v.cam.position} ${v.cam.target} ${h}`;
    if (key === faded) return;
    faded = key;
    const ppm = h / v.cam.height, lens = h / (2 * Math.tan((v.cam.fov ?? FOV) * DEG / 2));
    const pixels = part => part.mesh.across * (camera === ortho ? ppm : lens / camera.position.distanceTo(part.center)) / ratio;
    main.fadeEdges(pixels);
    stage.fadeEdges(pixels);
    for (const item of stage.parts) {
      if (item.flat) stage.lines.mesh.setColorAt(stage.slots.get(item.ref).line, inkOn());
      // So are the thin edges of a ghost: a dark tone of its part is lost on a dark background.
      if (item.quiet) stage.slots.get(item.ref).solo?.lines.material.color.copy(inkOn());
    }
  }

  // An outline has no faces to stand out against, so it takes what is read on the background.
  const inkOn = () => new THREE.Color(new THREE.Color(painted.split(' ')[0]).getHSL({}).l < 0.3 ? '#eef1f4' : '#1e242b');

  // The staged meshes, where their parts are now. A section does not cut them.
  function dress() {
    const wire = v.view.mode === 'wireframe', xray = v.view.mode === 'xray', edges = v.view.mode !== 'plain';
    const items = staged.items.map(({ part, mesh, matrix, flat, quiet, box, opacity = 1 }) => ({ ref: part.ref, mesh, flat, quiet, opacity, of: part,
      world: part.world.clone().multiply(matrix), center: box.getCenter(new THREE.Vector3()), visible: true }));
    stage.show(items);
    stage.material({ opacity: xray ? 0.3 : 1, fill: !wire, edges: edges || items.some(i => i.flat), clip: [] });
    for (const item of items) {
      // See-through and colored faces too while it is made; the face numbers are those of the finished shape.
      const look = v.lookOf(item.of), faces = item.mesh === item.of.mesh ? look.faces : new Map();
      // A part that is not made yet is quiet: see-through, with thin edges.
      const alone = item.quiet ? { opacity: 0.14, edgeOpacity: 0.3, faces: new Map(), fill: !wire, clip: [] }
        : !item.flat && !wire && (look.opacity < 1 || item.opacity < 1 || faces.size)
          ? { opacity: look.opacity * item.opacity * (xray ? 0.3 : 1), edgeOpacity: item.opacity, faces, fill: true, clip: [] } : null;
      stage.style(item, look, item.flat || item.quiet ? inkOn() : wire || xray ? css('--ink') : null, edges, alone);
      if (item.flat) stage.faces.mesh.setVisibleAt(stage.slots.get(item.ref).face, false);
    }
  }

  // `items`: { part, mesh, matrix, flat, box }, the box in the world. The same `keep` again only moves them.
  v.stage = (items, keep, held = false) => {
    if (!items && !staged) return;
    const same = !!items && staged?.keep === keep;
    staged = items && { items, keep, held };
    faded = '';
    grounded = false;
    if (!items) stage.show([]);
    if (!same) clear(glows);
    if (!same) { if (v.view) v.apply(v.view); }
    else { dress(); v.request(); }
  };
  v.staged = () => staged;
  // The staged parts that are drawn with a material of their own.
  v.stagedAlone = () => stage.parts.filter(p => stage.slots.get(p.ref)?.solo).map(p => p.ref);

  // Draws the scene into the current target. `sample` is null while moving, else 0, 1, 2 …
  function scenery(w, h, sample) {
    place(w, h);
    const { f, r, u } = basis(v.cam);
    ground.mesh.visible = v.studio && !!v.model?.parts.length;
    light(f, r, u, center);
    // The soft boxes go round with the camera, so that a highlight stays where the eye expects it.
    scene.environmentRotation.set(0, 0, Math.atan2(r.y, r.x));
    LENS.value = camera === ortho ? 1 / (v.cam.height * 2.2) : 0;
    if (sample !== null) camera.setViewOffset(w, h, halton(sample, 2) - 0.5, halton(sample, 3) - 0.5, w, h);
    renderer.render(scene, camera);
    if (sample !== null) camera.clearViewOffset();
  }

  const pixelsOf = () => [canvas.width, canvas.height];
  function shade() {
    if (!v.studio || !v.model?.parts.length) { [fresh, sinking] = [true, 0]; return; }
    if (grounded) return;
    const box = new THREE.Box3();
    // A part that glides in or out does not drag the floor with it: it counts where it comes to rest.
    for (const part of v.model.parts) {
      if (part.visible) box.union(part.glide ? part.worldBox.clone().translate(part.glide.clone().negate()) : part.worldBox);
    }
    for (const item of staged?.items ?? []) box.union(item.box);
    let share = v.ease; // a film says for itself how far each frame goes
    if (!v.manual) {
      const now = performance.now();
      // By the time since the last frame, and no more than a tenth of a second of it: a page that stood still goes on
      // from where it was.
      const passed = sinking ? Math.min(0.1, (now - sinking) / 1000) : 1 / 60;
      share = fresh || reduced.matches || box.isEmpty() || ground.near(box) ? 1 : 1 - Math.exp(-passed / SOFT);
      sinking = share < 1 ? now : 0;
      if (!box.isEmpty()) fresh = false;
    }
    ground.update(box, share);
    grounded = !sinking;
  }
  // The next floor is there at once: another model was opened.
  v.cutFloor = () => { fresh = true; grounded = false; };
  function quick() {
    const [w, h] = pixelsOf();
    refiner.size(w, h);
    shade();
    place(w, h);
    fade(h);
    // shortcut: the lines of a part that is drawn alone keep their full strength; these are few.
    const ink = main.lineMaterial, { opacity } = ink;
    if (ink.transparent) ink.opacity *= ink.blendAlpha; else ink.blending = THREE.CustomBlending;
    refiner.quick(() => scenery(w, h, null), v.triangles <= HEAVY, camera, reach());
    Object.assign(ink, { blending: THREE.NormalBlending, opacity });
  }
  function sample(n) {
    const [w, h] = pixelsOf();
    refiner.size(w, h);
    if (!n) { shade(); place(w, h); fade(h); }
    refiner.add(() => scenery(w, h, n), n, camera, reach());
  }
  // Where parts meet: about a hundredth of the view, less when zoomed far out.
  const reach = () => Math.min(v.cam.height * 0.018, radius * 0.07);
  // The finished picture, all at once: for shots and films, which cannot wait for animation frames.
  function still(samples) {
    for (let n = 0; n < samples; n++) sample(n);
    refiner.show();
  }

  function stopRefining() {
    cancelAnimationFrame(refining);
    clearTimeout(settle);
  }
  // Adds samples in the background, a few per frame, and shows the average once it is smooth enough.
  const full = () => v.triangles > HEAVY ? 12 : 24;
  function refine() {
    const samples = full();
    let n = 0;
    const step = () => {
      const start = performance.now();
      do sample(n++); while (n < samples && performance.now() - start < 24);
      if (n >= 8) refiner.show();
      if (n < samples) refining = requestAnimationFrame(step);
      else onRender();
    };
    refining = requestAnimationFrame(step);
  }

  v.request = () => {
    if (v.manual) return;
    stopRefining();
    queued ||= requestAnimationFrame(() => {
      queued = 0;
      const start = performance.now();
      quick();
      v.frameMs = performance.now() - start;
      onRender();
      stopRefining();
      if (sinking) v.request(); // until the floor rests
      else settle = setTimeout(refine, 120);
    });
  };

  v.resize = () => {
    const { clientWidth: w, clientHeight: h } = canvas.parentElement;
    if (!w || !h) return;
    v.size = [w, h];
    ratio = Math.min(devicePixelRatio, 1.5);
    renderer.setPixelRatio(ratio);
    renderer.setSize(w, h, false);
    v.request();
  };

  let fixed = null, painted = '';
  const dark = () => document.documentElement.dataset.theme === 'dark';
  function paint() {
    const flat = css('--canvas') || '#ffffff';
    const [top, bottom] = fixed ?? (v.studio ? STUDIO[dark() ? 'dark' : 'light'] : [flat, flat]);
    if (`${top} ${bottom}` === painted) return;
    painted = `${top} ${bottom}`;
    refiner.background(top, bottom);
  }
  v.theme = () => {
    if (v.view) v.apply(v.view);
    else { paint(); v.request(); }
  };
  v.background = (top, bottom) => { fixed = top ? [top, bottom ?? top] : null; v.theme(); };

  // One finished frame at a given size, on this viewer's canvas. For films.
  v.frameAt = (w, h, samples = full() / 2) => {
    if (canvas.width !== w || canvas.height !== h) {
      v.size = [w, h];
      renderer.setPixelRatio(1);
      renderer.setSize(w, h, false);
      faded = '';
    }
    still(samples);
    return canvas;
  };
  v.floor = () => ground.mesh.position.z;
  // The newest shader program, by number: a frame that compiles one raises it.
  v.programs = () => Math.max(0, ...renderer.info.programs.map(p => p.id));
  v.lost = () => renderer.getContext().isContextLost();
  v.dispose = () => {
    stopRefining();
    main.show([]);
    stage.show([]);
    gizmo.dispose();
    ground.dispose();
    refiner.dispose();
    scene.environment.dispose();
    renderer.dispose();
    renderer.forceContextLoss();
  };

  // Where a point of the model lands, in CSS pixels of a w by h picture; `part` adds its explode and move.
  v.project = (point, part, [w, h] = v.size) => {
    const p = vec(point);
    if (part) p.applyMatrix4(part.pose);
    p.project(camera);
    return { x: (p.x + 1) / 2 * w, y: (1 - p.y) / 2 * h };
  };

  const keep = point => !v.view?.section || plane.distanceToPoint(point) >= -1e-6;
  const mmPerPixel = t => v.cam.height / v.size[1] * (camera === persp ? t * 2 * Math.tan(FOV * DEG / 2) / v.cam.height : 1);
  function rayAt(x, y) {
    raycaster.setFromCamera(new THREE.Vector2(x / v.size[0] * 2 - 1, 1 - y / v.size[1] * 2), camera);
    return raycaster.ray;
  }

  // What the ray meets. Where the first face of a cut part shows its inside, the hatched cap is what is
  // seen there: that is the part, at the cut, not the face behind it.
  let capped = new Set();
  function hits(ray, tolerance) {
    const found = cast(v.model?.parts ?? [], ray, keep, tolerance), first = new Set();
    found.faces.forEach((h, i) => {
      if (first.has(h.part)) return;
      first.add(h.part);
      const t = h.inside && capped.has(h.part) ? ray.distanceToPlane(plane) : null;
      if (t !== null) found.faces[i] = { part: h.part, kind: 'part', t, point: ray.at(t, new THREE.Vector3()).applyMatrix4(h.part.pose.clone().invert()).toArray() };
    });
    found.faces.sort((p, q) => p.t - q.t);
    return found;
  }

  // Everything under the pointer for a filter, nearest first; the first one is what a click means.
  v.pick = (x, y, filter) => {
    if (!v.model) return [];
    const { faces, edges } = hits(rayAt(x, y), filter === 'part' || filter === 'face' ? null : t => mmPerPixel(t) * 6);
    const seeThrough = v.view?.mode === 'wireframe' || v.view?.mode === 'xray';
    const front = faces[0];
    const seen = e => seeThrough || !front || e.t <= front.t + mmPerPixel(e.t) * 8;
    edges.sort((p, q) => seen(q) - seen(p) || p.off - q.off);
    const list = filter === 'edge' ? edges : filter === 'auto' ? [...edges.filter(seen).slice(0, 1), ...faces] : faces;
    const out = new Map();
    for (const h of list) {
      const ref = filter === 'part' || h.kind === 'part' ? h.part.ref : `${h.part.ref}#${h.kind}${h.index + 1}`;
      if (!out.has(ref)) out.set(ref, { ref, part: h.part, point: h.point });
    }
    return [...out.values()];
  };

  // Is this point of a part behind something, from where the camera is?
  v.behind = (point, part) => {
    const world = vec(point);
    if (part) world.applyMatrix4(part.pose);
    const ndc = world.clone().project(camera);
    raycaster.setFromCamera(new THREE.Vector2(ndc.x, ndc.y), camera);
    const t = world.clone().sub(raycaster.ray.origin).dot(raycaster.ray.direction);
    const front = hits(raycaster.ray, null).faces[0];
    return !keep(world) || !!front && front.t < t - mmPerPixel(t) * 3;
  };

  // ---- Highlight, selection, hover ----

  const free = keeper();
  const clear = group => {
    for (const o of group.children) {
      if (!o.userData.shared) o.geometry.dispose();
      free(o.material);
    }
    group.clear();
  };
  const at = (object, part, order) => {
    object.matrixAutoUpdate = false;
    object.matrix.copy(part.world);
    object.renderOrder = order;
    return object;
  };
  const fill = (color, opacity, order, clip) => new THREE.MeshBasicMaterial({
    color, opacity, transparent: true, depthWrite: false, side: THREE.DoubleSide, clippingPlanes: clip,
    polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -order,
  });
  function thick(group, part, positions, color, width, through, order, clip) {
    if (!positions.length) return;
    const line = new LineSegments2(new LineSegmentsGeometry().setPositions(positions),
      new LineMaterial({ color, linewidth: width, depthTest: !through, clippingPlanes: clip }));
    group.add(at(line, part, order));
  }

  // One ref drawn over the part's own colors.
  function mark(group, part, ref, color, { opacity, width, order }, clip) {
    const { kind, index } = splitRef(ref);
    const mesh = part.mesh;
    if (kind === 'edge') {
      const edge = mesh.edges[index];
      if (edge) thick(group, part, mesh.lines.subarray(edge.start, edge.start + edge.count), color, width + 1.5, true, order, clip);
      return;
    }
    const face = kind === 'face' ? mesh.faces[index] : null;
    if (kind === 'face' && !face) return;
    const geometry = face ? faceGeometry(mesh, face) : geometryOf(mesh);
    if (opacity > 0) {
      const body = at(new THREE.Mesh(geometry, fill(color, opacity, order, clip)), part, order);
      body.userData.shared = !face;
      group.add(body);
    }
    if (face) {
      const outline = new THREE.EdgesGeometry(geometry, 30);
      thick(group, part, outline.getAttribute('position').array, color, width, false, order, clip);
      outline.dispose();
      if (!(opacity > 0)) geometry.dispose();
    } else thick(group, part, mesh.lines, color, width, false, order, clip);
  }

  const clipping = () => v.view?.section ? [plane] : [];

  v.overlay = () => {
    clear(overlays);
    const view = v.view;
    if (!view || !v.model) return;
    const each = (ref, color, how) => {
      const part = v.model.byRef.get(splitRef(ref).part);
      if (part?.visible) mark(overlays, part, ref, color, how, clipping());
    };
    const probe = document.createElement('canvas').getContext('2d');
    for (const [ref, color] of Object.entries(view.highlight)) {
      // The canvas turns any CSS color into one three.js reads; an invalid one stays at the fallback.
      probe.fillStyle = '#e8a33d';
      probe.fillStyle = color;
      each(ref, probe.fillStyle.startsWith('#') ? probe.fillStyle : '#e8a33d', { opacity: 0.7, width: 2, order: 4 });
    }
    // shortcut: past 300 selected parts only the first are tinted; batch the overlay if that is ever wanted.
    // While a color is being chosen only the outline is drawn, so that the color shows.
    view.selection.slice(0, 300).forEach(ref => each(ref, css('--select') || '#e67a00', { opacity: v.outlineOnly ? 0 : 0.28, width: 2, order: 3 }));
    // Hover is a thin outline only.
    if (v.hover && !view.selection.includes(v.hover)) each(v.hover, css('--part-hover') || '#f2a65a', { opacity: 0, width: 1.5, order: 5 });
    v.request();
  };

  v.setHover = ref => {
    if (ref === v.hover) return;
    v.hover = ref;
    v.overlay();
  };

  // Changed parts light up for a moment after a build.
  let fading = 0;
  v.glow = (refs, still) => {
    cancelAnimationFrame(fading);
    clearTimeout(fading);
    clear(glows);
    for (const ref of refs.slice(0, 200)) {
      const part = v.model?.byRef.get(splitRef(ref).part);
      if (part?.visible) mark(glows, part, ref, css('--accent'), { opacity: 0.5, width: 2.5, order: 6 }, clipping());
    }
    if (!glows.children.length) return;
    v.request();
    const done = () => { clear(glows); v.request(); };
    if (still || document.hidden) { fading = setTimeout(done, 1500); return; }
    const start = performance.now();
    const step = now => {
      const left = 1 - (now - start) / 1600;
      if (left <= 0) return done();
      for (const o of glows.children) { o.material.transparent = true; o.material.opacity = (o.isLineSegments2 ? 1 : 0.5) * left; }
      v.request();
      fading = requestAnimationFrame(step);
    };
    fading = requestAnimationFrame(step);
  };

  // ---- Place and style ----

  // Where the joints, explode, and a previewed move put a part.
  function pose(part, view, center, joint) {
    const move = moveOf(view, part.ref), middle = part.center.clone();
    if (joint) middle.applyMatrix4(joint);
    part.offset.copy(part.center).sub(center).multiplyScalar(view.explode * 1.5);
    const shift = part.offset.clone();
    if (move) shift.add(vec(move.position));
    const glide = v.effects?.get(part.ref)?.offset;
    // its way is found in the axes of the part as built: it turns with what the part is on
    part.glide = glide && (joint ? glide.clone().applyMatrix3(new THREE.Matrix3().setFromMatrix4(joint)) : glide);
    if (glide) shift.add(part.glide);
    const q = new THREE.Quaternion();
    if (move) q.setFromEuler(new THREE.Euler(...move.rotation.map(d => d * DEG), 'XYZ'));
    part.pose.compose(middle.clone().sub(middle.applyQuaternion(q)).add(shift), q, new THREE.Vector3(1, 1, 1));
    if (joint) part.pose.multiply(joint);
    part.world.multiplyMatrices(part.pose, part.base);
    part.inverse.copy(part.world).invert();
    part.worldBox.copy(part.bbox).applyMatrix4(part.pose);
  }

  // Where a point of a part lands with the joints in another pose. The part is left there until the next apply().
  v.landing = (point, part, joints) => {
    pose(part, v.view, v.model.box.getCenter(new THREE.Vector3()), placer(v.model.joints, { pose: joints })(part.ref, part.info.joint));
    return v.project(point, part);
  };

  function styleDiff(assembly, view, center, color, opacity, clip) {
    const edge = new THREE.Color(color).multiplyScalar(0.55).getStyle();
    assembly.material({ opacity, clip });
    for (const part of assembly.parts) {
      part.visible = !view.hidden.includes(part.ref);
      pose(part, view, center);
      assembly.style(part, { color }, edge, true, null);
    }
  }

  v.apply = view => {
    v.view = view;
    faded = '';
    grounded = false;
    paint();
    const clip = [];
    if (view.section) {
      const { axis, offset, flip } = view.section;
      plane.normal.set(0, 0, 0)[axis] = flip ? 1 : -1;
      plane.constant = flip ? -offset : offset;
      clip.push(plane);
    }
    const comparing = view.compare > 0 && !!v.diff;
    const box = v.model?.box;
    const center = box && !box.isEmpty() ? box.getCenter(new THREE.Vector3()) : new THREE.Vector3();
    const wire = view.mode === 'wireframe', xray = view.mode === 'xray';
    // Elsewhere each part's edges take its own tone, set by fade().
    const edgeColor = wire || xray ? css('--ink') : null;
    const accent = new THREE.Color(css('--accent'));
    const hidden = new Set(view.hidden), ghosts = new Set(view.ghost);
    const looks = new Map();
    // Two builds are compared as built. A simulation says for itself where everything is.
    const placeOf = placer(v.model?.joints ?? new Map(), comparing ? {} : v.placed ?? view);
    for (const part of v.model?.parts ?? []) {
      part.visible = !staged ? !hidden.has(part.ref) : staged.held ? !staged.keep.has(part.ref) && !hidden.has(part.ref) : staged.keep.has(part.ref);
      part.ghost = ghosts.has(part.ref);
      pose(part, view, center, placeOf(part.ref, part.info.joint));
      // Playback and films outline what changed, and move and fade what comes and goes.
      const look = v.lookOf(part), effect = v.effects?.get(part.ref);
      if (effect) {
        looks.set(part, { ...look, fading: effect.opacity ?? 1, edge: effect.glow ? accent : null });
        if (effect.hidden) part.visible = false;
      } else looks.set(part, look);
    }
    // Many parts fading at once are tinted toward the background: each see-through part costs a draw call.
    const few = (v.effects ? [...v.effects.values()].filter(e => e.opacity !== undefined).length : 0) <= 60;
    if (!few) {
      const back = renderer.getClearColor(new THREE.Color());
      for (const [part, look] of looks) {
        if (look.fading !== undefined) looks.set(part, { ...look, fading: 1, color: back.clone().lerp(new THREE.Color(look.color), look.fading).getStyle() });
      }
    }
    const solid = part => part.visible && !part.ghost && !wire && !xray && !comparing && looks.get(part).opacity >= 1 && !(looks.get(part).fading < 1);
    const cut = view.section ? (v.model?.parts ?? []).filter(solid) : [];
    // A selected part is often all cap where it is cut, so the cap takes the selection's color.
    const picked = new Set(view.selection);
    const open = caps(cut, part => picked.has(part.ref) ? css('--select') : looks.get(part).color);
    capped = new Set(cut.filter(part => !open.has(part)));
    const see = comparing ? 0.2 : xray ? 0.3 : 1;
    const lineOpacity = comparing ? 0.3 : 1;
    main.material({ opacity: see, fill: !wire, edges: view.mode !== 'plain', edgeOpacity: lineOpacity, clip });
    for (const part of main.parts) {
      const look = looks.get(part);
      const fading = look.fading ?? 1;
      const opacity = (part.ghost ? 0.14 : look.opacity) * see * fading;
      // Its own material: see-through, colored faces, or cut open and unable to take a cap.
      const alone = part.ghost || look.opacity < 1 || fading < 1 || look.faces.size || open.has(part)
        ? { opacity, edgeOpacity: part.ghost ? 0.3 : lineOpacity * fading, faces: look.faces, fill: !wire, clip,
          fading: fading < 1 && !part.ghost && look.opacity * see >= 1 && !clip.length } : null;
      main.style(part, look, edgeColor ?? (look.edge ? look.edge.getStyle() : null), view.mode !== 'plain', alone);
    }
    added.group.visible = removed.group.visible = comparing && !staged;
    marks.visible = centerMark.visible = helpers.visible = !staged || staged.held;
    if (staged) dress();
    if (comparing) {
      const c = view.compare;
      styleDiff(added, view, center, css('--added'), 1 - 0.85 * c, clip);
      styleDiff(removed, view, center, css('--removed'), 0.15 + 0.85 * c, clip);
    }
    v.triangles = (v.model?.parts ?? []).reduce((n, p) => n + (p.visible ? p.mesh.index.length / 3 : 0), 0);
    syncGizmo();
    v.overlay();
    v.request();
  };

  // ---- What is shown ----

  v.setModel = model => {
    clear(overlays);
    clear(glows);
    v.model = model;
    staged = null;
    stage.show([]);
    main.show(model?.parts ?? []);
    faded = '';
  };
  v.setDiff = model => {
    v.diff = model;
    added.show(model?.parts.filter(p => p.side === 'added') ?? []);
    removed.show(model?.parts.filter(p => p.side === 'removed') ?? []);
    const size = model && !model.box.isEmpty() ? model.box.getSize(new THREE.Vector3()).length() : 100;
    Object.assign(removed.lineMaterial, { dashSize: size / 120, gapSize: size / 160 });
  };

  v.boxOf = refs => {
    const box = new THREE.Box3();
    for (const part of v.model?.parts ?? []) {
      const named = refs.some(r => { const p = splitRef(r).part; return part.ref === p || part.ref.startsWith(p + '/'); });
      // also a part that is not made yet
      const there = part.visible || staged?.held && staged.keep.has(part.ref) && !v.view.hidden.includes(part.ref);
      if (refs.length ? named : there) box.union(part.worldBox);
    }
    return box;
  };

  // Dimension line between two points, drawn over the model; null removes it.
  v.dimension = points => {
    for (const o of marks.children) { o.geometry.dispose(); o.material.dispose(); }
    marks.clear();
    if (points) {
      const geometry = new THREE.BufferGeometry().setFromPoints(points.map(vec));
      const color = css('--select') || '#e67a00';
      const line = new THREE.Line(geometry, new THREE.LineBasicMaterial({ color, depthTest: false, transparent: true }));
      const ends = new THREE.Points(geometry.clone(), new THREE.PointsMaterial({ color, size: 7, sizeAttenuation: false, depthTest: false, transparent: true }));
      line.renderOrder = ends.renderOrder = 10;
      marks.add(line, ends);
    }
    v.request();
  };

  // The center of mass symbol, drawn over everything; null removes it.
  const symbol = Object.assign(document.createElement('canvas'), { width: 64, height: 64 });
  const pen = symbol.getContext('2d');
  for (let q = 0; q < 4; q++) {
    pen.fillStyle = q % 2 ? '#ffffff' : '#111111';
    pen.beginPath();
    pen.moveTo(32, 32);
    pen.arc(32, 32, 28, q * Math.PI / 2, (q + 1) * Math.PI / 2);
    pen.fill();
  }
  pen.lineWidth = 4;
  pen.beginPath();
  pen.arc(32, 32, 28, 0, Math.PI * 2);
  pen.stroke();
  const symbolMaterial = new THREE.PointsMaterial({ map: new THREE.CanvasTexture(symbol), sizeAttenuation: false, depthTest: false, transparent: true });
  symbolMaterial.map.colorSpace = THREE.SRGBColorSpace;
  v.center = point => {
    for (const o of centerMark.children) o.geometry.dispose();
    centerMark.clear();
    if (point) {
      const dot = new THREE.Points(new THREE.BufferGeometry().setFromPoints([vec(point)]), symbolMaterial);
      dot.renderOrder = 11;
      centerMark.add(dot);
    }
    symbolMaterial.size = 18 * Math.min(devicePixelRatio, 2);
    v.request();
  };

  // ---- Handles: a stand-in object at the center of the part to move, or on the cut, carries the drag ----

  const proxy = new THREE.Object3D();
  scene.add(proxy);
  const gizmo = new TransformControls(ortho, canvas);
  const helper = gizmo.getHelper();
  scene.add(helper);
  gizmo.size = 0.8;
  let moving = null;
  gizmo.addEventListener('change', () => v.request());
  gizmo.addEventListener('objectChange', () => {
    const round = x => Math.round(x * 100) / 100 || 0;
    if (!moving) {
      const { axis } = v.view.section, [min, max] = v.cutRange();
      return onCut(proxy.position[axis] = Math.min(max, Math.max(min, round(proxy.position[axis]))));
    }
    const position = proxy.position.clone().sub(moving.center).sub(moving.offset);
    onGizmo(moving.ref, {
      position: position.toArray().map(round),
      rotation: [proxy.rotation.x, proxy.rotation.y, proxy.rotation.z].map(r => round(r / DEG)),
    });
  });
  v.gizmo = gizmo;
  v.gizmoRef = null;
  v.cutRange = () => null; // app.js answers [min, max] while an arrow pulls the section along its axis
  function syncGizmo() {
    const part = v.gizmoRef && v.model?.byRef.get(v.gizmoRef), cut = v.cutRange() && v.model && v.view.section;
    moving = part?.visible ? part : null;
    if (!moving && !cut) { gizmo.detach(); return; }
    for (const axis of 'XYZ') gizmo[`show${axis}`] = !!moving || axis.toLowerCase() === cut.axis;
    if (!moving) gizmo.setMode('translate');
    if (!gizmo.dragging) {
      if (moving) {
        const move = moveOf(v.view, part.ref);
        proxy.position.copy(part.center).add(part.offset);
        if (move) proxy.position.add(vec(move.position));
        proxy.quaternion.setFromRotationMatrix(part.pose);
      } else {
        // Of all that the person sees: parts in the colors of their stress are hidden here and drawn on their own.
        const { hidden } = v.view.of ?? v.view, box = new THREE.Box3();
        for (const p of v.model.parts) if (!hidden.includes(p.ref)) box.union(p.worldBox);
        box.getCenter(proxy.position)[cut.axis] = cut.offset;
        proxy.quaternion.identity();
      }
      proxy.updateMatrixWorld();
    }
    if (gizmo.object !== proxy) gizmo.attach(proxy);
  }

  // The finished picture at the asked size, now: a hidden page gets no animation frames.
  v.shot = (w, h, over) => {
    stopRefining();
    const hover = v.hover, was = v.studio;
    if (hover) v.setHover(null);
    const shownGizmo = helper.visible;
    helper.visible = false;
    renderer.setPixelRatio(1);
    renderer.setSize(w, h, false);
    ratio = 1;
    v.studio = true;
    paint();
    faded = '';
    // A picture has the floor at rest, and the window's goes on from where it was.
    const floor = ground.keep(), unseen = fresh;
    [grounded, fresh] = [false, true];
    still(full());
    floor();
    [grounded, fresh] = [false, unseen];
    const out = Object.assign(document.createElement('canvas'), { width: w, height: h });
    const ctx = out.getContext('2d');
    ctx.drawImage(canvas, 0, 0);
    over(ctx);
    const url = out.toDataURL('image/png');
    helper.visible = shownGizmo;
    v.studio = was;
    paint();
    faded = '';
    v.resize();
    // A hidden page gets no frame from resize(), so draw the window's picture here.
    quick();
    if (hover) v.setHover(hover);
    return url;
  };

  v.theme();
  return v;
}
