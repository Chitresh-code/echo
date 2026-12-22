import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { UserChat } from '../agent/chats'
import type { OpenFiles } from '../agent/files'
import { routes } from '../routes'
import { click, fakeLayout, messageBox, ok, press, refused, settle, typeMessage } from '../test/dom'

// Loaded before the tests, so the lazy route is ready on first render.
await import('./Workspace')

// Monaco does not run in jsdom; the panel only needs something in the editor's place.
vi.mock('../agent/Editor', () => ({
  Editor: ({ files }: { files: OpenFiles }) => (
    <button onClick={() => files.update('notes.txt', { value: 'edited' })}>editor: {files.files.map((f) => f.value).join()}</button>
  ),
}))
// Nor does xterm: a stand-in that counts how often it was made, since each one is a connection.
let terminals = 0
vi.mock('../agent/Terminal', () => ({ Terminal: () => (useState(() => ++terminals), <p>shell</p>) }))

const KEY = { id: 'k1', label: 'Mine', provider: 'anthropic', created_at: '2026-11-01T00:00:00Z' }
const ws = (name: string, used: string | null = null) => ({ id: 'w9', name, job: '', created_at: '2026-11-27T00:00:00Z', last_used_at: used, approval_mode: 'ask' })
const usage = { inputTokens: 10, outputTokens: 5, cacheReadInputTokens: 0, cacheWriteInputTokens: 0 }

/** A turn's event stream that the test writes to, and that ends when the page aborts the request.
 *  Like the server's, it starts with the turn's id. */
