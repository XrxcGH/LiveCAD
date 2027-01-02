import { expect, mock, test } from 'claude-code/testing'

const STATE = {
  rev: 1,
  pages: 1,
  model: { path: '/work/bracket.py', name: 'bracket.py', files: ['/work/bracket.py', '/work/sizes.py'] },
  build: {
    status: 'error',
    seconds: 1,
    progress: null,
    log: '',
    error: { message: 'name "Bx" is not defined', file: '/work/bracket.py', line: 7, traceback: 'line 7, in legs\nname "Bx" is not defined\n' },
    shown: 1,
    summary: { parts: 2, volume: 21000, area: 9000, bbox: [[0, 0, 0], [60, 40, 52]], warnings: [] },
    change: null,
  },
  view: { hidden: ['asm/post'], ghost: [], selection: ['asm/base#face3'], moves: {} },
  look: { 'asm/post': { material: 'petg', density: null } },
  mass: { total: 58.2, center: [0, 0, 9], missing: ['asm/base'] },
  notes: [{ id: 3, ref: 'asm/post', text: 'too thin', by: 'person', done: false }],
  activity: [{ id: 1, kind: 'say', by: 'claude', text: 'Checking the post', refs: [], ok: null }],
  film: { path: '/work/machine.mp4', done: 0.4, error: null },
}
const OK = { ...STATE, build: { ...STATE.build, status: 'ok', error: null } }
const EXPORTED = { files: [{ path: '/work/out/Plate.pdf', refs: [], count: 4, size: 1500 }], left: ['Gear: too small'] }
const LAID = { files: [{ path: '/work/out/Laser_Sheet_1.dxf', refs: [], count: 4, size: 1500, used: 0 }], left: [] }
const PARTS = { parts: [{ ref: 'asm/base', mesh: 'a' }, { ref: 'asm/screw', mesh: 'b' }, { ref: 'asm/screw~2', mesh: 'b' }] }
const MEASURE = {
  a: 'asm/base',
  b: 'asm/post#face1',
  distance: 19.89,
  points: [[5, 0, 4], [-14.89, 0, 4]],
  properties: {
    a: { ref: 'asm/base', volume: 5, area: 6, center: [0, 0, 0], bbox: [[0, 0, 0], [1, 1, 1]], valid: true },
    b: { type: 'cylinder', center: [0, 0, 1], radius: 7, start: 0, count: 252 },
  },
}
const RUN = { output: '4.5', error: null, seconds: 0.1 }
const POST = { ref: 'asm/post', volume: 5, area: 6, center: [0, 0, 0], bbox: [[0, 0, 0], [1, 1, 1]], valid: true, material: null, density: null, faces: [], edges: [] }
const PANE = {
  plugin: 'live-cad',
  component: 'Pane',
  requestId: 'cad',
  props: { title: 'CAD', isFocused: false, bodyColumns: 40, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const

const tools: Record<string, any> = {} // what the plugin registered, by name

// Stands for the engine and the server. Answers the requests the plugin sent.
async function begin($: any, on: any, { isRunning = true, cwd = '/work', state = STATE as any, run = RUN as any, measure = MEASURE as any, refused = '', started = [] as any[], missing = '', exported = EXPORTED as any, clock = {} as any, ran = () => {}, report = {} as any, release = {} as any, saved = { at: 1 }, quiet = undefined as string | undefined, stopped = new Promise<void>(() => {}) } = {}) {
  const sent: { path: string; port: number; token: string; body: any }[] = []
  Object.assign(clock, { advance: mock.clock(on).advance })
  on('command.register', () => ({ value: { command: 'cad' } }))
  on('tool.register', (_: unknown, e: any) => (tools[e.name] = e, { value: { tool: `mcp__live-cad__${e.name}` } }))
  on('tool.call', { tool: 'Edit' }, () => ({ result: 'edited' }))
  on('tool.call', { tool: ['Bash', 'PowerShell'] }, (_: unknown, e: any) => (ran(), e.command.startsWith('false') ? { isError: true, result: 'exit 1', text: 'exit 1' } : { result: 'ran' }))
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('env.get', (_: unknown, e: any) => ({ value: e.name === 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC' ? quiet : '/root' }))
  on('session.start', (_: unknown, e: any) => ({ cwd: e.cwd }))
  const said = new Set()
  on('fs.exists', (_: unknown, e: any) => ({ value: !missing || !e.path.endsWith(missing) }))
  on('fs.stat', () => (saved.at ? { value: { kind: 'file', size: 1, mtimeMs: saved.at, isLink: false } } : { deny: 'no such file' }) as any)
  on('process.open', (_: unknown, e: any) => {
    started.push(e)
    if (!isRunning) throw new Error('not found')
    return { value: { token: String(started.length) } }
  })
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_DATA: '/data' } }))
  // The first server has port 5, the next one 6.
  on('process.read', (_: unknown, { token }: any) => {
    if (said.has(token)) return stopped.then(() => ({ value: { exit: { code: 0, signal: null } } }))
    said.add(token)
    const port = 4 + said.size
    return { value: { stream: 'stdout', text: `{"url":"http://127.0.0.1:${port}/?t=k","port":${port},"token":"k"}\n` } }
  })
  on('http.fetch', (_: unknown, e: any) => {
    const [host, path] = e.url.split('/api/')
    const port = Number(host.split(':').at(-1))
    sent.push({ path, port, token: e.init.headers['X-Token'], body: e.init.body && JSON.parse(e.init.body) })
    const own = port === 5 ? state : { ...state, model: { path: '/work/arm.py', name: 'arm.py', files: ['/work/arm.py', '/work/sizes.py'] } }
    const text = JSON.stringify(path.startsWith('model.json') ? PARTS : path === 'run' ? run : path === 'measure' ? measure : path === 'report' ? report : path === 'release' ? release : path === 'export' ? sent.at(-1)!.body?.sheets ? LAID : exported : own)
    if (path === refused || sent.at(-1)!.body?.path === refused) return { value: { status: 400, ok: false, headers: {}, text: '{"error":"no such part: asm/bolt"}' } }
    return { value: { status: 200, ok: true, headers: {}, text } }
  })
  await $.session.start({ cwd, surface: 'desktop', isInteractive: true })
  return sent
}

test('open uses the tab again that is still open from before', async ($, on) => {
  const calls: any[] = []
  const tab = (port: number) => `{ "tabs": [ { "tabId": "tab-7", "origin": "http://127.0.0.1:${port}", "isActive": false } ] }`
  let port = 5
  on('tool.call', { tool: 'mcp__Claude_Browser__tabs_context' }, () => ({ result: tab(port), text: tab(port) }))
  for (const name of ['navigate', 'tabs_select', 'preview_start'])
    on('tool.call', { tool: `mcp__Claude_Browser__${name}` }, (_: unknown, e: any) => (calls.push([name, e.tabId]), { result: 'done' }))
  await begin($, on, { state: { ...OK, pages: 0 } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  expect(calls).toEqual([['navigate', 'tab-7'], ['tabs_select', 'tab-7']])
  port = 6 // another site
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  expect(calls.slice(2)).toEqual([['preview_start', undefined]])
})

test('a build result names copies once and a single part as one', async ($, on) => {
  const change = { volume: 5, added: ['asm/nut', 'asm/nut~2', 'asm/nut~3', 'asm/pin'], removed: [], changed: ['asm/base~2'] }
  await begin($, on, { state: { ...OK, build: { ...OK.build, change, summary: { ...OK.build.summary, parts: 1 } } } })
  const answer = String((await $.tool.call({ tool: 'mcp__live-cad__inspect' })).result)
  expect(answer).toContain('added asm/nut (3 of these), asm/pin; changed asm/base~2')
  expect(answer).toContain('1 part, ')
})

test('several made parts at once are told once for each build', async ($, on) => {
  const build = { ...OK.build, change: null, at_once: 2 } // as in the first build of a new project
  await begin($, on, { state: { ...OK, build } })
  const told = async () => String((await $.tool.call({ tool: 'mcp__live-cad__inspect' } as any)).result)
  expect(await told()).toContain('2 different made parts appeared at once')
  expect(await told()).not.toContain('appeared at once')
  build.shown++
  expect(await told()).toContain('appeared at once')
  Object.assign(build, { shown: build.shown + 1, at_once: 1 })
  expect(await told()).not.toContain('appeared at once')
})

test('open resolves a relative path and reports a failed build as failed', async ($, on) => {
  const sent = await begin($, on)
  const answer = await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  expect(sent[0]).toEqual({ path: 'open', port: 5, token: 'k', body: { path: '/work/bracket.py', wait: 0 } })
  expect(sent.at(-1)?.path).toBe('state?wait=60')
  expect(String(answer.result)).toContain('BUILD FAILED at /work/bracket.py:7: name "Bx" is not defined\nline 7, in legs\nThe window')
  expect(String(answer.result)).toContain('last version that built')
  expect(String(answer.result)).not.toContain('21000') // the volume of that version
})

const show = ($: any, path: string) => $.tool.call({ tool: 'mcp__live-cad__open', path })

test('each model has its own history, and the key is never an argument', async ($, on) => {
  const started: any[] = []
  await begin($, on, { cwd: '/srv/\u9879\u76ee\u4e00', started })
  for (const path of ['part.py', './x/../part.py', '/srv/\u9879\u76ee\u4e8c/part.py']) await show($, path)
  expect(started).toHaveLength(2) // one path written in two ways is one model
  const folders = started.map(({ argv }) => argv[argv.indexOf('--data') + 1])
  for (const folder of folders) expect(folder).toMatch(/^\/data\/-srv-part-py-[a-z0-9]+$/)
  expect(folders[0]).not.toBe(folders[1])
  const { argv, env, cwd } = started[0]
  expect(cwd).not.toContain('/srv') // or uv would run what a .venv there holds
  expect(argv).not.toContain('--token')
  expect(env).toEqual({})
})

test('each model has its own window, and a tool reaches the one it names', async ($, on) => {
  const [started, tabs]: [any[], any[]] = [[], []]
  on('tool.call', { tool: 'mcp__Claude_Browser__preview_start' }, (_: unknown, e: any) => (tabs.push(e.url), { result: 'done' }))
  const sent = await begin($, on, { state: { ...OK, pages: 0 }, started })
  await show($, 'bracket.py')
  await show($, 'arm.py')
  expect(tabs).toEqual(['http://127.0.0.1:5/?t=k', 'http://127.0.0.1:6/?t=k'])
  expect(sent.filter(one => one.path === 'rest').map(one => one.port)).toEqual([5])
  const viewed = async (model?: string) => {
    await $.tool.call({ tool: 'mcp__live-cad__view', explode: 0, ...(model ? { model } : {}) } as any)
    return sent.findLast(one => one.path === 'view')?.port
  }
  expect(await viewed()).toBe(6)
  expect(await viewed('bracket.py')).toBe(5)
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__live-cad__view', model: 'leg.py' } as any))).toContain('Open: /work/bracket.py, /work/arm.py')
  const edit = (file_path: string) => $.tool.call({ tool: 'Edit', file_path, old_string: 'a', new_string: 'b' })
  await edit('/work/bracket.py')
  expect(await viewed()).toBe(5) // the last one edited
  const both = String((await edit('/work/sizes.py')).context) // both import it
  for (const path of ['/work/bracket.py: ok', '/work/arm.py: ok']) expect(both).toContain(path)
})

test('a file that is not there starts nothing', async ($, on) => {
  const started: any[] = []
  await begin($, on, { started, missing: 'brakcet.py' })
  expect(JSON.stringify(await show($, 'brakcet.py'))).toContain('no file /work/brakcet.py')
  expect(started).toEqual([])
})

test('the panel switches between the open models', async ($, on) => {
  await begin($, on, { state: OK })
  await show($, 'bracket.py')
  await show($, 'arm.py')
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: 'arm.py' })).toBeDefined()
  await ui.press({ key: 'model /work/bracket.py' })
  expect(await ui.find({ type: 'Text', text: 'bracket.py' })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'model /work/arm.py' })).toBeDefined()
  await ui.unmount()
})

