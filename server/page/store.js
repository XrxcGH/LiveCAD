// What the modules share. app.js fills in the functions.
export const app = {
  // The parts of `view` in docs/protocol.md that this page keeps.
  view: { camera: null, hidden: [], ghost: [], highlight: {}, selection: [], section: null, explode: 0, mode: 'shaded', compare: 0, moves: {}, pose: {}, stress: null },
  state: null,
  viewer: null,
  materials: new Map(),
  filter: 'auto',
  preset: 'onshape',
  placing: false,
  // The center of mass is marked in the view.
  center: false,
  // The line on the part being made, and whether the camera was moved by someone, so that making.js leaves it.
  making: null, makingPhase: '',
  personMoved: false,
  // While an old build is on screen: { id, index }. Nothing is posted then.
  past: null,
};
