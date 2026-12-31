// Solid caps where the section plane cuts a closed part: the stencil method of three.js, part by part.
import * as THREE from 'three';
import { geometryOf, isClosed } from './meshes.js';

const stencil = (side, op, plane) => new THREE.MeshBasicMaterial({
  side, clippingPlanes: [plane], colorWrite: false, depthWrite: false, depthTest: false, stencilWrite: true,
  stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op,
});
const square = new THREE.PlaneGeometry(1, 1);
const gray = new THREE.Color('#8b919a');

// A muted tone of the part, with fine 45 degree hatching.
function capMaterial() {
  const material = new THREE.MeshBasicMaterial({
    stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc,
    stencilFail: THREE.ReplaceStencilOp, stencilZFail: THREE.ReplaceStencilOp, stencilZPass: THREE.ReplaceStencilOp,
  });
  material.onBeforeCompile = shader => {
    shader.fragmentShader = shader.fragmentShader.replace('#include <dithering_fragment>',
      '#include <dithering_fragment>\n if (mod(gl_FragCoord.x + gl_FragCoord.y, 7.0) < 1.2) gl_FragColor.rgb *= 0.6;');
  };
  return material;
}

export function createCaps(scene, plane) {
  const group = new THREE.Group();
  scene.add(group);
  const back = stencil(THREE.BackSide, THREE.IncrementWrapStencilOp, plane);
  const front = stencil(THREE.FrontSide, THREE.DecrementWrapStencilOp, plane);
  const pool = [];
  const size = new THREE.Vector3(), center = new THREE.Vector3();

  function make(i) {
    const item = { stencils: [new THREE.Mesh(undefined, back), new THREE.Mesh(undefined, front)], quad: new THREE.Mesh(square, capMaterial()) };
    item.stencils.forEach(m => { m.matrixAutoUpdate = false; m.renderOrder = i * 2 + 1; group.add(m); });
    item.quad.renderOrder = i * 2 + 2;
    group.add(item.quad);
    return item;
  }

  // Caps those of `parts` (each with its color) that the plane crosses; answers which are not closed.
  return (parts, colorOf) => {
    let used = 0;
    const open = new Set();
    for (const part of parts) {
      if (!plane.intersectsBox(part.worldBox)) continue;
      if (!isClosed(part.mesh)) { open.add(part); continue; }
      const item = pool[used] ??= make(used);
      used++;
      for (const mesh of item.stencils) {
        mesh.geometry = geometryOf(part.mesh);
        mesh.matrix.copy(part.world);
        mesh.matrixWorldNeedsUpdate = true;
        mesh.visible = true;
      }
      plane.projectPoint(part.worldBox.getCenter(center), item.quad.position);
      // The cap is seen from the side that was cut away.
      item.quad.lookAt(center.copy(item.quad.position).sub(plane.normal));
      item.quad.scale.setScalar(part.worldBox.getSize(size).length() * 1.1);
      item.quad.material.color.set(colorOf(part)).lerp(gray, 0.35).multiplyScalar(0.7);
      item.quad.visible = true;
    }
    for (const item of pool.slice(used)) item.stencils.concat(item.quad).forEach(m => { m.visible = false; });
    return open;
  };
}