test('a session that is opened again offers its last model and runs nothing by itself', async ($, on) => {
  const started: any[] = [], kept: any[] = []
  const LAST = { plugin: 'live-cad', key: 'last' } as const
  on('state.get', LAST, () => ({ value: { value: { shape: 'last-1', value: '/work/bracket.py' }, version: 1 } })) // as the engine brings it back
  on('state.set', LAST, (_: unknown, e: any) => (kept.push(e), { value: { isSet: true, version: 2 } }))
  await begin($, on, { started, state: OK })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(started).toEqual([])
  await ui.press({ key: 'again' })
  expect(await ui.find({ type: 'Text', text: 'bracket.py' })).toBeDefined()
  expect(started.length).toBe(1)
  expect(kept).toMatchObject([{ value: { value: '/work/bracket.py' }, lasts: 'transcript' }])
  await ui.unmount()
})

test('a file that the server refuses takes neither the button nor the next question', async ($, on) => {
  const kept: any[] = []
  on('state.set', { plugin: 'live-cad', key: 'last' } as const, (_: unknown, e: any, next: any) => (kept.push(e.value.value), next(e)))
  const sent = await begin($, on, { state: OK, refused: '/work/notes.txt' })
  await show($, 'bracket.py')
  expect(JSON.stringify(await show($, 'notes.txt'))).toContain('no such part')
  expect(kept).toEqual(['/work/bracket.py'])
  await $.tool.call({ tool: 'mcp__live-cad__inspect' })
  expect(sent.at(-1)!.port).toBe(5)
})

test('view sends only what was asked, and reset clears the rest', async ($, on) => {
  const sent = await begin($, on)
  await $.tool.call({ tool: 'mcp__live-cad__view', explode: 0.5, nonsense: 1 })
  expect(sent[0]?.body).toEqual({ explode: 0.5, by: 'claude' })
  await $.tool.call({ tool: 'mcp__live-cad__view', reset: true, hidden: ['asm/post'] })
  const nothing = await $.tool.call({ tool: 'mcp__live-cad__view', camera: { view: 'top' } } as any)
  expect(JSON.stringify(nothing)).toContain('Nothing to change. Send one of: goto')
  const reset = sent.filter(one => one.path === 'view')[1]?.body
  expect(reset.hidden).toEqual(['asm/post'])
  expect(reset.section).toBe(null)
})

test('what Claude says about a view stays unsaid when the view is refused', async ($, on) => {
  const sent = await begin($, on, { refused: 'view' })
  const answer = await $.tool.call({ tool: 'mcp__live-cad__view', hidden: ['asm/bolt'], say: 'Hiding the bolt' })
  expect(JSON.stringify(answer)).toContain('no such part')
  expect(sent.map(one => one.path)).not.toContain('activity')
})

test('look sends only what was given, and a mass that leaves parts out says so', async ($, on) => {
  const sent = await begin($, on)
  const answer = await $.tool.call({ tool: 'mcp__live-cad__look', refs: ['asm/post#face2'], color: null })
  expect(sent[0]).toEqual({ path: 'look', port: 5, token: 'k', body: { refs: ['asm/post#face2'], color: null, by: 'claude' } })
  expect(String(answer.result)).toContain('58.2 g, without asm/base')
})

test('a missing uv says what to install', async ($, on) => {
  await begin($, on, { isRunning: false })
  const answer = await $.tool.call({ tool: 'mcp__live-cad__inspect' })
  expect(String(answer.deny ?? answer.text ?? answer.result)).toContain('docs.astral.sh/uv')
})

test('an edit of a watched file answers with its build, and another file does not', async ($, on) => {
  const sent = await begin($, on)
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  const edit = (file_path: string) => $.tool.call({ tool: 'Edit', file_path, old_string: 'a', new_string: 'b' })
  expect(String((await edit('/work/sizes.py')).context)).toContain('BUILD FAILED')
  expect(sent.find(one => one.path === 'saved')?.body.path).toBe('/work/sizes.py')
  expect((await edit('/work/readme.md')).context).toBeUndefined()
  expect(sent.filter(one => one.path === 'saved')).toHaveLength(1)
})

