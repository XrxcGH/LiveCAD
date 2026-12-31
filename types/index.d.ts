// The parts of the server's state that the plugin reads. docs/protocol.md has all of it.
export type Point = [number, number, number]

export type Server = { url: string; port: number; token: string }

export type Note = { id: number; ref: string | null; text: string; by: string; done: boolean }

export type Activity = { id: number; kind: string; by: string; text: string; refs: string[]; ok: boolean | null }

export type CadState = {
  rev: number
  pages: number
  model: { path: string; name: string; files: string[] } | null
  build: {
    status: 'idle' | 'setup' | 'building' | 'ok' | 'error' | 'new'
    seconds: number | null
    progress: { done: number; total: number; label: string } | null
    log: string
    error: { message: string; file: string | null; line: number | null; traceback: string | null } | null
    shown: number | null
    summary: { parts: number; volume: number; area: number; bbox: [Point, Point]; warnings: string[] } | null
    change: { volume: number; added: string[]; removed: string[]; changed: string[] } | null
  }
  view: {
    hidden: string[]
    ghost: string[]
    selection: string[]
    moves: Record<string, { position: Point; rotation: Point }>
  }
  mass: { total: number; center: Point; missing: string[] } | null
  look: Record<string, { material?: string | null; density?: number | null; color?: string | null }>
  notes: Note[]
  activity: Activity[]
  film: { path: string; done: number; error: string | null } | null
}

// One model file is one project, with its own server, history, and window.
export type Model = { path: string; server: Server | null; state: CadState | null }

export type Material = { name: string; title: string; group: string; density: number }

export type Shape = { type: string; center: Point; area?: number; length?: number; normal?: Point | null; radius?: number | null }

export type Placed = { ref: string; mesh: string }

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

declare module 'claude-code' {
  interface PluginState {
    'live-cad': {
      models: Shaped<Record<string, Model>>
      current: Shaped<string>
    }
  }
}
