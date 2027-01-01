// The server's API, the event stream, and which view changes are our own.
const token = new URLSearchParams(location.search).get('t') || '';

export async function api(path, body, type) {
  const init = { headers: { 'X-Token': token } };
  if (body !== undefined) {
    init.method = 'POST';
    init.headers['Content-Type'] = type || 'application/json';
    init.body = type ? body : JSON.stringify(body);
  }
  const res = await fetch(`api/${path}`, init);
  if (!res.ok) throw Object.assign(new Error((await res.json().catch(() => null))?.error || `Request failed (${res.status})`), { status: res.status });
  return res;
}

// A link the browser can download from; it cannot send the header.
export const downloadUrl = (path, query) => `api/${path}?${new URLSearchParams([...query, ['t', token]])}`;

export function listen(handlers) {
  const { state, shot, film, lost } = handlers;
  const source = new EventSource(`api/events?t=${encodeURIComponent(token)}`);
  source.addEventListener('open', () => lost(false));
  source.addEventListener('state', e => state(JSON.parse(e.data)));
  source.addEventListener('shot', e => shot(JSON.parse(e.data)));
  source.addEventListener('film', e => film(JSON.parse(e.data)));
  source.addEventListener('error', () => {
    lost(true);
    // The browser retries by itself unless the server refused the stream.
    if (source.readyState === EventSource.CLOSED) setTimeout(() => listen(handlers), 2000);
  });
}

// Marks our own view changes, so that only Claude's are announced.
export const pageId = `page-${Math.random().toString(36).slice(2, 8)}`;

// Look changes go one at a time and in order; while one is away, newer values for the same refs replace older.
export function lookQueue(onError) {
  const waiting = new Map();
  let busy = null;
  async function run() {
    for (const [key, body] of waiting) {
      waiting.delete(key);
      try { await api('look', body); } catch (error) { onError(error.message); }
    }
    busy = null;
  }
  return body => {
    const key = `${body.refs.join()} ${Object.keys(body).join()}`;
    waiting.delete(key);
    waiting.set(key, body);
    busy ??= run();
    return busy;
  };
}

const canon = v => JSON.stringify(v, (k, x) => x && typeof x === 'object' && !Array.isArray(x)
  ? Object.fromEntries(Object.entries(x).sort()) : x);

// Tracks each key of `view`: `send` posts local changes at most 10 times a second and always the
// last one; `external` returns the keys of a received view that did not come from this page.
export function viewSync(onError) {
  const server = {}, mine = {};
  let pending = {}, busy = false;

  async function flush() {
    if (busy || !Object.keys(pending).length) return;
    busy = true;
    const body = pending;
    pending = {};
    const wait = new Promise(done => setTimeout(done, 100));
    try { await api('view', body); }
    catch (error) {
      for (const key in body) delete mine[key];
      onError(error.message);
    }
    await wait;
    busy = false;
    flush();
  }

  return {
    send(changes) {
      for (const [key, value] of Object.entries(changes)) (mine[key] ||= []).push(canon(value));
      for (const list of Object.values(mine)) list.splice(0, list.length - 30);
      Object.assign(pending, structuredClone(changes), { by: pageId });
      flush();
    },
    external(view) {
      const out = {};
      for (const [key, value] of Object.entries(view)) {
        if (key === 'by') continue;
        const json = canon(value), sent = mine[key];
        if (json === server[key]) {
          // Changed and changed back before it was sent: nothing of ours is under way.
          if (!(key in pending) && json === sent?.at(-1)) delete mine[key];
          continue;
        }
        server[key] = json;
        if (sent?.includes(json)) {
          // Caught up with the latest: anything equal from now on is someone else's.
          if (json === sent.at(-1)) delete mine[key];
          continue;
        }
        // A build took out a part: nobody changed the view, and what still waits to be sent is newer.
        if (key in pending && view.by === pageId) continue;
        delete mine[key];
        delete pending[key];
        out[key] = value;
      }
      return out;
    },
    // What was sent and has not come back yet.
    waiting: () => Object.fromEntries(Object.entries(mine).map(([key, sent]) => [key, JSON.parse(sent.at(-1))])),
    // The server was restarted or the stream reopened: take its view as it is.
    reset() { for (const key in server) delete server[key]; },
  };
}