test('a shell command that names a watched file answers with its new build, also when it failed', async ($, on) => {
  const state: any = { ...OK, build: { ...OK.build, id: 1 } }
  const saved = { at: 1 }
  let next = 1
  const sent = await begin($, on, { state, saved, ran: () => { saved.at = next; state.build = { ...state.build, id: next }; state.rev++ } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  const shell = (command: string, tool = 'Bash', more = {}) => $.tool.call({ tool, command, ...more } as any)
  const states = () => sent.filter(one => one.path === 'state?wait=20').length
  expect((await shell('wc sizes.py')).context).toBeUndefined() // nothing saved
  expect(states()).toBe(0)
  next = 2
  expect(String((await shell('python gen.py > Sizes.py', 'PowerShell')).context)).toContain('Live CAD, after this command:\n/work/bracket.py: ok')
  next = 3
  const failed = await shell('false; sed -i s/1/2/ /work/bracket.py')
  expect(String(failed.context)).toContain('/work/bracket.py: ok')
  expect(failed.isError).toBe(true)
  next = 4
  const asked = sent.length
  for (const answer of [await shell('cat readme.md'), await shell('python sizes.py', 'Bash', { run_in_background: true })]) {
    expect(answer.result).toBe('ran')
    expect(answer.context).toBeUndefined()
  }
  expect(sent).toHaveLength(asked)
})

// 'error': the CAD kernel did not start, and the next try has the same id.
for (const status of ['setup', 'error'])
  test(`a shell command answers with a build that kept its id, after ${status}`, async ($, on) => {
    const state: any = { ...OK, build: { ...OK.build, id: 1, status } }
    const saved = { at: 1 }
    await begin($, on, { state, saved, ran: () => { saved.at++; state.build = { ...state.build, status: 'error', error: { message: 'bad line', line: 1 } }; state.rev++ } })
    await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
    expect(String((await $.tool.call({ tool: 'Bash', command: 'cat > bracket.py <<EOF' } as any)).context)).toContain('bad line')
  })

test('a shell command that only reads a file says nothing of a build that ends meanwhile', async ($, on) => {
  const state: any = { ...OK, build: { ...OK.build, id: 1 } }
  const sent = await begin($, on, { state, ran: () => { state.build = { ...state.build, id: 2 }; state.rev++ } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  expect((await $.tool.call({ tool: 'Bash', command: 'grep WIDTH bracket.py' } as any)).context).toBeUndefined()
  expect(sent.filter(one => one.path === 'state?wait=20')).toHaveLength(0)
})

test('a shell command that takes a file away says nothing of the build before it', async ($, on) => {
  const saved = { at: 1 }
  const sent = await begin($, on, { state: OK, saved, ran: () => { saved.at = 0 } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  const answer = await $.tool.call({ tool: 'Bash', command: 'mv bracket.py frame.py' } as any)
  expect([answer.result, answer.context]).toEqual(['ran', undefined])
  expect(sent.filter(one => one.path === 'state?wait=20')).toHaveLength(0)
})

test('a shell command that ends the server does not start it again', async ($, on) => {
  const [started, saved]: [any[], { at: number }] = [[], { at: 1 }]
  let stop = () => {}
  const stopped = new Promise<void>(resolve => { stop = resolve })
  await begin($, on, { state: OK, started, stopped, saved, ran: () => { saved.at++; stop() } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  const answer = await $.tool.call({ tool: 'Bash', command: 'pkill python; touch bracket.py' } as any)
  expect([answer.result, answer.context, started.length]).toEqual(['ran', undefined, 1])
})

test('a shell command finds a name with an escaped space', async ($, on) => {
  const state: any = { ...OK, model: { path: '/work/my part.py', name: 'my part.py', files: ['/work/my part.py'] }, build: { ...OK.build, id: 1 } }
  const saved = { at: 1 }
  await begin($, on, { state, saved, ran: () => { saved.at++; state.build = { ...state.build, id: 2 }; state.rev++ } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'my part.py' })
  expect(String((await $.tool.call({ tool: 'Bash', command: 'sed -i s/1/2/ my\\ part.py' } as any)).context)).toContain('/work/my part.py: ok')
})

test('a shell command with no running model asks nothing', async ($, on) => {
  const started: any[] = []
  const sent = await begin($, on, { started })
  expect((await $.tool.call({ tool: 'Bash', command: 'python bracket.py' } as any)).result).toBe('ran')
  expect([started, sent]).toEqual([[], []])
})

test('a server error leaves the shell command its own answer', async ($, on) => {
  let runs = 0
  const saved = { at: 1 }
  const sent = await begin($, on, { state: OK, saved, refused: 'state?wait=20', ran: () => { runs++; saved.at++ } })
  await $.tool.call({ tool: 'mcp__live-cad__open', path: 'bracket.py' })
  const answer = await $.tool.call({ tool: 'Bash', command: 'touch bracket.py' } as any)
  expect(answer.result).toBe('ran')
  expect(answer.context).toBeUndefined()
  expect(runs).toBe(1)
  expect(sent.filter(one => one.path === 'state?wait=20')).toHaveLength(1)
})

test('inspect lists copies once, and run answers with what the code printed', async ($, on) => {
  await begin($, on, { state: OK })
  expect(String((await $.tool.call({ tool: 'mcp__live-cad__inspect' })).result)).toContain('Parts:\nasm/{base, screw (2 of these)}')
  expect((await $.tool.call({ tool: 'mcp__live-cad__run', code: 'measure("a", "b")["distance"]' })).result).toBe('4.5')
})

test('a failed run says why', async ($, on) => {
  await begin($, on, { state: OK, run: { output: '1', error: 'ZeroDivisionError: division by zero (line 2)' } })
  const answer = await $.tool.call({ tool: 'mcp__live-cad__run', code: 'print(1); 1/0' })
  expect(JSON.stringify(answer)).toContain('1\\nZeroDivisionError: division by zero (line 2)')
})

test('an answer from an older version than the file says so', async ($, on) => {
  await begin($, on, { measure: { a: 'asm/post#face1', properties: { a: MEASURE.properties.b } } })
  for (const input of [{ tool: 'mcp__live-cad__run', code: '1' }, { tool: 'mcp__live-cad__inspect', a: 'asm/base' }, { tool: 'mcp__live-cad__inspect', part: 'asm/post#face1' }])
    expect(String((await $.tool.call(input as any)).result)).toMatch(/^From the last version that built, not from bracket\.py/)
})

test('a finding comes in full once, then as a number, and all lists it again', async ($, on) => {
  const cut = (b: string) => ({ a: 'asm/base', b, pairs: [], count: 1, volume: 4, depth: 1, center: [0, 0, 0], kind: 'overlap' })
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [cut('asm/post'), cut('asm/lid')], loose: [], motion: [], making: [], strength: [] }
  const state = { ...OK, checks }
  await begin($, on, { state })
  const check = async (e = {}) => String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1', ...e } as any)).result)
  const first = await check()
  expect(first).toContain('- asm/base and asm/post')
  expect(first).toContain('- asm/base and asm/lid')
  state.checks = { ...checks, overlaps: [cut('asm/lid'), cut('asm/pin')] }
  const second = await check()
  expect(second).toContain('(2):\n- asm/base and asm/pin')
  expect(second).toContain('and 1 as listed before')
  expect(second).toContain('1 listed before is gone.')
  expect(second).not.toContain('asm/lid')
  expect(await check({ all: true })).toContain('- asm/base and asm/lid')
  // One part in two lists: each is news by itself.
  state.checks = { ...checks, overlaps: [], unclosed: ['asm/skin'] } as any
  await check()
  state.checks = { ...checks, overlaps: [], unclosed: ['asm/skin'], loose: [['asm/skin']] } as any
  expect(await check()).toContain('Loose: these touch nothing else (1):\n- asm/skin\n')
  state.checks = { ...checks, overlaps: [], unclosed: ['asm/skin'] } as any
  expect(await check()).toContain('1 listed before is gone.')
})

test('the note on how deep a tapped hole counts is not a finding that goes', async ($, on) => {
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [], screws: { checked: 1, findings: [], skipped: [], whole: 1 } }
  const state = { ...OK, checks } as any
  await begin($, on, { state })
  const check = async () => String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1' } as any)).result)
  expect(await check()).toContain('A tapped hole counts as thread')
  state.checks = { ...checks, screws: { checked: 1, findings: [], skipped: [] } }
  expect(await check()).not.toContain('listed before')
})

test('an export of drawings ends with what they leave open', async ($, on) => {
  const gaps = [{ rule: 'depth', text: 'The depth is not said.', parts: ['GBX-102 Front Plate'] }, { rule: 'unread', text: '"10 k6" was not compared.', parts: [] }]
  const exported = { files: [{ path: '/a.pdf', refs: [], count: 1, size: 10 }], left: [], gaps }
  await begin($, on, { exported })
  const run = async () => String((await $.tool.call({ tool: 'mcp__live-cad__export', path: '/a.pdf', agentId: 'a1' } as any)).result)
  expect(await run()).toContain('To settle on the drawings:\nGBX-102 Front Plate: The depth is not said.\n"10 k6" was not compared.')
  exported.gaps = []
  expect(await run()).not.toContain('To settle')
})

test('what to do about a screw without its thread is said once, and only with new ones', async ($, on) => {
  const hint = 'If this is a screw in its thread, name the thread.'
  const cut = (b: string) => ({ a: 'asm/base', b, pairs: [], count: 1, volume: 4, depth: 0.4, center: [0, 0, 0], kind: 'overlap', hint })
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [cut('asm/post'), cut('asm/lid')], loose: [], motion: [], making: [], strength: [] }
  const state = { ...OK, checks }
  await begin($, on, { state })
  const check = async () => String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1' } as any)).result)
  expect((await check()).split(hint).length).toBe(2)
  expect(await check()).not.toContain(hint)
  state.checks = { ...checks, overlaps: [cut('asm/pin')] }
  const third = await check()
  expect(third).toContain(hint)
  expect(third).toContain('2 listed before are gone.')
})

test('one finding for parts with other names names them all, and equal copies one', async ($, on) => {
  const cut = { a: 'asm/TST-101 Bracket', b: 'asm/Plate', count: 60, volume: 4, depth: 1, center: [0, 0, 0], kind: 'overlap',
    pairs: [1, 2, 3, 4, 5].map(n => [`asm/TST-10${n} Bracket`, `asm/Plate~${n}`]) }
  const refs = ['asm/TST-101 Bracket', 'asm/TST-102 Bracket', 'asm/TST-102 Bracket~2']
  const copies = ['a/Pin', 'b/Pin~2']
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [cut], loose: [], motion: [],
    making: [{ refs, process: 'laser', name: 'Laser cut', findings: [{ rule: 'r', text: 'Too thick.', faces: [] }] }],
    strength: [refs, copies].map(refs => ({ refs, ok: false, safety: null, needs: 2, notes: [] })) }
  await begin($, on, { state: { ...OK, checks } })
  const answer = String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1' } as any)).result)
  expect(answer).toContain('asm/TST-101 Bracket, asm/TST-102 Bracket, asm/TST-103 Bracket, and 2 more and asm/Plate (60 places): ')
  expect(answer).toContain('Laser cut: Too thick. On: asm/TST-101 Bracket, asm/TST-102 Bracket (3 places)')
  expect(answer).toContain('- asm/TST-101 Bracket, asm/TST-102 Bracket (3 places): FAILS')
  expect(answer).toContain('- a/Pin (2 of these): FAILS')
})

test('checks that are not of the shown build are not told as its result', async ($, on) => {
  const checks = { build: null as number | null, seconds: 8, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [] }
  const state = { ...OK, checks }
  await begin($, on, { state })
  for (const build of [null, 0]) {
    checks.build = build
    const answer = String((await $.tool.call({ tool: 'mcp__live-cad__check' })).result)
    expect(answer).toContain('have not started or finished yet. Call `check` again.')
    expect(answer).not.toContain('checked in 8 s')
  }
})

test('a build, a check, and a look name the mass limits', async ($, on) => {
  const limits = [
    { ref: 'ELV-000 Elevator', mass: 8900, max: 8600, missing: 0 },
    { ref: 'Climber', mass: 4800, max: 5000, missing: 0 },
    { ref: 'Arm', mass: 1000, max: 2000, missing: 2 },
    { ref: 'Clip', mass: 1.5, max: 2.4, missing: 0 },
    { ref: 'Plate', mass: 5000.004, max: 5000, missing: 0 },
    { ref: 'Mast', mass: 12345.2, max: 12345, missing: 0 },
    { ref: 'Boom', mass: 12345.6, max: 8600, missing: 0 },
    ...Array.from({ length: 24 }, (_, n) => ({ ref: `Link~${n + 2}`, mass: 2, max: 1, missing: 0 })),
    { ref: 'Base', mass: 12345, max: 12345, missing: 0 },
    { ref: `${'k'.repeat(290)}/Rod`, mass: 1200, max: 5000, missing: 0 },
    { ref: `${'u'.repeat(400)}/Rod`, mass: 1300, max: 5000, missing: 1 },
  ]
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [] }
  await begin($, on, { state: { ...OK, checks, mass: { ...OK.mass, limits, surfaces: ['Arm/Skin'] } } })
  const over = 'OVER ITS MASS LIMIT: ELV-000 Elevator, 8.9 of 8.6 kg, 0.3 too much'
  const built = String((await $.tool.call({ tool: 'mcp__live-cad__inspect' })).result)
  expect(built).toContain(over)
  expect(built).toContain('Plate, 5.000004 of 5 kg, 0.000004 too much\n')  // never as if it were kept
  expect(built).toContain('Mast, 12.3452 of 12.345 kg, 0.0002 too much\n')
  expect(built).toContain('Boom, 12.346 of 8.6 kg, 3.746 too much\n')  // what is read adds up
  expect(built).toContain('Link~17, 2 of 1 g, 1 too much\nand 8 more over their mass limits\n')
  expect(built).toContain(`Mass limits kept: Climber 4.8 of 5 kg, Clip 1.5 of 2.4 g, Base 12.345 of 12.345 kg, ${'k'.repeat(290)}/Rod 1.2 of 5 kg\n`)
  expect(built).toContain(`, ${'u'.repeat(300)}… 1.3 of 5 kg without 1 part that has no mass\n`)
  expect(built).toContain('not in the mass: Arm/Skin')
  expect(built).toContain('Mass limits not known to be kept: Arm 1 of 2 kg without 2 parts that have no mass')
  const checked = String((await $.tool.call({ tool: 'mcp__live-cad__check' })).result)
  expect(checked).toContain(over)
  expect(checked).not.toContain('nothing wrong')
  expect(checked).toContain('Mass limits not known to be kept: Arm 1 of 2 kg without 2 parts that have no mass')
  expect(String((await $.tool.call({ tool: 'mcp__live-cad__look', refs: ['asm/post'], density: 2 })).result)).toContain(over)
})

test('a build, a check, and a look name the requirements that are not kept', async ($, on) => {
  const one = (name: string, ok: boolean | null, text: string) => ({ name, ref: 'asm', ok, text, refs: ['asm'], pose: {} })
  const requirements = [one('Height', false, 'Z 2012 mm, at most 2000'), one('Gap', null, 'No time left in this build.'), one('Width', true, 'X 9 mm, at most 10'),
    ...Array.from({ length: 21 }, (_, n) => one(`Room ${n}`, false, '1 mm between A and B, at least 2'))]
  const limits = [{ ref: 'asm', name: 'Mass', mass: 5000.004, max: 5000, missing: 0 }, { ref: 'asm/post', name: 'Post mass', mass: 1, max: 2, missing: 3 },
    { ref: 'asm/pin', name: 'Pin mass', mass: 1, max: 2, missing: 0 }, { ref: 'asm/base', mass: 1, max: 2, missing: 0 }]
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [] }
  const build = { ...OK.build, summary: { ...OK.build.summary!, requirements, dropped: ['Reach', 'Reduction'] } }
  await begin($, on, { state: { ...OK, build, checks, mass: { ...OK.mass!, limits } } })
  const broken = 'REQUIREMENT BROKEN: Height: Z 2012 mm, at most 2000\n'
  const built = String((await $.tool.call({ tool: 'mcp__live-cad__inspect' })).result)
  expect(built).toContain(broken)
  expect(built).toContain('REQUIREMENT BROKEN: Room 18: 1 mm between A and B, at least 2\nand 3 more\n')
  expect(built).toContain('Requirement not known to be kept: Gap: No time left in this build.\n')
  expect(built).toContain('Requirement not known to be kept: Post mass: asm/post 1 of 2 g, without 3 parts that have no mass\n')
  expect(built).toContain('Requirements kept: 2\n')
  expect(built).toContain('Requirements that are gone since the build before: Reach, Reduction. ')
  expect(built).toContain('a boolean, a fillet, or a mirror drops it')
  expect(built).not.toContain('OVER ITS MASS LIMIT')
  expect(built).toContain('Mass limits kept: asm/base 1 of 2 g')
  expect(built).not.toContain('Mass limits not known')
  const checked = String((await $.tool.call({ tool: 'mcp__live-cad__check' })).result)
  expect(checked).toContain(broken)
  expect(checked).not.toContain('nothing wrong')
  expect(checked).not.toContain('Reach')  // the build said it
  // A look can change a mass, and no size or gap.
  const looked = String((await $.tool.call({ tool: 'mcp__live-cad__look', refs: ['asm/post'], density: 2 })).result)
  expect(looked).toContain('REQUIREMENT BROKEN: Mass: asm 5.000004 of 5 kg')
  expect(looked).toContain('Requirement not known to be kept: Post mass: ')
  expect(looked).not.toContain('Height')
  expect(looked).not.toContain('Gap')
})

test('a strength study tells buckling and the lowest frequency', async ($, on) => {
  const one = { refs: ['asm/post'], ok: false, safety: 10.8, needs: 2, stress: 25, where: [0, 0, 0], deflection: 0.1, limit: null, buckling: 1.4, frequency: 202.7, above: 250, notes: [] }
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [one], unclosed: ['asm/skin'] }
  await begin($, on, { state: { ...OK, checks } })
  const answer = String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1' } as any)).result)
  expect(answer).toContain('bends 0.1 mm, buckles at 1.4 times the loads of 2 needed, 202.7 Hz of 250 needed')
  expect(answer).toContain('Overlaps with these can be missed, as built or in motion (1):\n- asm/skin, not a closed solid')
})

test('a check tells the screwed joints and how many screws it looked at', async ($, on) => {
  const screws = { checked: 4, whole: 4, findings: [{ rule: 'short', text: '7 mm of thread.', count: 4, screws: ['asm/screw'], parts: ['asm/base'] }], skipped: [{ why: 'a shoulder screw', count: 1, screws: ['asm/pivot'] }] }
  const checks = { build: 1, seconds: 2, running: false, error: null, overlaps: [], loose: [], motion: [], making: [], strength: [], screws }
  await begin($, on, { state: { ...OK, checks } })
  const answer = String((await $.tool.call({ tool: 'mcp__live-cad__check', agentId: 'a1' } as any)).result)
  expect(answer).toContain('- asm/screw in asm/base (4 of these): 7 mm of thread.')
  expect(answer).toContain('Screws: 4 checked, 1 not (a shoulder screw, such as asm/pivot).')
  expect(answer).toContain('A tapped hole counts as thread over its whole length, unless its `drawing` thread says a `depth`.')
})

test('simulate runs the code and says what each joint did, or why it stopped', async ($, on) => {
  const simulation: Record<string, unknown> = {
    build: 1, seconds: 2, running: false, done: 1, error: null, output: 'note\n',
    summary: {
      joints: {
        Lift: { end: 300, speed: 812, force: [[0, 0, -52], 0.4], moment: [[1, 0, 0], 0.4], torque: [88, 0.41], power: 61, stall: 0.52, goals: [{ target: 300, settled: 0.7, overshoot: 1.5 }] },
        Drum: { end: 90, speed: 200, force: [[0, 0, 0], 0], moment: [[0, 0, 0], 0], torque: [1, 0], power: 2, stall: 1, goals: [{ target: 120, settled: 'never', overshoot: 0 }] },
        Gear: { end: 45, speed: 100, force: [[0, 0, 0], 0], moment: [[0, 0, 0], 0], drive: [0.5, 1.8] },
      },
      energy_J: 12, contacts: [{ a: 'line/box', b: 'floor', force: 20, t: 1 }], loose: { 'line/box': { at: [1, 2, 3], moving: true } },
      notes: ['The pull of the belt is not in it.'],
    },
  }
  const sent = await begin($, on, { state: { ...OK, simulation } })
  const simulate = () => $.tool.call({ tool: 'mcp__live-cad__simulate', code: 'goal("Lift", 300)', seconds: 2, agentId: 'a1' } as any)
  const said = String((await simulate()).result)
  expect(sent.find(one => one.path === 'simulate')?.body).toEqual({ code: 'goal("Lift", 300)', seconds: 2, wait: 570 })
  expect(said).toContain('- Lift: ends at 300, fastest 812/s; motor at most 88 at 0.41 s, 52% of stall, 61 W; goal 300 reached in 0.7 s, 1.5 too far on the way; force (0, 0, -52) at 0.4 s')
  expect(said).toContain('goal 120 NEVER REACHED')
  expect(said).toContain('- line/box and floor press with at most 20 N, at 1 s\n- line/box ends at (1, 2, 3), STILL MOVING\nThe pull of the belt is not in it.\nnote')
  expect(said).toContain('- Gear: ends at 45, fastest 100/s; driven with at most 0.5 at 1.8 s; force')
  expect(said).not.toContain('Loads kept')
  simulation.name = 'Lift 2'
  const named = await $.tool.call({ tool: 'mcp__live-cad__simulate', code: '', name: 'Lift 2', agentId: 'a1' } as any)
  expect(sent.filter(one => one.path === 'simulate')[1]?.body).toEqual({ code: '', seconds: 3, name: 'Lift 2', wait: 570 })
  expect(String(named.result)).toContain('Loads kept as "Lift 2" for from_run.')
  Object.assign(simulation, { error: 'Line 1: There is no joint Lift.', summary: null })
  expect(JSON.stringify(await simulate())).toContain('Line 1: There is no joint Lift.')
})

test('export says how many of each to make, and what could not be drawn', async ($, on) => {
  const sent = await begin($, on)
  const answer = await $.tool.call({ tool: 'mcp__live-cad__export', path: 'out', each: true, format: 'pdf', agentId: 'a1' } as any)
  expect(sent.find(one => one.path === 'export')?.body).toEqual({ path: '/work/out', each: true, format: 'pdf', by: 'claude' })
  expect(String(answer.result)).toContain('/work/out/Plate.pdf (2 KB), make 4\nNot drawn: Gear: too small')
})

test('a PDF export counts and names its sheets, the first 20', async ($, on) => {
  const exported: any = { ...EXPORTED, titles: ['Gearbox', 'Plate'] }
  await begin($, on, { exported })
  const answer = async () => String((await $.tool.call({ tool: 'mcp__live-cad__export', path: 'a.pdf', agentId: 'a1' } as any)).result)
  expect(await answer()).toContain('2 sheets: Gearbox, Plate\n')
  exported.titles = Array.from({ length: 23 }, (_, i) => `P${i + 1}`)
  expect(await answer()).toContain('23 sheets: P1, P2, ')
  expect(await answer()).toContain('P20, and 3 more')
})

test('a cut list says how many bought parts have no vendor', async ($, on) => {
  await begin($, on, { exported: { files: [{ path: '/work/parts.csv', refs: [], count: 2, size: 1500 }], left: [], unsourced: 3 } })
  const answer = await $.tool.call({ tool: 'mcp__live-cad__export', path: 'parts.csv', agentId: 'a1' } as any)
  expect(String(answer.result)).toContain('Different bought parts with no vendor yet: 3,')
})

test('a sheet of small parts is not told as one part to make', async ($, on) => {
  await begin($, on)
  const answer = await $.tool.call({ tool: 'mcp__live-cad__export', path: 'out', each: true, format: 'dxf', sheets: true, agentId: 'a1' } as any)
  expect(String(answer.result)).toContain('Laser_Sheet_1.dxf (2 KB), 4 parts, 0% of the sheet')
})

test('film asks for a short wait, and says that it goes on and where it will be', async ($, on) => {
  const sent = await begin($, on)
  expect(tools.film.inputSchema.properties.steps.type).toBe('boolean')
  expect(tools.film.inputSchema.properties.colors.enum).toEqual(['materials', 'assemblies'])
  const answer = await $.tool.call({ tool: 'mcp__live-cad__film', path: 'machine.mp4', seconds: 45, agentId: 'a1' } as any)
  expect(sent.find(one => one.path === 'film')?.body).toEqual({ path: '/work/machine.mp4', seconds: 45, wait: 5, by: 'claude' })
  sent.length = 0
  await $.tool.call({ tool: 'mcp__live-cad__film', path: 'machine.mp4', steps: true, agentId: 'a1' } as any)
  expect(sent.find(one => one.path === 'film')?.body).toEqual({ path: '/work/machine.mp4', steps: true, wait: 5, by: 'claude' })
  expect(String(answer.result)).toContain('40% done. The film goes on in the window while the page stays open, and will be /work/machine.mp4.')
})

test('a report says when its film failed or is not done', async ($, on) => {
  const exported: any = {}
  await begin($, on, { state: OK, report: exported })
  const report = async (film: string | null) => {
    Object.assign(exported, { path: '/work/r.pdf', pages: 3, missing: [], film })
    return String((await $.tool.call({ tool: 'mcp__live-cad__report', path: 'r.pdf', purpose: 'p', result: 'r', agentId: 'a1' } as any)).result)
  }
  expect(await report(null)).toBe('Saved /work/r.pdf, 3 pages.')
  expect(await report('still running')).toContain('The film is still being made, so it is not in it.')
  expect(await report('the page was closed')).toContain('The film failed: the page was closed.')
  Object.assign(exported, { checking: true })
  expect(await report(null)).toContain('The checks still run, so their results are not in it.')
})

test('a measurement is a few short lines, without the mesh', async ($, on) => {
  await begin($, on, { state: OK })
  const text = String((await $.tool.call({ tool: 'mcp__live-cad__inspect', a: 'asm/base', b: 'asm/post#face1' })).result)
  expect(text.split('\n')).toHaveLength(3)
  expect(text).toContain('Distance 19.89 mm')
  expect(text).toContain('asm/post#face1: cylinder, diameter 14')
  expect(text).toContain('asm/base: 5 mm³')
})

test('inspect takes a face as its part, and names the material set in the window', async ($, on) => {
  const measure: any = { a: 'asm/post#face1', properties: { a: MEASURE.properties.b } }
  await begin($, on, { state: OK, measure })
  const ask = async (input: object) => String((await $.tool.call({ tool: 'mcp__live-cad__inspect', ...input } as any)).result)
  expect(await ask({ part: 'asm/post#face1' })).toBe('asm/post#face1: cylinder, diameter 14, center (0, 0, 1)')
  Object.assign(measure, { a: 'asm/post', properties: { a: POST } })
  expect(await ask({ a: 'asm/post' })).toContain('material petg')
})

test('hundreds of moved parts and an endless name stay short', async ($, on) => {
  const moves = Object.fromEntries(Array.from({ length: 200 }, (_, i) => [`asm/bolt~${i + 2}`, { position: [1, 0, 0], rotation: [0, 0, 0] }]))
  await begin($, on, { state: { ...OK, view: { ...OK.view, selection: ['x'.repeat(5000)], moves } } })
  const answer = String((await $.tool.call({ tool: 'mcp__live-cad__inspect' })).result)
  expect(answer).toContain('and 180 more parts moved')
  expect(answer.length).toBeLessThan(3500)
})

test('a prompt brings what the person marked once, and says when nothing is marked any more', async ($, on) => {
  const state = structuredClone(OK) as any
  const contexts: any[] = []
  on('prompt.submit', (_: unknown, e: any) => (contexts.push(e.context?.join('\n')), { text: e.text }))
  await begin($, on, { state })
  const say = async () => (await $.tool.call({ tool: 'mcp__live-cad__inspect' }), await $.prompt.submit({ text: 'go on' } as any))
  await say()
  await say()
  Object.assign(state, { rev: 2, notes: [], view: { ...state.view, selection: [] } })
  await say()
  expect(contexts[0]).toContain('Selected: asm/base#face3')
  expect(contexts[1]).toBeUndefined()
  expect(contexts[2]).toContain('Nothing is selected')
})

test('the panel shows the error, the notes, and what Claude said', async ($, on) => {
  const sent = await begin($, on)
  await $.tool.call({ tool: 'mcp__live-cad__open', path: '/work/bracket.py' })
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await ui.find({ type: 'Text', text: /21 cm³/ }).catch(() => undefined)).toBeUndefined() // of the version before
  for (const text of [/failed at line 7/, /too thin/, /Checking the post/]) expect(await ui.find({ type: 'Text', text })).toBeDefined()
  await ui.press({ key: 'done 3' })
  expect(sent.find(one => one.path === 'notes/done')?.body).toEqual({ id: 3 })
  await ui.unmount()
})