function turnStream(id: string, signal?: AbortSignal | null) {
  let ctl!: ReadableStreamDefaultController<Uint8Array>
  const body = new ReadableStream<Uint8Array>({ start: (c) => void (ctl = c) })
  const turn = {
    url: '',
    aborted: false,
    response: new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }),
    send: (event: string, data: unknown) => ctl.enqueue(new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`)),
    close: () => ctl.close(),
    drop: () => ctl.error(new TypeError('network error')),
  }
  turn.send('turn', { id })
  signal?.addEventListener('abort', () => {
    turn.aborted = true
    ctl.error(new DOMException('The request was stopped.', 'AbortError'))
  })
  return turn
}

let calls: { method: string; url: string; body?: unknown }[]
let workspace: ReturnType<typeof ws>
let turns: ReturnType<typeof turnStream>[]
let refuseTurn: Response | null
let stored: Record<string, unknown> | null
let listed: UserChat[]
let patchFails: boolean
let answerGone: boolean
let ports: number[]
let root: Root
let host: HTMLElement
let router: ReturnType<typeof createMemoryRouter>

beforeEach(() => {
  calls = []
  turns = []
  refuseTurn = null
  stored = null
  listed = []
  patchFails = false
  answerGone = false
  ports = []
  terminals = 0
  workspace = ws('New workspace')
  fakeLayout()
  Element.prototype.scrollIntoView = () => {}
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    calls.push({ method, url, body: init.body ? JSON.parse(init.body as string) : undefined })
    if (url === '/api/auth/me') return ok({ id: 'u', name: 'Ada Lovelace', email: 'ada@example.com' })
    if (url === '/api/agents') return method === 'POST' ? ok(workspace) : ok([workspace])
    if (url === '/api/agents/w9' && method === 'PATCH') {
      if (patchFails) return refused(503, 'unavailable', 'The service is busy. Try again in a moment.')
      workspace = { ...workspace, ...JSON.parse(init.body as string) }
      return ok(workspace)
    }
    if (url.startsWith('/api/agents/w9/approvals/')) {
      return answerGone ? refused(404, 'approval_not_found', 'Nothing is waiting.') : ok(JSON.parse(init.body as string))
    }
    if (url === '/api/agents/w9') return ok(workspace)
    if (url === '/api/agents/gone') return refused(404, 'not_found', 'This workspace does not exist.')
    if (url === '/api/credentials') return ok([KEY])
    if (url.endsWith('/tree')) return ok({ entries: [{ path: 'notes.txt', type: 'file' }], truncated: false })
    if (url.endsWith('/processes')) return ok({ processes: [], ports })
    if (url.endsWith('/terminals')) return ok({ terminals: [{ id: 'a', started_at: 1 }] })
    if (url.includes('/file?')) return ok({ path: 'notes.txt', content: 'as saved', encoding: 'utf-8' })
    if (url.endsWith('/git/status')) return ok([])
    if (url.endsWith('/chats') && method === 'POST') return ok({ id: 'c1' })
    if (/^\/api\/agents\/w9\/chats\/c1[0]*$/.test(url)) return stored ? ok(stored) : refused(404, 'chat_not_found', 'This chat does not exist.')
    if (url.endsWith('/stop')) return ok({ stopping: true })
    if (url === '/api/chats') return ok({ chats: listed, more: false })
    if (method === 'DELETE' && url.startsWith('/api/agents/w9/chats/')) return ok({ deleted: true })
    if (url.endsWith('/turns') || url.endsWith('/events')) {
      if (refuseTurn && method === 'POST') return refuseTurn
      const started = turns.filter((t) => t.url.endsWith('/turns')).length
      const turn = turnStream(method === 'POST' ? `t${started + 1}` : url.split('/').at(-2)!, init.signal)
      turn.url = url
      turns.push(turn)
      return turn.response
    }
    return refused(404, 'not_found', 'Not found.')
  })
  localStorage.clear()
  localStorage.setItem('echo.model', JSON.stringify({ credentialId: 'k1', model: 'claude-haiku-5-5' }))
  sessionStorage.clear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

async function open(path: string, state?: unknown) {
  router = createMemoryRouter(routes, { initialEntries: [{ pathname: path, state }] })
  await act(async () => root.render(<RouterProvider router={router} />))
  await settle()
}

const turnPosts = () => calls.filter((c) => c.url.endsWith('/turns'))
const heading = () => document.querySelector('main h1')?.textContent
const workspaceName = () => document.querySelector('header [aria-label$=", rename"]')?.textContent
const section = (name: string) => document.querySelector(`main section[aria-label="${name}"]`) as HTMLElement | null
const rail = (name: string) => document.querySelector(`[role="toolbar"] [aria-label^="${name}"]`) as HTMLElement
const sidebarRows = () => [...document.querySelectorAll('nav[aria-label="Chats"] li a')].map((a) => a.textContent)
const byText = (selector: string, text: string) => [...document.querySelectorAll(selector)].find((e) => e.textContent?.trim() === text) as HTMLElement
const byLabel = (label: string) => document.querySelector(`[aria-label="${label}"]`) as HTMLElement

test('the message from home is sent once, and not again after a reload', async () => {
  await open('/')
  await typeMessage('fix the *flaky* test')
  await press(messageBox(), 'Enter')
  await settle()
  expect(router.state.location.pathname).toBe('/w/w9/c/c1')
  expect(turnPosts()).toHaveLength(1)
  expect(turnPosts()[0].body).toMatchObject({ prompt: 'fix the *flaky* test', credential_id: 'k1', model: 'claude-haiku-5-5' })
  // The history entry no longer carries it.
  expect(router.state.location.state).toBeNull()
  turns[0].send('done', { stopReason: 'end_turn', usage })
  turns[0].close()
  await settle()

  act(() => root.unmount())
  root = createRoot(host)
  await open('/w/w9', router.state.location.state)
  expect(turnPosts()).toHaveLength(1)
})

test('the title renames the header and the sidebar, even after done', async () => {
  await open('/w/w9')
  expect(workspaceName()).toBe('New workspace')
  expect(heading()).toBe('New chat')
  workspace = ws('fix the flaky test', '2026-11-27T10:00:00Z')
  listed = [summary('c1', 'fix the test', true)]
  await typeMessage('fix the flaky test')
  await press(messageBox(), 'Enter')
  turns[0].send('text', { text: 'On it.' })
  await settle()
  // The api names it from the message as the turn starts.
  expect(workspaceName()).toBe('fix the flaky test')
  expect(heading()).toBe('fix the test')
  // The chat list is asked for again as the turn starts, not at its next interval.
  expect(sidebarRows()).toEqual(['fix the testWorkingfix the flaky test'])
  turns[0].send('done', { stopReason: 'end_turn', usage })
  await settle()
  // The reply is over: the box can send again while the title is still on its way.
  expect(byLabel('Send')).toBeTruthy()
  turns[0].send('title', { name: 'Flaky test fix' })
  turns[0].close()
  await settle()
  expect(workspaceName()).toBe('Flaky test fix')
  expect(sidebarRows()[0]).toContain('Flaky test fix')
  expect(document.title).toBe('fix the test · Flaky test fix · Echo')
})

test('your own message is shown as Markdown', async () => {
  await open('/w/w9')
  await typeMessage('use **bold** here')
  await press(messageBox(), 'Enter')
  await settle()
  expect(document.querySelector('section[aria-label="Chat"] strong')?.textContent).toBe('bold')
})

test('a turn refused before it starts puts the message back and says why', async () => {
  refuseTurn = refused(409, 'agent_busy', 'This workspace has a turn in progress.')
  await open('/w/w9')
  await typeMessage('try again')
  await press(messageBox(), 'Enter')
  await settle()
  expect(document.body.textContent).toContain('This workspace has a turn in progress.')
  expect(messageBox().editor.getMarkdown()).toBe('try again')
  expect(document.querySelector('section[aria-label="Chat"] strong, section[aria-label="Chat"] p')?.textContent).not.toBe('try again')
})

test('a Learned link opens the panel, and the panel state is remembered', async () => {
  await open('/w/w9')
  expect(section('Files')).toBeNull()
  await typeMessage('learn something')
  await press(messageBox(), 'Enter')
  turns[0].send('done', { stopReason: 'end_turn', usage, learned: ['weekly-report'] })
  turns[0].close()
  await settle()
  await click(byText('button', 'weekly-report'))
  await settle()
  expect(section('Files')).toBeTruthy()
  expect(calls.some((c) => c.url.includes('path=.agent%2Fskills%2Fweekly-report%2FSKILL.md'))).toBe(true)
  expect(localStorage.getItem('echo.panel')).toBe('files')
  await click(byLabel('Close Files'))
  expect(localStorage.getItem('echo.panel')).toBe('none')
  expect(rail('Files').getAttribute('aria-pressed')).toBe('false')
  expect(document.activeElement).toBe(rail('Files'))
})

test('a remembered note and an AGENTS.md that was put back show under the reply', async () => {
  await open('/w/w9')
  await typeMessage('remember this')
  await press(messageBox(), 'Enter')
  turns[0].send('done', {
    stopReason: 'end_turn', usage, learned: [],
    remembered: [{ kind: 'note', name: 'Release day' }],
    held_back: [{ path: 'AGENTS.md', restored: false }],
  })
  turns[0].close()
  await settle()
  expect(chatText()).toContain('Learned:note “Release day”')
  expect(chatText()).toContain('The agent changed AGENTS.md without being asked, and Echo could not put it back.')
})

const chatText = () => document.querySelector('section[aria-label="Chat"]')?.textContent ?? ''
const storedChat = (status: string, events: unknown[]) => ({
  id: 'c1', title: 'long job', created_at: '2026-11-27T10:00:00Z', updated_at: '2026-11-27T10:00:00Z', running: status === 'running', more: false,
  turns: [{ id: 't1', prompt: 'long job', model: null, effort: null, status, usage: null, truncated: false, started_at: '2026-11-27T10:00:00Z', ended_at: status === 'running' ? null : '2026-11-27T10:00:09Z', events }],
})

test('a new chat gets its own address without losing the turn on screen', async () => {
  await open('/w/w9')
  await typeMessage('long job')
  await press(messageBox(), 'Enter')
  turns[0].send('text', { text: 'Working on it' })
  await settle()
  expect(router.state.location.pathname).toBe('/w/w9/c/c1')
  expect(chatText()).toContain('Working on it')
  expect(turns[0].aborted).toBe(false)
})

test('leaving does not stop the turn, and coming back follows it', async () => {
  await open('/w/w9')
  await typeMessage('long job')
  await press(messageBox(), 'Enter')
  turns[0].send('text', { text: 'Working on it' })
  await settle()
  await act(async () => router.navigate('/credentials'))
  await settle()
  // Only this page stopped reading; nothing asked, and nothing was sent to stop it.
  expect(document.querySelector('[role="dialog"]')).toBeNull()
  expect(calls.some((c) => c.url.endsWith('/stop'))).toBe(false)

  stored = storedChat('running', [{ event: 'text', data: { text: 'Working on it' } }])
  await act(async () => router.navigate('/w/w9/c/c1'))
  await settle()
  expect(turns[1].url).toBe('/api/agents/w9/chats/c1/turns/t1/events')
  // The replay rebuilds the message, so what was stored is not shown twice.
  turns[1].send('text', { text: 'Working on it, nearly done' })
  await settle()
  expect(chatText()).toContain('Working on it, nearly done')
  expect(chatText()).not.toContain('Working on itWorking on it')
  turns[1].send('done', { stopReason: 'end_turn', usage })
  await settle()
  expect(byLabel('Send')).toBeTruthy()
})

test('a message sent from another tab shows here, and its turn is followed', async () => {
  const row = { agent_id: 'w9', id: 'c1', title: 'Report', created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z', running: false, waiting: false }
  listed = [row]
  const first = storedChat('done', [{ event: 'text', data: { text: 'First answer' } }])
  stored = first
  await open('/w/w9/c/c1')
  const [turn] = first.turns
  stored = { ...first, turns: [turn, { ...turn, id: 't2', prompt: 'sent elsewhere', status: 'running', events: [] }] }
  listed = [{ ...row, updated_at: '2026-11-27T01:00:00Z', running: true }]
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  await settle()
  expect(chatText()).toContain('sent elsewhere')
  expect(chatText()?.split('First answer')).toHaveLength(2)
  expect(turns.at(-1)!.url).toBe('/api/agents/w9/chats/c1/turns/t2/events')
  turns.at(-1)!.send('text', { text: 'Second answer' })
  turns.at(-1)!.send('done', { stopReason: 'end_turn', usage })
  await settle()
  expect(chatText()).toContain('Second answer')
  expect(byLabel('Send')).toBeTruthy()
})

test('a dropped stream reconnects and picks the turn up again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  try {
    await open('/w/w9')
    await typeMessage('long job')
    await press(messageBox(), 'Enter')
    turns[0].send('text', { text: 'Step one' })
    await settle()
    turns[0].drop()
    await settle()
    expect(chatText()).toContain('Reconnecting')
    await act(async () => vi.advanceTimersByTime(1000))
    await settle()
    expect(turns[1].url).toBe('/api/agents/w9/chats/c1/turns/t1/events')
    turns[1].send('text', { text: 'Step one, step two' })
    await settle()
    expect(chatText()).toContain('Step one, step two')
    expect(chatText()).not.toContain('Reconnecting')
  } finally {
    vi.useRealTimers()
  }
})

test('Stop asks the server, and the turn ends when it says stopped', async () => {
  await open('/w/w9')
  await typeMessage('long job')
  await press(messageBox(), 'Enter')
  await settle()
  await click(byLabel('Stop'))
  await settle()
  expect(calls.some((c) => c.method === 'POST' && c.url === '/api/agents/w9/chats/c1/turns/t1/stop')).toBe(true)
  turns[0].send('stopped', {})
  await settle()
  expect(byLabel('Send')).toBeTruthy()
})

test('a stored chat shows its turns, and one cut off by a restart says so', async () => {
  stored = storedChat('interrupted', [{ event: 'text', data: { text: 'Halfway' } }])
  await open('/w/w9/c/c1')
  expect(chatText()).toContain('long job')
  expect(chatText()).toContain('Halfway')
  expect(chatText()).toContain('The server restarted during this turn')
  expect(turns).toHaveLength(0)
})

test('a deleted chat says so and opens a new one', async () => {
  await open('/w/w9/c/c1')
  expect(router.state.location.pathname).toBe('/w/w9')
  expect(document.body.textContent).toContain('This chat does not exist')
})

test('a tab from before chats had addresses goes back to its chat', async () => {
  const old = 'c1'.padEnd(32, '0')
  stored = { ...storedChat('done', []), id: old }
  sessionStorage.setItem('echo.chat.w9', old)
  await open('/w/w9')
  expect(router.state.location.pathname).toBe(`/w/w9/c/${old}`)
  expect(sessionStorage.getItem('echo.chat.w9')).toBeNull()
})

const summary = (id: string, title: string, running = false): UserChat => ({ agent_id: 'w9', waiting: false, id, title, created_at: '2026-11-27T10:00:00Z', updated_at: '2026-11-27T10:00:00Z', running })

test('deleting the open chat asks first, then starts a new one', async () => {
  listed = [summary('c1', 'long job')]
  stored = storedChat('done', [])
  await open('/w/w9/c/c1')
  await click(byLabel('Delete chat long job'))
  await settle()
  expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  await click(byText('[role="dialog"] button', 'Delete'))
  await settle()
  expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/agents/w9/chats/c1')).toBe(true)
  expect(router.state.location.pathname).toBe('/w/w9')
})

test('Rename from the header menu keeps the field open and saves', async () => {
  await open('/w/w9')
  await click(byLabel('Chat and workspace options'))
  await click(byText('[role="menuitem"]', 'Rename workspace'))
  await settle()
  const input = byLabel('Workspace name') as HTMLInputElement
  expect(document.activeElement).toBe(input)
  workspace = ws('Renamed')
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, 'Renamed')
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await press(input, 'Enter')
  await settle()
  expect(calls.find((c) => c.method === 'PATCH')).toMatchObject({ url: '/api/agents/w9', body: { name: 'Renamed' } })
  expect(workspaceName()).toBe('Renamed')
})

test('a missing workspace says so and links home', async () => {
  await open('/w/gone')
  expect(heading()).toBe('This workspace does not exist or was deleted')
  expect(byText('main a', 'Start a new workspace').getAttribute('href')).toBe('/')
})

const CARD = { id: 'a1', tool: 'shell', server: null, hints: null, subagent: 'Survey the tests', input: { command: 'rm -rf build' } }
const card = () => document.querySelector('[role="group"][aria-label="Approval for shell"]') as HTMLElement
const button = (text: string) => byText('button', text) as HTMLButtonElement
const settingsLabel = () => document.querySelector('[aria-label^="Model "]') as HTMLElement

async function startTurn() {
  await open('/w/w9')
  await typeMessage('clean up')
  await press(messageBox(), 'Enter')
  await settle()
}

test('an approval card shows the call, posts the answer once, and shows how it was answered', async () => {
  await startTurn()
  turns[0].send('approval_needed', CARD)
  await settle()
  expect(card().textContent).toContain('shell')
  expect(card().textContent).toContain('Survey the tests')
  expect(card().textContent).toContain('"command": "rm -rf build"')
  expect(document.body.textContent).toContain('Waiting for your approval…')
  await click(button('Allow for this chat'))
  await settle()
  expect(calls.filter((c) => c.url.includes('/approvals/'))).toEqual([{ method: 'POST', url: '/api/agents/w9/approvals/a1', body: { decision: 'always' } }])
  expect(button('Allow').disabled).toBe(true)
  turns[0].send('approval_done', { id: 'a1', decision: 'always' })
  await settle()
  expect(card().textContent).toContain('Allowed for the rest of this chat')
  expect(button('Allow')).toBeUndefined()
  expect(document.body.textContent).toContain('Working…')
})

test('an answer that comes too late says so and the card stays answerable from the stream', async () => {
  answerGone = true
  await startTurn()
  turns[0].send('approval_needed', { ...CARD, subagent: null })
  await settle()
  await click(button('Deny'))
  await settle()
  expect(card().textContent).toContain('already answered or has timed out')
  expect(button('Deny').disabled).toBe(false)
  turns[0].send('approval_done', { id: 'a1', decision: 'timeout' })
  turns[0].send('done', { stopReason: 'end_turn', usage })
  await settle()
  expect(card().textContent).toContain('No one answered in 10 minutes')
})

test('a stored turn that ended with a card unanswered says the call did not run', async () => {
  stored = {
    id: 'c1', title: 'x', created_at: '2026-11-27T00:00:00Z', updated_at: '2026-11-27T00:00:00Z', more: false,
    turns: [{ id: 't1', prompt: 'go', status: 'stopped', started_at: '2026-11-27T00:00:00Z', ended_at: '2026-11-27T00:00:05Z', truncated: false,
      events: [['approval_needed', CARD], ['stopped', {}]].map(([event, data]) => ({ event, data })) }],
  }
  await open('/w/w9/c/c1')
  expect(card().textContent).toContain('The turn ended before this was answered')
  expect(button('Allow')).toBeUndefined()
})

test('/approvals switches to yolo, the label says so, and a refused save keeps ask', async () => {
  await open('/w/w9')
  await typeMessage('/approvals ')
  await settle()
  const rows = () => [...document.querySelectorAll('[role="option"]')].map((r) => r.textContent)
  expect(rows()).toEqual(['Ask before toolsYou approve commands, file changes and web requests firstIn use', 'YoloEvery call runs without asking'])
  await press(messageBox(), 'ArrowDown')
  await press(messageBox(), 'Enter')
  await settle()
  expect(calls.find((c) => c.method === 'PATCH')).toMatchObject({ url: '/api/agents/w9', body: { approval_mode: 'yolo' } })
  expect(settingsLabel().textContent).toBe('claude-haiku-5-5 · yolo')

  patchFails = true
  await typeMessage('/approvals ask')
  await settle()
  await press(messageBox(), 'Enter')
  await settle()
  expect(document.body.textContent).toContain('Approvals were not changed. The service is busy.')
  expect(settingsLabel().textContent).toBe('claude-haiku-5-5 · yolo')
})

test('Name and purpose saves the approval mode', async () => {
  await open('/w/w9')
  await click(byLabel('Chat and workspace options'))
  await click(byText('[role="menuitem"]', 'Name and purpose…'))
  await settle()
  const ask = document.querySelector('input[type="checkbox"]') as HTMLInputElement
  expect(ask.checked).toBe(true)
  await click(ask)
  await click(button('Save'))
  await settle()
  expect(calls.find((c) => c.method === 'PATCH')).toMatchObject({ body: { name: 'New workspace', job: '', approval_mode: 'yolo' } })
  expect(settingsLabel().textContent).toBe('claude-haiku-5-5 · yolo')
})

const shown = (name: string) => !!section(name) && getComputedStyle(section(name)!).display !== 'none'

test('one panel at a time, remembered after a reload', async () => {
  await open('/w/w9')
  // Overview opens by itself where there is room.
  expect(shown('Overview')).toBe(true)
  await click(rail('Learned'))
  expect([shown('Overview'), shown('Learned')]).toEqual([false, true])
  act(() => root.unmount())
  root = createRoot(host)
  await open('/w/w9')
  expect(shown('Learned')).toBe(true)
  await click(rail('Learned'))
  expect(shown('Learned')).toBe(false)
})

test('the terminal opens with no panel, and keeps its connection as panels open around it', async () => {
  await open('/w/w9')
  await click(rail('Overview'))
  await press(document.body, '`', { code: 'Backquote', ctrlKey: true })
  await settle()
  const terminal = section('Terminal panel')
  expect(terminal?.textContent).toContain('shell')
  for (const name of ['Files', 'Preview', 'Overview']) await click(rail(name))
  await settle()
  expect(section('Terminal panel')).toBe(terminal)
  expect(terminals).toBe(1)
  await press(document.body, '`', { code: 'Backquote', ctrlKey: true })
  expect(rail('Terminal').getAttribute('aria-pressed')).toBe('false')
})

