// The CAD servers: one for each open model, started when it is first needed.
import { atom, read, update } from 'claude-code'
import type { EngineInterface } from 'claude-code'

import type { CadState, Model, Server } from '../types'

const models = atom({ plugin: 'live-cad', key: 'models' } as const, {}, { shape: 'models-1' })
export const running = new Map<string, Promise<Server>>()

export function patch($: EngineInterface, key: string, next: Partial<Model>) {
  return update($, models, all => ({ ...all, [key]: { ...(all[key] ?? { path: '', server: null, state: null }), ...next } }))
}

async function start($: EngineInterface, key: string): Promise<Server> {
  // A reload of this module ends the server. The same address keeps an open page working.
  const { server: last, state: before } = (await read($, models))[key] ?? { server: null, state: null }
  const home = (await $.env.get('HOME')) ?? (await $.env.get('USERPROFILE'))
  const args = ['run', '--no-project', '--python', '>=3.12,<3.15', `${$.plugin.root}/server/server.py`, '--parent-stdin']
  // History outlives the session: one folder for each model. The hash tells names apart that differ only in dropped letters.
  const { CLAUDE_PLUGIN_DATA: data } = await $.process.hookEnv()
  const hash = [...key].reduce((sum, letter) => (sum * 31 + letter.codePointAt(0)!) >>> 0, 7).toString(36)
  if (data && key) args.push('--data', `${data}/${key.replace(/[^a-z0-9]+/gi, '-').slice(-60)}-${hash}`)
  if (last) args.push('--port', String(last.port))
  // Not an argument, because other users of the computer can read those.
  const env: Record<string, string> = last ? { LIVE_CAD_TOKEN: last.token } : {}
  // Not in the person's folder: uv would use a .venv that it finds there, and run what is in it.
  const inside = { cwd: $.plugin.root, env }
  // An app started from the desktop may not have uv's own folder on its PATH.
  const child = await $.process
    .open({ argv: ['uv', ...args], ...inside })
    .catch(() => $.process.open({ argv: [`${home}/.local/bin/uv`, ...args], ...inside }))
    .catch(() => {
      throw new Error('Live CAD needs uv, which did not start. Install it from https://docs.astral.sh/uv/ and try again.')
    })

  let out = ''
  let errors = ''
  while (!out.includes('\n')) {
    const piece = await $.process.read({ token: child.token })
    if ('exit' in piece) throw new Error(`The CAD server stopped: ${errors.slice(-1000)}`)
    if (!('text' in piece)) continue
    if (piece.stream === 'stdout') out += piece.text
    else errors += piece.text
  }
  void (async () => {
    // Read on, or a full pipe would stop the server.
    while (!('exit' in (await $.process.read({ token: child.token }))));
    running.delete(key)
  })().catch(() => running.delete(key))

  const ready = JSON.parse(out) as Server
  await patch($, key, { server: ready })
  if (before?.model) await call($, key, 'open', { path: before.model.path, wait: 0 }, ready).catch(() => undefined)
  return ready
}

export function connect($: EngineInterface, key: string): Promise<Server> {
  const server = running.get(key) ?? start($, key).catch(error => {
    running.delete(key)
    throw error
  })
  running.set(key, server)
  return server
}

export async function call<T = CadState>($: EngineInterface, key: string, path: string, body?: object, to?: Server): Promise<T> {
  const { port, token } = to ?? (await connect($, key))
  const answer = await $.http.fetch(`http://127.0.0.1:${port}/api/${path}`, {
    method: body ? 'POST' : 'GET',
    headers: { 'X-Token': token, 'Content-Type': 'application/json' },
    body: body && JSON.stringify(body),
    timeoutMs: 600_000,
  })
  const data = JSON.parse(answer.text)
  if (!answer.ok) throw new Error(data.error)
  return data
}

export async function keep($: EngineInterface, key: string, next: CadState): Promise<CadState> {
  const before = (await read($, models))[key]?.state
  if (before?.rev !== next.rev) await patch($, key, { state: next })
  return next
}