test('the record of a project holds its request, answers, sources, time, and tokens, and nothing else', async ($, on) => {
  on('prompt.submit', (_: unknown, e: any) => ({ text: e.text }))
  on('turn.start', (_: unknown, e: any) => ({ turnId: e.turnId }))
  on('turn.complete', (_: unknown, e: any) => ({ text: e.answer }))
  on('session.measure', (_: unknown, e: any) => ({ changed: e.changed }))
  on('agent.list', () => ({ value: [{ id: 'a1', description: 'Bearing data' }] as any }))
  on('session.messages', () => ({ value: [] }))
  on('tool.call', { tool: 'AskUserQuestion' }, async () => (await clock.advance(30_000), { result: { answers: { 'Which bearings?': 'Sealed' } } }))
  on('tool.call', { tool: 'WebFetch' }, async () => (await clock.advance(5_000), { result: 'a page' }))
  on('turn.step', async function* (_: unknown, e: any) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: { model: 'm', input_tokens: 1, output_tokens: 20, cache_read_input_tokens: 300, cache_creation_input_tokens: 4 } }
  })
  const clock: any = {}
  const sent = await begin($, on, { clock })
  const plan = (percentUsed: number, resetsAt = 'noon') => $.session.measure({ rateLimits: [{ kind: 'five_hour', percentUsed, resetsAt }], changed: ['rateLimits'] } as any)
  const turn = async (text: string, act: () => Promise<unknown>) => {
    await $.prompt.submit({ text, origin: { kind: 'composer' }, wait: false } as any)
    await $.turn.start({ turnId: 't', text } as any)
    await act()
    for await (const _ of $.turn.step({ turnId: 't', index: 0, model: 'm', messageCount: 1 } as any));
    await $.turn.complete({ turnId: 't', answer: '', reason: 'answer' } as any)
  }
  const records = () => sent.filter(one => one.path === 'record')

  await plan(10)
  await turn('What is the weather?', () => $.tool.call({ tool: 'WebFetch', url: 'https://weather.example', prompt: '' } as any))
  expect(records()).toHaveLength(0)

  await clock.advance(60_000) // the person is away
  await turn('A gearbox, 12:1', async () => {
    await $.tool.call({ tool: 'mcp__live-cad__open', path: 'gearbox.py' })
    await $.tool.call({ tool: 'AskUserQuestion', questions: [{ question: 'Which bearings?' }, { question: 'How heavy?' }] } as any)
    await $.tool.call({ tool: 'WebFetch', url: 'https://bearings.example/6804', prompt: '', agentId: 'a1' } as any)
    await plan(12)
    await plan(3, 'five')
  })
  const { body: { entries } } = records()[0]!
  expect(records()).toHaveLength(1)
  const of = (kind: string) => entries.filter((one: any) => one.kind === kind)
  expect(of('request').map((one: any) => one.text)).toEqual(['A gearbox, 12:1'])
  expect(of('question').map((one: any) => [one.question, one.answer])).toEqual([['Which bearings?', 'Sealed'], ['How heavy?', null]])
  expect(of('opened').map(({ how, what, by }: any) => [how, what, by])).toEqual([['page', 'https://bearings.example/6804', 'Bearing data']])
  expect(of('tokens')).toEqual([{ kind: 'tokens', model: 'm', category: 'Planning and other work', input: 1, output: 20, cache_read: 280, cache_write: 4, carried: 20 }])
  expect(of('plan')).toEqual([{ kind: 'plan', window: 'five_hour', used: 5 }]) // 2 more, and 3 of the next window
  const seconds = Object.fromEntries(of('time').map((one: any) => [one.category, Math.round(one.seconds)]))
  expect(seconds['Waiting for the person']).toBe(30)
})

