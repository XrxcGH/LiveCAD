// Says when a newer version of Live CAD is out: nothing else does while automatic updates are off, as they are until turned on.
import { atom, read, update } from 'claude-code'
import type { EngineInterface } from 'claude-code'

import type { Notice } from '../types'

const notice = atom({ plugin: 'live-cad', key: 'notice' } as const, null, { shape: 'notice-1' })
const LATEST = 'https://api.github.com/repos/XrxcGH/LiveCAD/releases/latest'
const DAY = 24 * 60 * 60 * 1000
const STEPS = [
  ['claude', 'plugin', 'marketplace', 'update', 'livecad'],
  ['claude', 'plugin', 'update', 'live-cad@livecad'],
]
export const COMMANDS = STEPS.map(argv => argv.join(' '))

// Only a plain x.y.z, as numbers: nothing else of an answer is kept.
const numbers = (version: unknown) =>
  typeof version === 'string' ? /^v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})$/.exec(version)?.slice(1).map(Number) : undefined
function isNewer(version: unknown, than: unknown): boolean {
  const [a, b] = [numbers(version), numbers(than)]
  if (!a || !b) return false
  const i = a.findIndex((n, i) => n !== b[i])
  return i >= 0 && a[i]! > b[i]!
}

// The newest release known. GitHub is asked at most once a day over all sessions, a failed try included.
async function latestRelease($: EngineInterface): Promise<string | undefined> {
  const held = await $.store.get('release', { isVersioned: true })
  const { asked, latest } = (held.value ?? {}) as { asked?: number; latest?: string }
  const now = await $.clock.now()
  if (asked !== undefined && now - asked < DAY) return latest
  // Before the request, and only by one of the sessions that start together.
  if (!(await $.store.set('release', { asked: now, latest }, { ifVersion: held.version })).isSet) return latest
  // Nothing about the person or the work: a fixed address, and one name that is the same for everyone.
  const answer = await $.http.fetch(LATEST, { headers: { 'User-Agent': 'live-cad' }, timeoutMs: 5000 })
  const release = answer.ok ? JSON.parse(answer.text) : undefined
  const found = release?.draft === false && release.prerelease === false ? numbers(release.tag_name)?.join('.') : undefined
  if (!found) return latest
  await $.store.set('release', { asked: now, latest: found })
  return found
}

// Whether the `claude` on the path has this very folder installed from this marketplace: the two commands then update it.
async function isUpdatable($: EngineInterface): Promise<boolean> {
  const plain = (path: string) => path.replaceAll('\\', '/').replace(/\/$/, '').toLowerCase()
  const { exitCode, stdout } = await $.process.run(['claude', 'plugin', 'list', '--json'])
  const all = (exitCode ? [] : JSON.parse(stdout)) as { id: string; installPath?: string }[]
  return all.some(one => one.id === 'live-cad@livecad' && plain(one.installPath ?? '') === plain($.plugin.root))
}

export async function lookForUpdate($: EngineInterface) {
  await update($, notice, () => null) // what a session from before an update still held
  if (await $.env.get('CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC')) return
  const { version } = JSON.parse(await $.fs.read(`${$.plugin.root}/.claude-plugin/plugin.json`))
  const latest = await latestRelease($)
  if (!latest || !isNewer(latest, version) || latest === (await $.store.get('dismissed'))) return
  const canRun = await isUpdatable($).catch(() => false)
  await update($, notice, () => ({ version: latest, canRun, phase: 'offered' as const }))
}

export async function dismiss($: EngineInterface, version: string) {
  await $.store.set('dismissed', version)
  await update($, notice, () => null)
}

export async function install($: EngineInterface) {
  const set = (next: Partial<Notice>) => update($, notice, now => now && { ...now, ...next })
  if ((await read($, notice))?.phase !== 'offered') return
  await set({ phase: 'running' })
  for (const argv of STEPS) {
    const why = await $.process.run(argv, { timeoutMs: 300_000 }).then(
      ran => (ran.exitCode ? (ran.stderr.trim() || ran.stdout.trim()).split('\n').at(-1) || `exit code ${ran.exitCode}` : ''),
      (error: unknown) => (error instanceof Error ? error.message : String(error)),
    )
    if (why) return void (await set({ phase: 'failed', why: why.slice(0, 300) }))
  }
  await set({ phase: 'done' })
}
