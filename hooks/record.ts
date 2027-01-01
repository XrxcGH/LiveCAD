// The record of a project, for its report: what was asked and answered, what was opened, where the time and the tokens went.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, PromptSubmitInput, Register, ToolCallInput } from 'claude-code'

import type { Entry, Limits } from '../types'
import { call, running } from './server'

const models = atom({ plugin: 'live-cad', key: 'models' } as const, {}, { shape: 'models-1' })
const current = atom({ plugin: 'live-cad', key: 'current' } as const, '', { shape: 'current-1' }) // the last one opened or edited
// What has happened since the person's last message. It goes to the project once something there touches the project.
const entries = atom({ plugin: 'live-cad', key: 'entries' } as const, [], { shape: 'entries-1' })
const limits = atom({ plugin: 'live-cad', key: 'limits' } as const, {}, { shape: 'limits-1' }) // each plan window as last seen

const WAITING = 'Waiting for the person'
const OTHER = 'Planning and other work'
const CATEGORIES: [RegExp, string][] = [
  [/^AskUserQuestion$/, 'Questions'],
  [/^mcp__live-cad__(check|run)$/, 'Checks and measuring'],
  [/^mcp__live-cad__(export|film|report|screenshot)$/, 'Drawings, files, and report'],
  [/^mcp__live-cad__|^(Edit|Write)$/, 'Modeling'],
  // The web only, by name: a looser match takes in tool search and the person's mail and files.
  [/^(Agent|WebSearch|WebFetch)$|^mcp__.*(firecrawl|perplexity|__(browser_)?navigate(_page)?$|__preview_start$)/i, 'Research'],
]
// The CAD window's own address carries its access token.
const LOCAL = /^(https?:\/\/)?(localhost|127\.0\.0\.1|\[::1\])([:/?#]|$)/i
const DOCUMENT = /\.(pdf|docx?|xlsx?|pptx?|csv|step|stp)$/i
const categoryOf = (tool?: string) => (tool && CATEGORIES.find(([names]) => names.test(tool))?.[1]) || OTHER

// Adds up what is only a sum, so that a long project stays a short record.
export function add(all: Entry[], entry: Entry): Entry[] {
  const same = (one: Entry) =>
    (entry.kind === 'time' && one.kind === 'time' && one.category === entry.category) ||
    (entry.kind === 'plan' && one.kind === 'plan' && one.window === entry.window) ||
    (entry.kind === 'tokens' && one.kind === 'tokens' && one.category === entry.category && one.model === entry.model)
  const i = all.findLastIndex(same)
  if (i < 0) return [...all, entry]
  const sum = Object.fromEntries(Object.entries(all[i]!).map(([key, value]) => [key, typeof value === 'number' && key !== 't' ? value + Number(entry[key as keyof Entry]) : value]))
  return all.with(i, sum as Entry)
}

function log($: EngineInterface, entry: Entry) {
  return update($, entries, all => add(all, entry))
}

let mark = 0 // until when the time of the main conversation is accounted for
let isRunning = false // a turn of the main conversation
// The model that what is in `entries` was for: undefined for none, '' for CAD work before a model is open.
let project: string | undefined
let isWaiting = false // a prompt waits on the person
let didAgentWork = false // since the last turn ended
let usedShell = false // in this turn
let builds: Record<string, number | undefined> = {} // the last build of each model when the turn began

// Counts the time since the last call; the answer is what time it is now.
async function spend($: EngineInterface, category: string): Promise<number> {
  const now = await $.clock.now()
  if (mark && now > mark) await log($, { kind: 'time', category, seconds: (now - mark) / 1000 })
  mark = now
  return now
}

// A server that was stopped stays stopped: only work on its model starts it again, not what is written about it.
export async function flush($: EngineInterface, key: string) {
  if (!running.has(key)) return
  let all: Entry[] = []
  await update($, entries, now => ((all = now), []))
  if (all.length) await call($, key, 'record', { entries: all }).catch(() => update($, entries, now => now.reduce(add, all)))
}

// Work on a model: what the turn did before on another one goes there. What was asked is this one's request too.
export async function touch($: EngineInterface, key: string) {
  const before = project
  project = key || (before ?? '')
  if (!before || !key || before === key) return
  const request = (await read($, entries)).find(one => one.kind === 'request')
  await flush($, before)
  await update($, entries, () => (request ? [request] : []))
}

export async function asked($: EngineInterface, e: PromptSubmitInput) {
  // A slash command that the person types is a request like any other.
  if (e.isMeta || !['composer', 'bridge', 'sdk'].includes(e.origin.kind)) return
  if (!isRunning) {
    if (project) await flush($, project)
    await spend($, WAITING)
    // What had nothing to do with a project is not kept, nor the wait after it. CAD work with no model yet stays one turn.
    if (project === undefined || (project && !running.has(project))) await update($, entries, () => [])
    project = undefined
  }
  await log($, { kind: 'request', t: await $.clock.now(), text: e.text.slice(0, 100_000) })
}

// The model that a file belongs to: one it is built from, or a note or setting beside it.
async function touchFile($: EngineInterface, file: string) {
  const plain = (path: string) => path.replaceAll('\\', '/').toLowerCase()
  const wanted = plain(file)
  const keys = Object.entries(await read($, models)).flatMap(([key, { state }]) => {
    if (!state?.model) return []
    const path = plain(state.model.path)
    const folder = path.replace(/[^/]*$/, '')
    const beside = [`${folder}requirements.md`, `${folder}shop.json`, `${folder}supplies.json`, `${path.replace(/\.[^./]*$/, '')}.look.json`]
    return [...state.model.files.map(plain), ...beside].includes(wanted) ? [key] : []
  })
  if (!keys.length) return
  const now = await read($, current)
  await touch($, keys.includes(project!) ? project! : keys.includes(now) ? now : keys[0]!)
}

async function used($: EngineInterface, e: ToolCallInput, result: unknown, started: number) {
  const isMain = e.agentId === undefined
  const input = e as Record<string, unknown>
  if (!isMain) didAgentWork = true
  // The plugin's own calls to show its window: their time belongs to the call around them.
  if (/__tabs_(context|select)$/.test(e.tool) || (typeof input.url === 'string' && LOCAL.test(input.url))) return
  const file = String(input.file_path ?? '').replaceAll('\\', '/')
  if (e.tool === 'Bash' || e.tool === 'PowerShell') usedShell = true
  if (e.tool.startsWith('mcp__live-cad__')) project ??= ''
  else if (file) await touchFile($, file)
  if (isMain) await spend($, e.tool === 'AskUserQuestion' ? WAITING : categoryOf(e.tool))
  if (e.tool === 'AskUserQuestion') {
    const { answers = {}, response = null } = (result ?? {}) as { answers?: Record<string, string>; response?: string | null }
    for (const { question } of (input.questions ?? []) as { question: string }[])
      await log($, { kind: 'question', t: started, question, answer: answers[question] ?? response })
  }
  const what = categoryOf(e.tool) === 'Research' ? (input.url ?? input.query) : e.tool === 'Read' && DOCUMENT.test(file) ? file : undefined
  if (typeof what !== 'string') return
  const by = isMain ? 'main' : ((await $.agent.list()).find(one => one.id === e.agentId)?.description ?? 'agent')
  await log($, { kind: 'opened', t: started, how: input.url ? 'page' : input.query ? 'search' : 'file', what, by })
}

export function record(on: Parameters<Register>[0]) {
  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      isRunning = true
      await spend($, didAgentWork ? 'Work in the background' : WAITING)
      usedShell = false
      builds = Object.fromEntries(Object.entries(await read($, models)).map(([key, { state }]) => [key, state?.build.id]))
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      isRunning = false
      await spend($, OTHER)
      didAgentWork = false
      // A shell command can change a model with no CAD tool: a new build of it tells.
      if (!project && usedShell)
        for (const key of running.keys()) {
          const state = key ? await call($, key, 'state').catch(() => undefined) : undefined
          if (state?.model && state.build.id !== builds[key]) await touch($, key)
        }
      if (project) await flush($, project)
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  // Waiting at a permission prompt or another question is not working time.
  on('session.state', async ($, e, next) => {
    if ((e.status === 'waiting') !== isWaiting) {
      await spend($, isWaiting ? WAITING : OTHER)
      isWaiting = !isWaiting
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  // The app can close during a turn.
  on('session.end', async ($, e, next) => {
    if (project) {
      if (isRunning) await spend($, OTHER)
      await flush($, project)
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('turn.step', async function* ($, e, next) {
    const step = yield* next(e)
    if (e.agentId !== undefined) didAgentWork = true
    if (step.usage) {
      const { model, input_tokens: input, output_tokens: output, cache_read_input_tokens: cache_read, cache_creation_input_tokens: cache_write } = step.usage
      await log($, { kind: 'tokens', model, category: categoryOf(step.toolUses[0]?.name), input, output, cache_read, cache_write }).catch(() => undefined)
    }
    return step
  })

  on('session.measure', async ($, e, next) => {
    const seen: Limits = await read($, limits)
    for (const { kind, percentUsed, resetsAt = '' } of e.rateLimits) {
      const last = seen[kind]
      // A window that began anew counts from zero. The first reading is only where the count begins.
      const used = !last ? 0 : last.resetsAt === resetsAt ? percentUsed - last.percentUsed : percentUsed
      if (used > 0) await log($, { kind: 'plan', window: kind, used })
    }
    await update($, limits, () => Object.fromEntries(e.rateLimits.map(one => [one.kind, { percentUsed: one.percentUsed, resetsAt: one.resetsAt ?? '' }])))
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('tool.call', async ($, e, next) => {
    const started = await $.clock.now()
    if (e.agentId === undefined && e.tool === 'AskUserQuestion') await spend($, 'Questions')
    const ran = await next(e)
    // The tool has run: a mistake here must not run it again.
    await used($, e, ran.result, started).catch(() => undefined)
    return ran
  }).catch((_$, e, next) => next(e))
}
