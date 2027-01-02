// The parts of the server's state that the plugin reads. docs/protocol.md has all of it.
export type Point = [number, number, number]

export type Server = { url: string; port: number; token: string }

export type Note = { id: number; ref: string | null; text: string; by: string; done: boolean }

export type Activity = { id: number; kind: string; by: string; text: string; refs: string[]; ok: boolean | null }

// `ok` is null when it is not known whether it is kept. `ref` is empty when no part that is shown has it.
export type Requirement = { name: string; ref: string; ok: boolean | null; text: string; refs: string[]; pose: Record<string, number> }

export type CadState = {
  rev: number
  pages: number
  model: { path: string; name: string; files: string[] } | null
  build: {
    status: 'idle' | 'setup' | 'building' | 'ok' | 'error' | 'new'
    id: number // of the newest build, whether it worked or not
    seconds: number | null
    progress: { done: number; total: number; label: string } | null
    log: string
    error: { message: string; file: string | null; line: number | null; traceback: string | null } | null
    shown: number | null
    summary: { parts: number; volume: number; area: number; bbox: [Point, Point]; warnings: string[]
      requirements?: Requirement[] // what the script requires, measured in this build; the mass limits with a name are in `mass`
      dropped?: string[] // names that the build before had, or had on more parts
    } | null
    change: { volume: number; added: string[]; removed: string[]; changed: string[] } | null
    at_once: number
  }
  view: {
    hidden: string[]
    ghost: string[]
    selection: string[]
    moves: Record<string, { position: Point; rotation: Point }>
    pose: Record<string, number>
  }
  // In grams; `missing` of a limit is how many of its parts have no mass: those in `missing` and in `surfaces`.
  mass: { total: number; center: Point; missing: string[]; surfaces?: string[]; limits?: { ref: string; mass: number; max: number; missing: number; name?: string }[] } | null
  checks: Checks | null
  simulation: Simulation | null
  look: Record<string, { material?: string | null; density?: number | null; color?: string | null }>
  notes: Note[]
  activity: Activity[]
  film: { path: string; done: number; error: string | null } | null
  release?: { running: boolean; release: string | null; done: number; total: number; error: string | null; path: string | null } | null
}

// The last run by real physics. Degrees or mm, N or N·m, and seconds from its start.
export type Simulation = {
  build: number
  seconds: number
  running: boolean
  done: number
  error: string | null
  output: string
  name?: string | null  // under which its loads were kept
  summary: {
    joints: Record<string, {
      end: number; speed: number; force: [number[], number]; moment: [number[], number]
      torque?: [number, number]; power?: number; stall?: number; drive?: [number, number]
      goals?: { target: number; settled: number | 'never'; overshoot: number }[]
    }>
    energy_J: number
    contacts?: { a: string; b: string; force: number; t: number }[]
    loose?: Record<string, { at: Point; moving: boolean }>
    notes?: string[]
  } | null
}

export type Checks = {
  build: number
  running: boolean
  seconds: number
  error: string | null
  overlaps: { a: string; b: string; pairs?: [string, string][]; count: number; volume: number; depth: number; center: Point; kind: 'overlap' | 'fit'; hint?: string }[]
  loose: string[][]
  unclosed?: string[] // no closed solids, so overlaps with them can be missed
  motion: { joint: string; kind: 'hinge' | 'slide'; a: string; b: string; from: number; to: number; worst: number; volume: number }[]
  making: { refs: string[]; process: string; name: string; findings: { rule: string; text: string; faces: number[] }[] }[]
  screws?: {
    findings: { rule: 'pass' | 'off' | 'held' | 'short'; text: string; count: number; screws: string[]; parts: string[] }[]
    checked: number
    skipped: { why: string; count: number; screws: string[] }[]
    whole?: number // screws in tapped holes that say no depth
  }
  strength: {
    refs: string[]
    ok: boolean
    safety: number | null
    needs: number
    stress: number | null
    deflection: number | null
    limit: number | null
    buckling: number | null
    frequency: number | null
    above: number | null
    where: Point | null
    notes: string[]
  }[]
}

// One model file is one project, with its own server, history, and window.
export type Model = { path: string; server: Server | null; state: CadState | null }

export type Material = { name: string; title: string; group: string; density: number }

export type Shape = { type: string; center: Point; area?: number; length?: number; normal?: Point | null; radius?: number | null }

export type Placed = { ref: string; mesh: string; unit?: string }

export type Part = {
  ref: string
  volume: number
  area: number
  center: Point
  bbox: [Point, Point]
  valid: boolean
  material: string | null
  density: number | null
  faces: Shape[]
  edges: Shape[]
}

export type Measured = {
  a: string
  b: string | null
  distance?: number
  points?: [Point, Point]
  angle?: number
  axis_distance?: number
  properties: { a: Part | Shape; b?: Part | Shape }
}

// One line of a project's record.
export type Entry =
  | { kind: 'request'; t: number; text: string }
  | { kind: 'question'; t: number; question: string; answer: string | null }
  | { kind: 'opened'; t: number; how: 'page' | 'search' | 'file'; what: string; by: string }
  | { kind: 'time'; category: string; seconds: number }
  | { kind: 'tokens'; model: string; category: string; input: number; output: number; cache_read: number; cache_write: number; carried: number } // carried: read again from before the project
  | { kind: 'mixed'; why: 'start' | 'compaction' } // the project's share of the tokens cannot be told
  | { kind: 'plan'; window: string; used: number } // percent of the plan's limit

// A newer release than the one running, and how far the update to it is.
export type Notice = { version: string; canRun: boolean; phase: 'offered' | 'running' | 'done' | 'failed'; why?: string }

export type Limits = Record<string, { percentUsed: number; resetsAt: string }>

declare module 'claude-code' {
  interface PluginState {
    'live-cad': {
      models: Shaped<Record<string, Model>>
      current: Shaped<string>
      last: Shaped<string>
      entries: Shaped<Entry[]>
      limits: Shaped<Limits>
      notice: Shaped<Notice | null>
    }
  }
}