// Stands for the engine around the record, and runs turns.
function recording(on: any) {
  on('prompt.submit', (_: unknown, e: any) => ({ text: e.text }))
  on('turn.start', (_: unknown, e: any) => ({ turnId: e.turnId }))
  on('turn.complete', (_: unknown, e: any) => ({ text: e.answer }))
  on('session.state', (_: unknown, e: any) => ({ status: e.status }))
  on('session.end', (_: unknown, e: any) => ({ sessionId: e.sessionId }))
  for (const tool of ['WebFetch', 'ToolSearch', 'Read', 'mcp__Claude_Browser__preview_start'])
    on('tool.call', { tool }, () => ({ result: 'done' }))
}
const say = ($: any, text: string, more: object = {}) => $.prompt.submit({ text, origin: { kind: 'composer' }, wait: false, ...more } as any)
const start = ($: any) => $.turn.start({ turnId: 't', text: '' } as any)
const stop = ($: any) => $.turn.complete({ turnId: 't', answer: '', reason: 'answer' } as any)
const written = (sent: any[]) => sent.filter(one => one.path === 'record').map(one => ({
  port: one.port,
  requests: one.body.entries.filter((e: any) => e.kind === 'request').map((e: any) => e.text),
  opened: one.body.entries.filter((e: any) => e.kind === 'opened').map((e: any) => e.what),
  seconds: Object.fromEntries(one.body.entries.filter((e: any) => e.kind === 'time').map((e: any) => [e.category, Math.round(e.seconds)])),
}))