test('unsaved edits survive closing Files', async () => {
  await open('/w/w9')
  await click(rail('Files'))
  await settle()
  await click(byText('main button', 'notes.txt'))
  await settle()
  await click(byText('main button', 'editor: as saved'))
  await click(byLabel('Close Files'))
  await click(rail('Learned'))
  await click(rail('Files'))
  expect(byText('main button', 'editor: edited')).toBeTruthy()
})

test('the arrow keys move along the rail, which is one tab stop', async () => {
  await open('/w/w9')
  rail('Overview').focus()
  await press(rail('Overview'), 'ArrowUp')
  expect(document.activeElement).toBe(rail('Learned'))
  expect([...document.querySelectorAll('[role="toolbar"] [tabindex="0"]')]).toEqual([rail('Learned')])
})

test('the header menu starts a new chat here, and deletes the open one', async () => {
  listed = [summary('c1', 'long job')]
  stored = storedChat('done', [])
  await open('/w/w9/c/c1')
  expect(heading()).toBe('long job')
  await click(byLabel('Chat and workspace options'))
  await click(byText('[role="menuitem"]', 'Delete chat…'))
  expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  listed = []
  await click(byText('[role="dialog"] button', 'Delete'))
  await settle()
  expect(calls.some((c) => c.method === 'DELETE' && c.url === '/api/agents/w9/chats/c1')).toBe(true)
  expect(router.state.location.pathname).toBe('/w/w9')
  expect(sidebarRows()).toEqual([])
  await click(byLabel('Chat and workspace options'))
  expect(byText('[role="menuitem"]', 'Delete chat…').getAttribute('aria-disabled')).toBe('true')
})

