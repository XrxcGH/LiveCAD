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
  [/anodi[sz]ed/, finish(0.3, 0.5)],
  [/as_built/, finish(0.68, 0.7)], // printed metal
  [/alumin|alu_|^al\d/, finish(0.26, 0.95)],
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

// What a bought part looks like where its name says which catalog part it is and the script gave it no material.
const CATALOG = [
  [/screw.*(stainless|a2|a4)\b/i, '#dde1e5', finish(0.2, 0.95)],
  [/screw.*zinc/i, '#c9ced4', finish(0.25, 0.95)],
  [/screw.*(iso ?(4762|4026|4027|4028|4029|7380|10642)|din ?912)/i, '#2c2e33', finish(0.42, 0.8)], // alloy steel: black oxide
];
function catalogLook(info, name) {
  const label = info.label ?? '';
  const found = !name && CATALOG.find(([pattern]) => pattern.test(label));
  return found ? [found[1], found[2]] : null;
}

// Calm colors that stay apart for color-blind people, one for each sub-assembly of the top level.
const GROUPS = ['#5f86b3', '#d09a5c', '#5fa08a', '#b187a8', '#cdbb68', '#8abcd3', '#b87766', '#8c8fc0'];
// Screws, bearings, and other bought parts stay what they are made of. The build knows them; only a part that says
// neither how it is made nor that it is out of a library is judged by its name.
const HARDWARE = /screw|bolt|nut\b|washer|bearing|ring\b|key\b|pin\b/i;
const hardware = info => info.catalog || (info.process ? info.process === 'bought' : HARDWARE.test(info.label ?? ''));
// The colors of materials up to 0.6.0. A build saved then holds them, and does not say that nobody chose them.
const FORMER = new Set(['#a9aeb5', '#c6c8cb', '#70757c', '#7f858e', '#a3a6ab', '#d8dade']);
const scripted = (info, materials) => info.painted ?? !(info.material && (FORMER.has(info.color) || info.color === materials.get(info.material)?.color));
export const groupOf = ref => { const path = ref.split('/'); return path.length > 2 ? path[1] : null; };
const listed = new WeakMap(); // model -> its sub-assemblies
// What `resolve` takes as `groups` where the colors are by sub-assembly ('assemblies'), else null.
export function groupsFor(colors, model) {
  if (colors !== 'assemblies' || !model) return null;
  if (!listed.has(model)) listed.set(model, [...new Set(model.parts.map(p => groupOf(p.ref)).filter(Boolean))]);
  return listed.get(model);
}

// `groups`: the sub-assemblies in their order, where the view colors by them.
export function resolve(info, look = {}, materials = new Map(), groups = null) {
  const own = look[info.ref] ?? {};
  const name = own.material ?? info.material ?? null;
  const material = materials.get(name);
  // A color a person set wins; then the script's own, which the build sends; then the sub-assembly's, the
  // catalog's, and the material's.
  // The build also sends the material's color; that one was not chosen by anyone.
  const chosen = own.color ?? (!own.material && scripted(info, materials) ? info.color : null);
  const group = chosen || !groups || hardware(info) ? -1 : groups.indexOf(groupOf(info.ref));
  const known = !chosen && !own.material && group < 0 ? catalogLook(info, name) : null;
  const finish = group >= 0 ? { rough: 0.45, metal: 0.25, opacity: finishOf(name, material?.group).opacity } : known?.[1] ?? finishOf(name, material?.group);
  return {
    color: chosen ?? (group >= 0 ? GROUPS[group % GROUPS.length] : known?.[0] ?? material?.color ?? (own.material ? null : info.color) ?? GRAYS[pick(info.label ?? info.ref)]),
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