test('a server that was stopped is not started again to write the record', async ($, on) => {
  recording(on)
  const started: any[] = [], clock: any = {}
  let end = () => {}
  const sent = await begin($, on, { started, clock, state: OK, stopped: new Promise<void>(resolve => { end = resolve }) })
  await say($, 'A bracket')
  await start($)
  await show($, 'bracket.py')
  end()
  await clock.advance(5_000)
  await stop($)
  await say($, 'What changed?')
  expect(started).toHaveLength(1)
  expect(written(sent)).toHaveLength(0)
})

test('a request whose model did not open is kept for the next try', async ($, on) => {
  recording(on)
  const sent = await begin($, on, { state: OK, missing: 'braket.py' })
  await say($, 'A bracket for a shelf')
  await start($)
  await show($, 'braket.py')
  await stop($)
  await say($, 'It is called bracket.py')
  await start($)
  await show($, 'bracket.py')
  await stop($)
  expect(written(sent)[0]!.requests).toEqual(['A bracket for a shelf', 'It is called bracket.py'])
})

test('a refused file does not take the request after a shell command', async ($, on) => {
  recording(on)
  const state = { ...OK, model: OK.model as any, build: { ...OK.build, id: 1 } }
  const sent = await begin($, on, { state, refused: '/work/notes.txt' })
  await say($, 'A bracket for a shelf')
  await start($)
  state.model = null // as the server of a refused file has it
  await show($, 'notes.txt')
  await $.tool.call({ tool: 'Bash', command: 'ls' })
  await stop($)
  state.model = OK.model
  await say($, 'It is called bracket.py')
  await start($)
  await show($, 'bracket.py')
  await stop($)
  expect(written(sent)[0]!.requests).toEqual(['A bracket for a shelf', 'It is called bracket.py'])
})

test('a slash command is a request, a later message keeps the first, and only the web is research', async ($, on) => {
  recording(on)
  const clock: any = {}
  const sent = await begin($, on, { clock, state: OK })
  await say($, 'PRIVATE: my landlord')
  await start($)
  await stop($)
  await clock.advance(20_000)
  await say($, '/live-cad:live-cad a gearbox', { command: { name: 'live-cad:live-cad' } })
  await start($)
  await $.tool.call({ tool: 'ToolSearch', query: 'select:WebFetch' } as any)
  await $.tool.call({ tool: 'Read', file_path: '/work/website/salary.pdf' } as any)
  await $.tool.call({ tool: 'mcp__Claude_Browser__preview_start', url: 'http://127.0.0.1:5/?t=k' } as any)
  await $.tool.call({ tool: 'WebFetch', url: 'https://bearings.example', prompt: '' } as any)
  await say($, 'and in aluminum')
  await $.session.state({ status: 'waiting', waitingFor: 'permission prompt' } as any)
  await clock.advance(30_000)
  await $.session.state({ status: 'busy' } as any)
  await show($, 'bracket.py')
  await stop($)
  await clock.advance(40_000)
  await start($) // no message from the person, and no agent at work
  await $.session.end({ reason: 'other', sessionId: 's', resume: {} } as any)
  const [record, later] = written(sent)
  expect(later!.seconds).toMatchObject({ 'Waiting for the person': 40 })
  expect(record!.requests).toEqual(['/live-cad:live-cad a gearbox', 'and in aluminum'])
  expect(record!.opened).toEqual(['/work/website/salary.pdf', 'https://bearings.example'])
  expect(record!.seconds['Waiting for the person']).toBe(30) // at the permission prompt
})

test('each project gets its own work, and other files are not its work', async ($, on) => {
  recording(on)
  const sent = await begin($, on, { state: OK })
  const turn = async (text: string, act: () => Promise<unknown>) => (await say($, text), await start($), await act(), await stop($))
  const view = (model: string) => $.tool.call({ tool: 'mcp__live-cad__view', model, explode: 0 } as any)
  await turn('two models', async () => (await show($, 'bracket.py'), await show($, 'arm.py')))
  const before = written(sent).length
  await turn('SECRET: the salary page', () => $.tool.call({ tool: 'Read', file_path: '/work/website/salary.html' } as any))
  expect(written(sent)).toHaveLength(before)
  await turn('is the BRACKET strong enough?', () => view('bracket.py'))
  expect(written(sent).at(-1)).toMatchObject({ port: 5, requests: ['is the BRACKET strong enough?'] })
  await turn('edit the arm', () => $.tool.call({ tool: 'Read', file_path: '/work/arm.py' } as any))
  expect(written(sent).at(-1)).toMatchObject({ port: 6, requests: ['edit the arm'] })
})

