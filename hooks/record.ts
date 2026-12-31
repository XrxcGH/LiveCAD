// The record of a project, for its report: what was asked and answered, what was opened, where the time and the tokens went.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, PromptSubmitInput, Register, ToolCallInput } from 'claude-code'

import type { Entry, Limits } from '../types'
import { call } from './server'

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
  [/^Agent$|search|fetch|browser|firecrawl|perplexity/i, 'Research'],
]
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
let isTouched = false // something since the person's last message was for the project

// Counts the time since the last call; the answer is what time it is now.
async function spend($: EngineInterface, category: string): Promise<number> {
  const now = await $.clock.now()
  if (mark && now > mark) await log($, { kind: 'time', category, seconds: (now - mark) / 1000 })
  mark = now
  return now
}

export async function flush($: EngineInterface, key: string) {
  let all: Entry[] = []
  await update($, entries, now => ((all = now), []))
  if (all.length) await call($, key, 'record', { entries: all }).catch(() => update($, entries, now => now.reduce(add, all)))
}

// Another model opens: what the person asked for last is its request too.
export async function begin($: EngineInterface, before: string, now: string) {
  if (before === now) return
  const all = await read($, entries)
  const from = Math.max(0, all.findLastIndex(one => one.kind === 'request'))
  if (before && isTouched) await flush($, before)
  await update($, entries, () => (before && isTouched ? all.slice(from, from + 1) : all.slice(from)))
}

export async function asked($: EngineInterface, e: PromptSubmitInput) {
  if (e.command || e.isMeta || !['composer', 'bridge', 'sdk'].includes(e.origin.kind)) return
  if (!isRunning) {
    // What had nothing to do with the project is not kept.
    if (isTouched) await flush($, await read($, current))
    else await update($, entries, () => [])
    isTouched = false
    await spend($, WAITING)
  }
  await log($, { kind: 'request', t: await $.clock.now(), text: e.text.slice(0, 100_000) })
}

async function used($: EngineInterface, e: ToolCallInput, result: unknown, started: number) {
  const isMain = e.agentId === undefined
  const input = e as Record<string, unknown>
  const folder = (await read($, current)).replace(/[^/]*$/, '')
  const file = String(input.file_path ?? '').replaceAll('\\', '/')
  if (e.tool.startsWith('mcp__live-cad__') || (folder && file.toLowerCase().startsWith(folder.toLowerCase()))) isTouched = true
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
      await spend($, 'Work in the background')
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('turn.complete', async ($, e, next) => {
    if (e.agentId === undefined) {
      isRunning = false
      await spend($, OTHER)
      if (isTouched) await flush($, await read($, current))
    }
    return next(e)
  }).catch((_$, e, next) => next(e))

  on('turn.step', async function* ($, e, next) {
    const step = yield* next(e)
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
