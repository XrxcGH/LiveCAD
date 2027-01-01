// The live window makes and adds parts wave by wave, as paths.js found that they can go in: a wave is over before the
// next begins, so that nothing has to pass through what came out of its turn. No imports: node tests it.

const LEAST = 0.5; // seconds: a part that comes in has this long, however many waves there are

// The items of making.js cut so that the parts of each are of one wave, in the order of the waves. A part that only
// changes has its new shape before anything new comes, so that nothing goes into a hole that is not there yet. The part
// that an item makes from its steps keeps them; the rest of the item only comes in.
export function inWaves(items, fit) {
  const waveOf = (item, part) => item.old.has(part.ref) ? -1 : fit.paths[part.ref]?.wave ?? 0;
  if (new Set(items.flatMap(item => item.parts.map(part => waveOf(item, part)))).size < 2) return items; // nothing has to wait
  return items.flatMap(item => {
    const waves = new Map();
    for (const part of item.parts) {
      const wave = waveOf(item, part);
      (waves.get(wave) ?? waves.set(wave, []).get(wave)).push(part);
    }
    return [...waves].map(([wave, parts]) => ({ ...item, parts, wave, old: new Map([...item.old].filter(([ref]) => parts.some(p => p.ref === ref))),
      ...parts.includes(item.lead) ? {} : { lead: parts[0], states: item.old.has(parts[0].ref) ? undefined : null, from: undefined },
      // steps asked for before the cut are asked for again: their answer goes to the item as it was
      ...item.states === undefined && { asked: false } }));
  }).sort((a, b) => a.wave - b.wave);
}

// What plays next: the first item, or all of its wave.
export const inTurn = rest => rest[0].wave === undefined ? rest.slice(0, 1) : rest.filter(i => i.wave === rest[0].wave);

// How much faster than its own pace the rest plays to fit into `seconds`, and when each item has to be over (ms).
export function paced(rest, now, seconds, natural) {
  const longest = new Map();
  for (const item of rest) longest.set(item.wave, Math.max(longest.get(item.wave) ?? 0, natural(item)));
  const rate = Math.max(1, [...longest.values()].reduce((a, b) => a + b, 0) / Math.max(1, seconds));
  let end = now;
  const ends = new Map([...longest].map(([wave, long]) => [wave, end += Math.max(LEAST, long / rate) * 1000]));
  for (const item of rest) item.deadline = ends.get(item.wave) + 1000;
  return { rate, least: LEAST * rate, end };
}