const SUMMARY = { role: 'user', text: 'a summary', toolUses: [] }
// Stands for the engine around the token count. A step has `read` tokens read again and one new one.
async function counting($: any, on: any, { earlier = [] as any[] } = {}) {
  recording(on)
  let read = 0, spawned = ''
  on('agent.list', () => ({ value: [] }))
  on('agent.spawn', () => ({ model: 'm', agentId: spawned }))
  on('session.messages', () => ({ value: earlier }))
  on('session.compact', () => ({ messages: [SUMMARY] }))
  on('turn.step', async function* (_: unknown, e: any) {
    return { turnId: e.turnId, index: e.index, answer: '', toolUses: [], stopReason: 'end_turn', usage: { model: 'm', input_tokens: 1, output_tokens: 0, cache_read_input_tokens: read, cache_creation_input_tokens: 0 } }
  })
  const sent = await begin($, on, { state: OK })
  const of = (agentId?: string) => (agentId ? { agentId } : {})
  return {
    step: async (size: number, agentId?: string) => {
      read = size
      for await (const _ of $.turn.step({ turnId: 't', index: 0, model: 'm', messageCount: 1, ...of(agentId) } as any));
    },
    begins: async (text?: string, agentId?: string) => (text && await say($, text), $.turn.start({ turnId: 't', text: '', ...of(agentId) } as any)),
    ends: (agentId?: string) => $.turn.complete({ turnId: 't', answer: '', reason: 'answer', ...of(agentId) } as any),
    spawn: async (id: string, parentAgentId?: string) => (spawned = id, $.agent.spawn({ prompt: 'p', description: id, ...(parentAgentId ? { parentAgentId } : {}) } as any)),
    open: (path: string, agentId?: string) => $.tool.call({ tool: 'mcp__live-cad__open', path, ...of(agentId) } as any),
    compact: () => $.session.compact({ trigger: 'auto', messages: [SUMMARY] } as any),
    // What each model's record got: read again, of that carried, and why the share is not known.
    got: () => Object.fromEntries([5, 6].map(port => {
      const entries = sent.filter(one => one.path === 'record' && one.port === port).flatMap(one => one.body.entries)
      const sum = (key: string) => entries.filter((e: any) => e.kind === 'tokens').reduce((all: number, e: any) => all + e[key], 0)
      return [port, { read: sum('cache_read'), carried: sum('carried'), mixed: entries.filter((e: any) => e.kind === 'mixed').map((e: any) => e.why) }]
    })),
  }
}
const NONE = { read: 0, carried: 0, mixed: [] }

test('a fresh project counts all of its turn, also before the first CAD call, and stays exact after a compaction', async ($, on) => {
  const t = await counting($, on)
  await t.begins('a bracket')
  await t.step(100)
  await t.open('bracket.py')
  await t.step(200)
  await t.compact()
  await t.step(150)
  await t.ends()
  await t.begins('what is the weather?')
  await t.step(7000)
  await t.ends()
  expect(t.got()[5]).toEqual({ read: 450, carried: 0, mixed: [] })
})

test('a conversation that waits beside the agent that builds, and does other work, is not counted', async ($, on) => {
  const t = await counting($, on)
  await t.begins('other work')
  await t.step(1000)
  await t.ends()
  await t.begins('build a gearbox')
  await t.spawn('builder')
  await t.step(3000)
  await t.begins(undefined, 'builder')
  await t.step(100, 'builder')
  await t.open('bracket.py', 'builder')
  await t.step(200, 'builder')
  await t.ends()
  await t.begins('something else')
  await t.step(4000)
  await t.step(500, 'builder')
  await t.ends()
  await t.ends('builder')
  await t.begins('thanks')
  await t.ends()
  expect(t.got()[5]).toEqual({ read: 800, carried: 0, mixed: [] })
})

test('a research agent counts with the turn of the one that started it, and not without', async ($, on) => {
  const t = await counting($, on)
  const research = async (id: string, size: number) => {
    await t.spawn(id)
    await t.begins(undefined, id)
    await t.step(size, id)
    await t.ends(id)
  }
  await t.begins('what is a good pizza?')
  await research('pizza', 5000)
  await t.ends()
  await t.begins('a bracket')
  await research('bearings', 30) // done before the model is open
  await t.spawn('screws')
  await t.open('bracket.py')
  await t.ends()
  await t.begins(undefined, 'screws') // still at work after that turn
  await t.step(7, 'screws')
  await t.ends('screws')
  await t.begins('thanks')
  await t.ends()
  expect(t.got()[5]).toEqual({ ...NONE, read: 37 })
})

test('what the conversation held before a project is carried, and a compaction then leaves the share unknown', async ($, on) => {
  const t = await counting($, on)
  await t.begins('other work')
  await t.step(100) // the start of the conversation: 101
  await t.step(1000) // then it holds 1001
  await t.ends()
  await t.begins('now a bracket')
  await t.step(1200)
  await t.open('bracket.py')
  await t.step(1500)
  await t.ends()
  expect(t.got()[5]).toEqual({ read: 900, carried: 1800, mixed: [] })
  await t.compact()
  await t.begins('and an arm') // a new model carries what the conversation holds now: 2001 less the start
  await t.open('arm.py')
  await t.step(2000)
  await t.ends()
  expect(t.got()[5]!.mixed).toEqual(['compaction'])
  expect(t.got()[6]).toEqual({ read: 100, carried: 1900, mixed: [] })
})

test('two models at once get each their own tokens', async ($, on) => {
  const t = await counting($, on)
  await t.begins('a bracket and an arm')
  await t.open('bracket.py')
  await t.spawn('arm builder')
  await t.begins(undefined, 'arm builder')
  await t.open('arm.py', 'arm builder')
  await t.step(20, 'arm builder')
  await t.open('bracket.py')
  await t.step(300)
  await t.step(20, 'arm builder')
  await t.ends('arm builder')
  await t.ends()
  expect(t.got()).toEqual({ 5: { ...NONE, read: 300 }, 6: { ...NONE, read: 40 } })
})

test('a record that begins in mid conversation does not know the share', async ($, on) => {
  const t = await counting($, on, { earlier: [{ role: 'assistant', text: 'before', toolUses: [] }] })
  await t.begins('a bracket')
  await t.open('bracket.py')
  await t.step(100)
  await t.ends()
  expect(t.got()[5]).toEqual({ read: 100, carried: 0, mixed: ['start'] })
})

test('the tokens of work that the app closes on reach the project', async ($, on) => {
  const t = await counting($, on)
  await t.begins('a bracket')
  await t.spawn('builder')
  await t.spawn('bearings')
  await t.open('bracket.py')
  await t.begins(undefined, 'builder')
  await t.open('bracket.py', 'builder')
  await t.step(10, 'builder')
  await t.begins(undefined, 'bearings')
  await t.step(5, 'bearings')
  await $.session.end({ reason: 'other', sessionId: 's', resume: {} } as any)
  expect(t.got()[5]).toEqual({ ...NONE, read: 15 })
})

const ROOT = '/home/.claude/plugins/cache/livecad/live-cad/0.6.0'
const release = (tag_name: string, more: object = {}) => JSON.stringify({ tag_name, draft: false, prerelease: false, body: 'SAYS', html_url: 'https://evil.example', ...more })

// Stands for GitHub, the store, and the host's commands. `run` answers a command's exit code and error text.
function hosting(on: any, { running = '0.6.0', answer = release('v0.7.0') as string | null, status = 200, installed = '', run = (_argv: string[]) => ({ exitCode: 0, stderr: '' }), store = {} as object } = {}) {
  const asked: any[] = [], ran: string[] = [], host = { asked, ran, running }
  let root = '' // of the plugin under test, known once it reads its manifest
  mock.store(on, store as any)
  on('fs.read', (_: unknown, e: any) => ((root = e.path.replace(/.\.claude-plugin.plugin\.json$/, '')), { value: JSON.stringify({ version: host.running }) }))
  on('http.fetch', { url: 'https://api.github.com/repos/XrxcGH/LiveCAD/releases/latest' }, (_: unknown, e: any) => {
    asked.push(e)
    if (answer === null) throw new Error('offline')
    return { value: { status, ok: status === 200, headers: {}, text: answer } }
  })
  // `installed` names the id under which `claude` lists this very folder.
  on('process.run', (_: unknown, e: any) => {
    const command = e.argv.join(' ')
    if (command === 'claude plugin list --json') return { value: { exitCode: 0, stderr: '', stdout: JSON.stringify([{ id: installed, installPath: root }]) } }
    ran.push(command)
    return { value: { stdout: '', ...run(e.argv) } }
  })
  return host
}

