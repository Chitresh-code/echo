import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { routes } from '../routes'
import { click, fakeLayout, ok, refused, settle } from '../test/dom'

// The workspace page carries Monaco; the sidebar only needs to know which one is open.
vi.mock('../pages/Workspace', () => ({ default: () => <p>workspace page</p> }))


const agent = (id: string, name: string, used: string | null) => ({ id, name, job: '', created_at: '2026-11-01T00:00:00Z', last_used_at: used })
const OLD = agent('old', 'Old one', null)
const NEW = agent('new', 'Fresh one', '2026-11-26T00:00:00Z')

const chat = (id: string, title: string, more: object = {}) => ({ id, title, agent_id: 'new', created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-26T00:00:00Z', running: false, waiting: false, ...more })

let chats: ReturnType<typeof chat>[]
let more: boolean
let calls: { method: string; url: string; body?: unknown }[]
let answer: (method: string, url: string) => Response | undefined
let root: Root
let host: HTMLElement
let router: ReturnType<typeof createMemoryRouter>

beforeEach(() => {
  calls = []
  chats = []
  more = false
  answer = () => undefined
  fakeLayout()
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    calls.push({ method, url, body: init.body ? JSON.parse(init.body as string) : undefined })
    const own = answer(method, url)
    if (own) return own
    if (url === '/api/auth/me') return ok({ id: 'u', name: 'Ada Lovelace', email: 'ada@example.com' })
    if (url === '/api/agents') return ok([NEW, OLD])
    if (url === '/api/chats') return ok({ chats, more })
    if (method === 'POST' && url === '/api/auth/logout') return ok({})
    return refused(404, 'not_found', 'Not found.')
  })
  localStorage.clear()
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

async function open(path: string) {
  router = createMemoryRouter(routes, { initialEntries: [path] })
  await act(async () => root.render(<RouterProvider router={router} />))
  await settle()
}

const rows = (group: string) => [...document.querySelectorAll(`section[aria-label="${group} chats"] li a`)] as HTMLAnchorElement[]
const titles = (group: string) => rows(group).map((a) => a.title)
const byText = (selector: string, text: string) => [...document.querySelectorAll(selector)].find((e) => e.textContent?.trim() === text) as HTMLElement
const byLabel = (label: string) => document.querySelector(`[aria-label="${label}"]`) as HTMLElement

test('every workspace\'s chats are listed, active ones first, each with its state and workspace', async () => {
  chats = [chat('c1', 'Working one', { running: true }), chat('c2', 'Asking one', { running: true, waiting: true, agent_id: 'old' }), chat('c3', 'Done one')]
  await open('/w/new/c/c3')
  expect(titles('Active')).toEqual(['Working one', 'Asking one'])
  expect(rows('Active')[0].textContent).toContain('Working')
  expect(rows('Active')[1].textContent).toMatch(/Approve.*Old one/)
  expect(titles('Recent')).toEqual(['Done one'])
  expect(rows('Recent')[0].getAttribute('aria-current')).toBe('page')
  expect(rows('Active')[0].getAttribute('aria-current')).toBeNull()
  // A running chat cannot be deleted.
  expect(byLabel('Delete chat Working one')).toBeNull()
})

test('a failed load says so and Retry loads again; with no chats it says what goes there', async () => {
  let fail = true
  answer = (_, url) => (url === '/api/chats' && fail ? refused(500, 'internal', 'The server had a problem.') : undefined)
  await open('/')
  expect(document.body.textContent).toContain('Your chats did not load. The server had a problem.')
  fail = false
  await click(byText('button', 'Retry'))
  await settle()
  expect(document.body.textContent).toContain('Your chats show up here.')
})

test('older chats load below without repeats, and a failure keeps the list', async () => {
  chats = [chat('c1', 'One'), chat('c2', 'Two')]
  more = true
  let next: Response | undefined
  answer = (_, url) => (url === '/api/chats?before=new.c2' ? next : undefined)
  next = refused(503, 'unavailable', 'The service is busy.')
  await open('/')
  await click(byText('button', 'Show more'))
  await settle()
  expect(document.body.textContent).toContain('Older chats did not load. The service is busy.')
  expect(titles('Recent')).toEqual(['One', 'Two'])
  next = ok({ chats: [chat('c2', 'Two'), chat('c3', 'Three')], more: false })
  await click(byText('button', 'Show more'))
  await settle()
  expect(titles('Recent')).toEqual(['One', 'Two', 'Three'])
  expect(byText('button', 'Show more')).toBeUndefined()
})

test('delete asks first and keeps a refused chat with the reason; deleting the open one starts a new chat', async () => {
  chats = [chat('c1', 'One'), chat('c2', 'Two')]
  let refuse = true
  answer = (method) => (method === 'DELETE' ? (refuse ? refused(409, 'chat_busy', 'This chat has a turn in progress.') : ok({ deleted: true })) : undefined)
  await open('/w/new/c/c1')
  await click(byLabel('Delete chat One'))
  expect(calls.some((c) => c.method === 'DELETE')).toBe(false)
  await click(byText('[role="dialog"] button', 'Delete'))
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('This chat has a turn in progress.')
  refuse = false
  chats = [chats[1]]
  await click(byText('[role="dialog"] button', 'Delete'))
  await settle()
  expect(calls.filter((c) => c.method === 'DELETE').at(-1)?.url).toBe('/api/agents/new/chats/c1')
  expect(titles('Recent')).toEqual(['Two'])
  expect(router.state.location.pathname).toBe('/w/new')
})

test('the account menu leads to Credentials, Connectors and Usage', async () => {
  await open('/')
  await click(byText('button', 'Ada Lovelace'))
  expect([...document.querySelectorAll('[role="menuitem"][href]')].map((a) => a.getAttribute('href'))).toEqual(['/credentials', '/mcp', '/usage'])
})

test('an old agent link opens the workspace', async () => {
  await open('/agents/old')
  expect(router.state.location.pathname).toBe('/w/old')
})

test('signing out clears unsent drafts', async () => {
  sessionStorage.setItem('echo.draft.home', 'half a thought')
  sessionStorage.setItem('echo.other', 'kept')
  await open('/')
  await click(byText('button', 'Ada Lovelace'))
  await click(byText('[role="menuitem"]', 'Sign out'))
  expect(calls.some((c) => c.url === '/api/auth/logout')).toBe(true)
  expect(sessionStorage.getItem('echo.draft.home')).toBeNull()
  expect(sessionStorage.getItem('echo.other')).toBe('kept')
  expect(router.state.location.pathname).toBe('/signin')
})

test('the collapsed sidebar is remembered', async () => {
  chats = [chat('c1', 'One')]
  await open('/')
  await click(byLabel('Collapse sidebar'))
  expect(localStorage.getItem('echo.sidebar')).toBe('collapsed')
  expect(rows('Recent')).toHaveLength(0)
  act(() => root.unmount())
  root = createRoot(host)
  await open('/')
  expect(byLabel('Expand sidebar')).toBeTruthy()
})

test('on a phone the list opens over the page, and closes with its button or on a chat', async () => {
  fakeLayout(390)
  chats = [chat('c1', 'Done one')]
  const closed = () => act(async () => new Promise((r) => setTimeout(r, 400)))
  await open('/')
  expect(document.querySelector('nav[aria-label="Chats"]')).toBeNull()
  await click(byLabel('Open sidebar'))
  await click(byLabel('Close the chat list'))
  await closed()
  expect(document.querySelector('nav[aria-label="Chats"]')).toBeNull()
  await click(byLabel('Open sidebar'))
  expect(byText('nav a', 'New chat')).toBeTruthy()
  await click(rows('Recent')[0])
  await closed()
  expect(router.state.location.pathname).toBe('/w/new/c/c1')
  expect(document.querySelector('nav[aria-label="Chats"]')).toBeNull()
})
