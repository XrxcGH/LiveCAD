import { app } from './store.js';

// `part`, `part#face12` or `part#edge7`, as docs/protocol.md writes them.
export function splitRef(ref) {
  const [part, sub = ''] = String(ref).split('#');
  const m = /^(face|edge)(\d+)$/.exec(sub);
  return { part, kind: m ? m[1] : 'part', index: m ? m[2] - 1 : -1 };
}
export const partRefs = refs => [...new Set(refs.map(r => splitRef(r).part))];

// A part may be labelled `constructor`: only the object's own keys are refs.
export const moveOf = (view, ref) => Object.hasOwn(view.moves, ref) ? view.moves[ref] : undefined;

// What a person reads in a label or a ref: "GBX-101 Front Plate~2" is copy 2 of the Front Plate, number GBX-101.
export function nameOf(label) {
  const [, text, copy] = /^(.*?)(?:~(\d+))?$/s.exec(String(label).split('/').at(-1));
  const m = /^([A-Z][A-Z0-9]{1,5}-\d{2,5})\s+(.+)$/s.exec(text);
  return { number: m?.[1] ?? null, name: m?.[2] ?? text, copy: copy ? Number(copy) : 1 };
}
// The name, with "<2>" behind it when there is more than one. `known` tells whether a ref exists.
export function shownName(ref, known = r => !!app.viewer?.model?.byRef.has(r)) {
  const { name, copy } = nameOf(ref);
  return copy > 1 || known(`${ref}~2`) ? `${name} <${copy}>` : name;
}
// Equal for parts that are the same thing: one number, or one name and shape. A copy that was turned or
// built in place has a mesh of its own, so the shape goes by its volume and area.
export function sameAs({ ref, info }) {
  const { number, name } = nameOf(ref);
  return number ? `${number} ${name}` : `${name} ${info.volume?.toPrecision(5)} ${info.area?.toPrecision(5)}`;
}

// The model's own name and number: those of the one part or assembly that holds everything, or null.
export function modelName(parts = app.viewer?.model?.parts ?? []) {
  const root = parts[0]?.ref.split('/')[0];
  return root && parts.every(p => p.ref === root || p.ref.startsWith(`${root}/`)) ? nameOf(root) : null;
}
