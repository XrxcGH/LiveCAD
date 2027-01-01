// Pointer, wheel and key input on the model view.
import { orbit, pan, zoom } from './camera.js';

export const PRESETS = {
  onshape: { title: 'Onshape', help: 'Right-drag orbits. Middle-drag or Ctrl + right-drag pans. Wheel zooms.',
    drag: (b, e) => b === 2 ? (e.ctrlKey ? 'pan' : 'orbit') : b === 1 ? 'pan' : null },
  fusion: { title: 'Fusion', help: 'Shift + middle-drag orbits. Middle-drag pans. Wheel zooms.',
    drag: (b, e) => b === 1 ? (e.shiftKey ? 'orbit' : 'pan') : null },
  solidworks: { title: 'SolidWorks', help: 'Middle-drag orbits. Ctrl + middle pans, Shift + middle zooms. Wheel zooms.',
    drag: (b, e) => b === 1 ? (e.ctrlKey ? 'pan' : e.shiftKey ? 'zoom' : 'orbit') : null },
};

export function createNav(canvas, viewer, { preset, camera, setCamera, hover, click, menu, grab }) {
  const pointers = new Map();
  let drag = null, pinch = null, held = 0;

  const at = e => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const mm = () => camera().height / viewer.size[1];
  // Offset of a screen point from the view center, in mm right and up.
  const fromCenter = ([x, y]) => [(x - viewer.size[0] / 2) * mm(), (viewer.size[1] / 2 - y) * mm()];
  const zoomAt = (factor, point) => setCamera(zoom(camera(), factor, ...fromCenter(point)));

  canvas.addEventListener('contextmenu', e => e.preventDefault());
  // The browser's middle-click autoscroll would swallow the drag.
  canvas.addEventListener('mousedown', e => { if (e.button === 1) e.preventDefault(); });

  canvas.addEventListener('pointerdown', e => {
    canvas.parentElement.focus({ preventScroll: true });
    // The handles take the left button only.
    if (viewer.gizmo.dragging || viewer.gizmo.axis && e.button === 0) return;
    canvas.setPointerCapture(e.pointerId);
    const p = at(e);
    pointers.set(e.pointerId, p);
    if (pointers.size === 2) { clearTimeout(held); drag = null; pinch = measure(); return; }
    let action = null;
    if (e.pointerType === 'touch') action = 'orbit';
    else if (e.button === 0) action = grab(p);
    else action = PRESETS[preset()].drag(e.button, e);
    drag = { action, start: p, last: p, moved: false, button: e.button };
    // A long press is the touch screen's right click.
    if (e.pointerType === 'touch') held = setTimeout(() => { if (drag && !drag.moved) { drag = null; menu(p); } }, 500);
  });

  const measure = () => {
    const [a, b] = [...pointers.values()];
    return { mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], gap: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1 };
  };

  canvas.addEventListener('pointermove', e => {
    const p = at(e);
    if (!pointers.has(e.pointerId)) { if (e.pointerType === 'mouse' && !viewer.gizmo.dragging) hover(p); return; }
    pointers.set(e.pointerId, p);
    if (pinch && pointers.size === 2) {
      const now = measure();
      setCamera(pan(camera(), (now.mid[0] - pinch.mid[0]) * mm(), (now.mid[1] - pinch.mid[1]) * mm()));
      zoomAt(pinch.gap / now.gap, now.mid);
      pinch = now;
      return;
    }
    if (!drag) return;
    if (!drag.moved && Math.hypot(p[0] - drag.start[0], p[1] - drag.start[1]) < 4) return;
    drag.moved = true;
    clearTimeout(held);
    const dx = p[0] - drag.last[0], dy = p[1] - drag.last[1];
    drag.last = p;
    if (drag.action === 'orbit') setCamera(orbit(camera(), -dx * 0.4, dy * 0.4));
    else if (drag.action === 'pan') setCamera(pan(camera(), dx * mm(), dy * mm()));
    else if (drag.action === 'zoom') zoomAt(Math.exp(dy * 0.008), drag.start);
    else drag.action?.to(p);
  });

  const end = e => {
    if (!pointers.delete(e.pointerId)) return;
    clearTimeout(held);
    if (drag && !drag.moved && e.type === 'pointerup') {
      // A right click that did not drag opens the menu; a right drag only moves the view.
      if (drag.button === 2) menu(at(e));
      else if (drag.button === 0) click(at(e), e.shiftKey || e.ctrlKey || e.metaKey);
    }
    drag = null;
    if (pointers.size < 2) pinch = null;
  };
  canvas.addEventListener('pointerup', end);
  canvas.addEventListener('pointercancel', end);
  canvas.addEventListener('pointerleave', () => { if (!pointers.size) hover(null); });

  canvas.addEventListener('wheel', e => {
    e.preventDefault();
    const delta = e.deltaY * (e.deltaMode === 1 ? 20 : 1);
    zoomAt(Math.exp(Math.max(-100, Math.min(100, delta)) * 0.002), at(e));
  }, { passive: false });

  // A part in the hand, also one that has not moved yet, goes back to where it was, and the drag is over. False when none is.
  function putBack() {
    if (!drag?.action?.back) return false;
    drag.action.back();
    drag.action = null;
    drag.moved = true; // letting go is not a click
    return true;
  }

  return { busy: () => pointers.size > 0 || viewer.gizmo.dragging, putBack };
}

export function keyCamera(key, shift, cam) {
  const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[key];
  if (arrow) {
    const step = cam.height / 10;
    return shift ? pan(cam, -arrow[0] * step, arrow[1] * step) : orbit(cam, arrow[0] * 15, arrow[1] * 15);
  }
  if (key === '+' || key === '=') return zoom(cam, 0.8);
  if (key === '-' || key === '_') return zoom(cam, 1.25);
  return null;
}
