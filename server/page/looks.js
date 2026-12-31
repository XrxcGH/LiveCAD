// What color, opacity, material and mass a part ends up with. `look` (set in the window) wins over the script.
import { splitRef } from './refs.js';

// Parts without a material: light, slightly cool grays, so that neighbors can be told apart.
const GRAYS = ['#b4bac2', '#a8afb8', '#c1c6cd', '#9da5af', '#cbd0d6'];
// The same name keeps the same tone from build to build, and copies match.
const pick = label => [...String(label).replace(/~\d+$/, '')].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 0) % GRAYS.length;

// Finishes by catalog name, first match wins: roughness, metalness, and opacity. Colors come from the server.
const finish = (rough, metal = 0, opacity) => ({ rough, metal, opacity });
const FINISHES = [
  // metals
  [/black.?oxide/, finish(0.5, 0.8)],
  [/anodi[sz]ed/, finish(0.43, 0.65)],
  [/as_built/, finish(0.68, 0.7)], // printed metal
  [/alumin|alu_|^al\d/, finish(0.46, 0.7)],
  [/52100/, finish(0.16, 0.95)],
  [/stainless/, finish(0.2, 0.95)],
  [/silver/, finish(0.18, 1)],
  [/gold/, finish(0.24, 1)],
  [/brass|copper/, finish(0.3, 0.9)],
  [/bronze/, finish(0.4, 0.85)],
  [/magnesium/, finish(0.55, 0.65)],
  [/titanium/, finish(0.45, 0.75)],
  [/hot_rolled/, finish(0.6, 0.7)],
  [/steel|iron|metal/, finish(0.28, 0.9)],
  // see-through
  [/borosilicate|sodalime|glass/, finish(0.04, 0, 0.3)],
  [/(^|[^a-z])pc_|pmma|polycarbonate|acrylic|transparent|clear/, finish(0.08, 0, 0.4)],
  // plastics and resins
  [/cfrp/, finish(0.28, 0.15)],
  [/_cf\b|carbon/, finish(0.62, 0.05)],
  [/rubber|silicone|neoprene/, finish(0.9)],
  [/sintered|gf35/, finish(0.82)],
  [/tpu|flexible/, finish(0.65)],
  [/nylon|pa6|pa12/, finish(0.55)],
  [/petg|bakelite|ceramic_/, finish(0.24)],
  [/pom|ptfe|peek|fr4/, finish(0.36)],
  [/hdpe|pp_/, finish(0.45)],
  [/standard_|tough_|castable|hightemp/, finish(0.3)],
  // paper, cloth, wood
  [/felt|woven|cardboard|paper|foamboard/, finish(0.95)],
  [/leather/, finish(0.55)],
  [/mdf|osb/, finish(0.85)],
  [/wood|plywood|birch|oak|maple/, finish(0.62)],
];
const PLASTIC = { rough: 0.48, metal: 0 };
export function finishOf(name, group = '') {
  const key = `${name ?? ''}`.toLowerCase();
  const found = key && FINISHES.find(([pattern]) => pattern.test(key));
  if (found) return found[1];
  return /metal/i.test(group) ? { rough: 0.38, metal: 0.8 } : PLASTIC;
}

export function resolve(info, look = {}, materials = new Map()) {
  const own = look[info.ref] ?? {};
  const name = own.material ?? info.material ?? null;
  const material = materials.get(name);
  const finish = finishOf(name, material?.group);
  // A color a person set wins; then the script's own, which the build sends; then the material's.
  const chosen = own.color ?? (own.material ? null : info.color);
  return {
    color: chosen ?? material?.color ?? GRAYS[pick(info.label ?? info.ref)],
    opacity: own.opacity ?? finish.opacity ?? 1,
    rough: finish.rough,
    metal: finish.metal,
    material: name,
    title: material?.title ?? (materials.size ? name : null),   // no raw name while the list loads
    density: own.density ?? (own.material ? material?.density : null) ?? info.density ?? material?.density ?? null,
  };
}

// Face colors of one part, as face index -> color. The look list is read once, not once for each part.
const painted = new WeakMap(); // look -> part ref -> its face colors
const NONE = new Map();
function byPart(look) {
  const out = new Map();
  for (const [key, value] of Object.entries(look)) {
    const { part, kind, index } = splitRef(key);
    if (kind === 'face' && value.color) (out.get(part) ?? out.set(part, new Map()).get(part)).set(index, value.color);
  }
  return out;
}
export function faceColors(ref, look) {
  if (!look) return NONE;
  if (!painted.has(look)) painted.set(look, byPart(look));
  return painted.get(look).get(ref) ?? NONE;
}

export function massProperties(parts, resolved) {
  const rows = parts.map(part => {
    const { density, title } = resolved(part);
    return { part, material: title, density, mass: density == null ? null : density * part.info.volume / 1000 };
  });
  const known = rows.filter(r => r.mass != null);
  const mass = known.reduce((sum, r) => sum + r.mass, 0);
  const center = mass ? [0, 1, 2].map(k => known.reduce((sum, r) => sum + r.mass * r.part.info.center[k], 0) / mass) : null;
  return {
    rows, mass, center,
    missing: rows.filter(r => r.mass == null),
    volume: parts.reduce((sum, p) => sum + p.info.volume, 0),
    area: parts.reduce((sum, p) => sum + p.info.area, 0),
  };
}