test('on a phone a panel covers the chat, and Back returns to it', async () => {
  fakeLayout(390)
  stored = storedChat('done', [{ event: 'text', data: { text: 'All done' } }])
  await open('/w/w9/c/c1')
  expect(document.querySelector('[role="toolbar"]')).toBeNull()
  await click(byLabel('Workspace'))
  expect(shown('Overview')).toBe(true)
  expect(document.activeElement).toBe(byLabel('Back to the chat'))
  await click(byText('main button', 'Files'))
  expect(router.state.location.search).toBe('?panel=files')
  await settle()
  await click(byText('main button', 'notes.txt'))
  await settle()
  await click(byText('main button', 'All files'))
  expect(byText('main button', 'notes.txt')).toBeTruthy()
  // The phone's own Back button.
  await act(async () => router.navigate(-1))
  await settle()
  expect(router.state.location).toMatchObject({ pathname: '/w/w9/c/c1', search: '' })
  expect(chatText()).toContain('All done')
  expect(document.activeElement).toBe(byLabel('Workspace'))
  // What a phone shows says nothing about a wide screen.
  expect(localStorage.getItem('echo.panel')).toBeNull()
})

test('on a phone opening another chat closes the panel', async () => {
  fakeLayout(390)
  stored = storedChat('done', [])
  await open('/w/w9')
  await click(byLabel('Workspace'))
  await act(async () => router.navigate('/w/w9/c/c1'))
  await settle()
  expect(section('Overview')).toBeNull()
})

