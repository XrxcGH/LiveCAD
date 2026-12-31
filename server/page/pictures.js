// Pictures to keep: from a chosen side, of chosen parts, drawn in a studio of their own, so that the window does not change.
import { VIEWS, frame, look } from './camera.js';
import { makeStudio, disposeStudio, plain } from './film.js';
import { loadBuild } from './meshes.js';
import { STUDIO } from './viewer.js';
import { app } from './store.js';

const START = { position: [0, -1, 0], target: [0, 0, 0], up: [0, 0, 1], height: 100, projection: 'orthographic' };
const GROUND = { white: ['#ffffff'], ...STUDIO };
let studio = null, idle = 0;

function drop() {
  if (studio) disposeStudio(studio);
  studio = null;
}

// The canvas stays good until the next picture.
export async function picture({ width, height, scene: { view = 'iso', refs = [], explode = 0, section = null, background = 'white' } }) {
  clearTimeout(idle);
  try {
    return await drawn(width, height, view, refs, explode, section, background);
  } finally {
    idle = setTimeout(drop, 10_000); // it holds the whole model a second time, also after a refused picture
  }
}

async function drawn(width, height, view, refs, explode, section, background) {
  const id = app.state.build.shown;
  if (studio?.id !== id) {
    const model = await loadBuild('model', id);
    drop();
    studio = { ...makeStudio('light'), id };
    studio.viewer.setModel(model);
  }
  const { viewer } = studio, all = viewer.model.parts.map(p => p.ref);
  const chosen = all.filter(ref => !refs.length || refs.some(r => ref === r || ref.startsWith(`${r}/`)));
  if (!chosen.length) throw new Error('None of these parts is in the model.');
  const kept = new Set(chosen);
  viewer.background(...GROUND[background]);
  viewer.apply({ ...plain, explode, section, hidden: all.filter(ref => !kept.has(ref)) });
  viewer.cam = frame(look(START, ...VIEWS[view]), viewer.boxOf(chosen), width / height);
  return viewer.frameAt(width, height);
}