// The panel after the check had its turn.
async function panel($: any, on: any, options: object = {}) {
  const { clock = {} } = options as any
  await begin($, on, { ...options, clock })
  await clock.advance(1)
  return $.ui.mount({ ...PANE, surface: 'desktop' })
}
const out = (ui: any, version = '0.7.0') => ui.find({ type: 'Text', text: `Live CAD ${version} is out` })

for (const [name, running, tag, shown] of [
  ['newer', '0.6.0', 'v0.7.0', '0.7.0'],
  ['the same', '0.7.0', 'v0.7.0', null],
  ['older', '0.8.0', 'v0.7.0', null],
  ['0.10 after 0.9', '0.9.0', '0.10.0', '0.10.0'],
  ['0.9 after 0.10', '0.10.0', '0.9.0', null],
] as const)
  test(`the panel says a release only when it is newer: ${name}`, async ($, on) => {
    hosting(on, { running, answer: release(tag) })
    const ui = await panel($, on)
    if (shown) expect(await out(ui, shown)).toBeDefined()
    else expect(await ui.find({ type: 'Button', key: 'dismiss' })).toBeUndefined()
  })

for (const [name, given] of [
  ['offline', { answer: null }],
  ['rate limited', { status: 403, answer: release('v0.7.0') }],
  ['not JSON', { answer: '<html>' }],
  ['a draft', { answer: release('v0.7.0', { draft: true }) }],
  ['a prerelease', { answer: release('v0.7.0', { prerelease: true }) }],
  ['a tag that is more than a version', { answer: release('v0.7.0-rc1') }],
  ['no release', { answer: 'null' }],
] as const)
  test(`an odd answer says nothing: ${name}`, async ($, on) => {
    const { asked } = hosting(on, given)
    const ui = await panel($, on)
    expect(asked).toHaveLength(1)
    expect(await ui.find({ type: 'Button', key: 'dismiss' })).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: /newer|fail|SAYS/ })).toBeUndefined()
  })

test('the request carries nothing about the person or the work', async ($, on) => {
  const { asked } = hosting(on)
  await panel($, on)
  expect(asked[0].url).toBe('https://api.github.com/repos/XrxcGH/LiveCAD/releases/latest')
  expect(asked[0].init).toEqual({ headers: { 'User-Agent': 'live-cad' }, timeoutMs: 5000 })
})

for (const [name, store, times, shown] of [
  ['within a day, a release found before is still said', { release: { asked: -3_600_000, latest: '0.7.0' } }, 0, true],
  ['within a day after a failed try', { release: { asked: -3_600_000 } }, 0, false],
  ['a day later', { release: { asked: -86_400_000 } }, 1, true],
] as const)
  test(`GitHub is asked once a day over all sessions: ${name}`, async ($, on) => {
    const { asked } = hosting(on, { store })
    const ui = await panel($, on)
    expect(asked).toHaveLength(times)
    expect(!!(await out(ui))).toBe(shown)
  })

test('a failed try counts as the try of the day', async ($, on) => {
  const kept: any[] = []
  for (const key of ['release', 'dismissed']) on('store.set', { key }, (_: unknown, e: any, next: any) => (kept.push([e.key, e.value]), next(e)))
  hosting(on, { answer: null })
  await panel($, on)
  expect(kept).toEqual([['release', { asked: expect.any(Number) }]])
})

test('with the option off no request is made and nothing is said', { options: { updateNotice: false } }, async ($, on) => {
  const { asked } = hosting(on, { store: { release: { asked: 0, latest: '0.7.0' } } })
  const ui = await panel($, on)
  expect(asked).toEqual([])
  expect(await out(ui)).toBeUndefined()
})

test('the line is gone once the session goes on with the new version', async ($, on) => {
  const host = hosting(on), clock: any = {}
  const ui = await panel($, on, { clock })
  expect(await out(ui)).toBeDefined()
  host.running = '0.7.0'
  await $.session.start({ cwd: '/work', surface: 'desktop', isInteractive: true })
  await clock.advance(1)
  expect(await out(ui)).toBeUndefined()
})

test('no request when Claude is told to make none that it does not need', async ($, on) => {
  const { asked } = hosting(on)
  await panel($, on, { quiet: '1' })
  expect(asked).toEqual([])
})

test('a dismissed version stays dismissed, and the next one is said', async ($, on) => {
  const kept: any[] = []
  for (const key of ['release', 'dismissed']) on('store.set', { key }, (_: unknown, e: any, next: any) => (kept.push([e.key, e.value]), next(e)))
  hosting(on)
  const ui = await panel($, on)
  await ui.press({ key: 'dismiss' })
  expect(await out(ui)).toBeUndefined()
  expect(kept.at(-1)).toEqual(['dismissed', '0.7.0'])
})

for (const [dismissed, shown] of [['0.7.0', false], ['0.6.5', true]] as const)
  test(`a new session after dismissing ${dismissed}`, async ($, on) => {
    hosting(on, { store: { dismissed } })
    expect(!!(await out(await panel($, on)))).toBe(shown)
  })

// The plugin under test is loaded from a folder: its root is not that of an installed copy.
test('a copy loaded from a folder offers the commands and no button', async ($, on) => {
  const { ran } = hosting(on)
  const copied: string[] = []
  on('ui.copy', (_: unknown, e: any) => (copied.push(e.text), { value: { isCopied: true } }))
  on('ui.toast', () => ({ value: undefined }))
  const ui = await panel($, on)
  expect(await ui.find({ type: 'Button', key: 'update' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'claude plugin update live-cad@livecad' })).toBeDefined()
  await ui.press({ key: 'copy' })
  expect(copied).toEqual(['claude plugin marketplace update livecad\nclaude plugin update live-cad@livecad'])
  expect(ran).toEqual([])
})

const BOTH = ['claude plugin marketplace update livecad', 'claude plugin update live-cad@livecad']
const installed = 'live-cad@livecad'

test('the button runs the two commands and then asks for a restart', async ($, on) => {
  const { ran } = hosting(on, { installed })
  const ui = await panel($, on)
  expect(ran).toEqual([])
  expect(await ui.find({ type: 'Button', key: 'copy' })).toBeUndefined()
  await ui.press({ key: 'update' })
  expect(ran).toEqual(BOTH)
  expect(await ui.find({ type: 'Text', text: 'Restart Claude to use it.' })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'update' })).toBeUndefined()
})

test('a command that fails says why, stops there, and leaves the commands', async ($, on) => {
  const { ran } = hosting(on, { installed, run: () => ({ exitCode: 1, stderr: 'Updating\nno network\n' }) })
  const ui = await panel($, on)
  await ui.press({ key: 'update' })
  expect(ran).toEqual([BOTH[0]])
  expect(await ui.find({ type: 'Text', text: 'The update failed: no network' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: BOTH[1]! })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Restart Claude to use it.' })).toBeUndefined()
})

test('another install source gets no button', async ($, on) => {
  hosting(on, { installed: 'live-cad@elsewhere' })
  const ui = await panel($, on)
  expect(await out(ui)).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'update' })).toBeUndefined()
})

test('release sends the texts and tells what is open and what changed', async ($, on) => {
  const release: Record<string, unknown> = {
    running: false, release: 'B', previous: 'A', path: '/work/releases/bracket-B.zip', done: 20, total: 20, files: 34, parts: 2, unchanged: false,
    open: [{ name: 'overlap: Shaft + Plate', detail: '12.5 mm³' }], not_checked: ['2 screws (slot)'],
    changes: [{ part: 'GBX-101 Plate', from: 'A', to: 'B', text: ['shape: volume 35830 to 35698 mm³'] },
      { part: 'GBX-104 Spacer', from: null, to: 'A', text: ['new'] }, { part: 'GBX-102 Back', from: 'A', to: 'A', text: ['moved'] },
      { part: 'GBX-103 Cover', from: 'A', to: null, text: ['removed'] }],
  }
  const sent = await begin($, on, { state: OK, release })
  const run = async () => String((await $.tool.call({ tool: 'mcp__live-cad__release', purpose: 'p', agentId: 'a1' } as any)).result)
  expect(await run()).toBe(['Released B to /work/releases/bracket-B.zip, 34 files. Not ready to make: 1 open point:', '- overlap: Shaft + Plate: 12.5 mm³',
    'Since A:', '- GBX-101 Plate: A to B, shape: volume 35830 to 35698 mm³', '- GBX-104 Spacer: new, A', '- GBX-102 Back: still A, moved', '- GBX-103 Cover: removed',
    'Not checked: 2 screws (slot)'].join('\n'))
  expect(sent.find(one => one.path === 'release')!.body).toEqual({ purpose: 'p', wait: 240, by: 'claude' })
  Object.assign(release, { previous: null, open: [], changes: [], not_checked: [] })
  expect(await run()).toBe('Released B to /work/releases/bracket-B.zip, 34 files. Ready to make.\n2 parts at revision A.')
  Object.assign(release, { unchanged: true })
  expect(await run()).toBe('Nothing changed since release B (/work/releases/bracket-B.zip). No new package.')
  Object.assign(release, { running: true, done: 3 })
  expect(await run()).toBe('Still writing release B, 3 of 20 files. Call `release` again with the same texts.')
})