test('steps show while the turn runs and fold after it, and late changes land on their own reply', async () => {
  await open('/w/w9')
  await typeMessage('long job')
  await press(messageBox(), 'Enter')
  turns[0].send('text', { text: 'Looking first.' })
  turns[0].send('tool', { id: 's1', name: 'shell' })
  turns[0].send('tool_detail', { id: 's1', detail: 'npm test' })
  turns[0].send('tool_result', { id: 's1', ok: false })
  turns[0].send('text', { text: 'All done.' })
  await settle()
  expect(chatText()).toContain('npm test')
  turns[0].send('done', { stopReason: 'end_turn', usage })
  await settle()
  expect(chatText()).not.toContain('npm test')
  expect(chatText()).toContain('Looking first.')
  const fold = [...document.querySelectorAll('section[aria-label="Chat"] button[aria-expanded]')].find((b) => b.textContent?.startsWith('Worked')) as HTMLElement
  expect(fold.textContent).toMatch(/^Worked for \d+ s, 1 step, 1 failed$/)
  await click(fold)
  expect(chatText()).toContain('npm test')

  // The next message is sent before the first turn's files have been compared.
  await typeMessage('and another')
  await press(messageBox(), 'Enter')
  await settle()
  turns[1].send('text', { text: 'Second reply' })
  turns[0].send('changed', { files: [{ path: 'notes.txt', status: 'M', added: 2, removed: 0 }], total: 1, overlapped: false })
  turns[0].close()
  await settle()
  const card = section('Changed files')!
  expect(card.compareDocumentPosition(byText('section[aria-label="Chat"] p', 'and another')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(chatText()).toContain('Second reply')
  // The second turn still runs: the first one's stream closing did not end it.
  expect(byLabel('Stop')).toBeTruthy()
  await click(card.querySelector('li button') as HTMLElement)
  expect(shown('Files')).toBe(true)
})
