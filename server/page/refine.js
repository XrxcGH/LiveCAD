// Puts the picture on the canvas: one quick frame, or many slightly different ones averaged, which
// smooths edges and darkens where parts meet. Color is tone mapped here and laid over the background.
import * as THREE from 'three';
import { halton } from './light.js';

const vertex = 'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }';

export function createRefiner(renderer) {
  const target = samples => new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples, stencilBuffer: true });
  // A lone frame is multisampled; the frames that are averaged are smoothed by their jitter, and are
  // several times cheaper without.
  const lone = target(4), sample = target(0);
  for (const to of [lone, sample]) {
    to.depthTexture = new THREE.DepthTexture(1, 1, THREE.UnsignedInt248Type);
    to.depthTexture.format = THREE.DepthStencilFormat;
  }
  const sum = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, depthBuffer: false });
  const camera = new THREE.OrthographicCamera();
  const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2));
  const occlusion = { radius: { value: 1 }, turn: { value: 0 }, projection: { value: new THREE.Matrix4() }, back: { value: new THREE.Matrix4() } };
  // Adds one frame to the average, darkened where nearby surfaces stand above it. The reach is short
  // and measured in the model, so a flat face stays clean. Each frame turns the pattern a step.
  const blend = new THREE.ShaderMaterial({
    uniforms: { map: { value: null }, depth: { value: null }, ...occlusion },
    vertexShader: vertex,
    fragmentShader: `uniform sampler2D map; uniform highp sampler2D depth; uniform float radius; uniform float turn;
      uniform mat4 projection; uniform mat4 back; varying vec2 vUv;
      vec3 at(vec2 uv) {
        vec4 p = back * vec4(vec3(uv, texture2D(depth, uv).x) * 2.0 - 1.0, 1.0);
        return p.xyz / p.w;
      }
      // The shorter of the two steps, so that the normal does not reach across an edge.
      vec3 step3(vec3 p, vec2 d) {
        vec3 a = at(vUv + d) - p, b = p - at(vUv - d);
        return abs(a.z) < abs(b.z) ? a : b;
      }
      void main() {
        vec4 color = texture2D(map, vUv);
        float z = texture2D(depth, vUv).x;
        float open = 1.0, rim = 0.0;
        if (z < 1.0 && radius > 0.0) {
          vec2 texel = 1.0 / vec2(textureSize(depth, 0));
          vec3 p = at(vUv);
          vec3 n = normalize(cross(step3(p, vec2(texel.x, 0.0)), step3(p, vec2(0.0, texel.y))));
          vec4 clip = projection * vec4(p, 1.0);
          vec2 reach = 0.5 * radius * vec2(projection[0][0], projection[1][1]) / clip.w;
          float noise = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
          float sum = 0.0;
          for (int i = 0; i < 12; i++) {
            float angle = 6.2831853 * (noise + turn) + float(i) * 2.3999632;
            vec3 v = at(vUv + vec2(cos(angle), sin(angle)) * sqrt((float(i) + 0.5) / 12.0) * reach) - p;
            float far = length(v);
            sum += max(0.0, dot(v, n) / max(far, 1e-6) - 0.15) * (1.0 - smoothstep(radius, radius * 1.6, far));
          }
          open = 1.0 - min(0.65, sum / 12.0 * 2.2);
          // Where a surface next to this pixel falls away sharply: a line of light along the edge.
          for (int i = 0; i < 4; i++) {
            float angle = 1.5707963 * float(i);
            vec3 v = at(vUv + vec2(cos(angle), sin(angle)) * 1.6 * texel) - p;
            float far = length(v);
            if (far < radius) rim = max(rim, smoothstep(0.3, 0.75, -dot(v, n) / max(far, 1e-6)));
          }
        }
        gl_FragColor = vec4(color.rgb * open * (1.0 + 0.7 * rim) + 0.08 * rim * color.a, color.a);
      }`,
    depthTest: false, depthWrite: false, blending: THREE.CustomBlending,
    blendSrc: THREE.ConstantAlphaFactor, blendDst: THREE.OneMinusConstantAlphaFactor,
  });
  const background = { top: { value: new THREE.Color() }, bottom: { value: new THREE.Color() } };
  const show = new THREE.ShaderMaterial({
    uniforms: { map: { value: null }, ...background }, vertexShader: vertex,
    // The background is given in display colors and is not tone mapped.
    fragmentShader: `uniform sampler2D map; uniform vec3 top; uniform vec3 bottom; varying vec2 vUv;
      void main() {
        vec4 c = texture2D(map, vUv);
        gl_FragColor = vec4(c.rgb / max(c.a, 1e-4), 1.0);
        // Colors stay as they are up to near white; only brighter highlights are rolled off.
        float peak = max(gl_FragColor.r, max(gl_FragColor.g, gl_FragColor.b));
        if (peak > 0.8) gl_FragColor.rgb *= (0.8 + 0.2 * (1.0 - exp((0.8 - peak) / 0.2))) / peak;
        #include <colorspace_fragment>
        vec3 back = mix(bottom, top, vUv.y);
        // A little noise keeps a soft gradient from banding, also after a video encoder.
        if (top != bottom) back += (fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715)))) - 0.5) * (2.0 / 255.0);
        gl_FragColor.rgb = mix(back, gl_FragColor.rgb, clamp(c.a, 0.0, 1.0));
      }`,
    depthTest: false, depthWrite: false,
  });

  const pass = (material, to) => {
    quad.material = material;
    renderer.setRenderTarget(to);
    renderer.render(quad, camera);
  };

  // Renders the scene into `from` and mixes it, darkened where parts meet, into the average as sample n.
  function add(draw, n, camera3, reach, from = sample) {
    renderer.setRenderTarget(from);
    draw();
    blend.uniforms.map.value = from.texture;
    blend.uniforms.depth.value = from.depthTexture;
    occlusion.radius.value = reach;
    occlusion.turn.value = halton(n, 5);
    occlusion.projection.value.copy(camera3.projectionMatrix);
    occlusion.back.value.copy(camera3.projectionMatrixInverse);
    blend.blendAlpha = 1 / (n + 1);
    renderer.autoClear = false;
    pass(blend, sum);
    renderer.autoClear = true;
    renderer.setRenderTarget(null);
  }
  function present() {
    show.uniforms.map.value = sum.texture;
    pass(show, null);
  }

  return {
    // CSS colors of the background, top and bottom.
    background(top, bottom) {
      background.top.value.set(top).convertLinearToSRGB();
      background.bottom.value.set(bottom).convertLinearToSRGB();
    },
    size(w, h) {
      if (sample.width === w && sample.height === h) return;
      lone.setSize(w, h);
      sample.setSize(w, h);
      sum.setSize(w, h);
    },
    // `draw()` renders the scene into the current target. The frame has the darkening where parts meet
    // too, or it would go off and on as the model moves and rests.
    // shortcut: multisampling triples the frame time of a heavy model on an integrated GPU, so those
    // move with hard edges until they rest; a post-process antialias would soften them.
    quick(draw, smooth, camera3, reach) {
      add(draw, 0, camera3, reach, smooth ? lone : sample);
      present();
    },
    // `add()` puts sample n (from 0) into the average, without showing it. `reach` is how far, in model
    // units, a surface darkens another.
    add,
    show: present,
    dispose() {
      lone.dispose();
      sample.dispose();
      sum.dispose();
    },
  };
}
