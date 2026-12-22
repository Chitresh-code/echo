import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { createMemoryRouter, RouterProvider } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { routes } from '../routes'
import { fakeLayout, ok, press, refused, settle } from '../test/dom'

vi.mock('../pages/Workspace', () => ({ default: () => <p>workspace page</p> }))

const chat = (id: string, title: string) => ({ id, title, agent_id: 'w1', created_at: '', updated_at: '2026-01-01T00:00:00Z', running: false, waiting: false })
const wait = (ms: number) => act(async () => void (await new Promise((r) => setTimeout(r, ms))))

let answers: Record<string, Promise<Response>>
let root: Root
let host: HTMLElement
let router: ReturnType<typeof createMemoryRouter>

beforeEach(async () => {
  answers = {}
  fakeLayout()
  Element.prototype.scrollIntoView = () => {}
  vi.stubGlobal('fetch', async (url: string) => {
    if (url === '/api/auth/me') return ok({ id: 'u', name: 'Ada', email: null })
    if (url === '/api/agents') return ok([{ id: 'w1', name: 'Reports', created_at: '' }, { id: 'w2', name: 'Empty one', created_at: '' }])
    if (url === '/api/chats') return ok({ chats: [chat('c1', 'Recent chat')], more: false })
    // The abort is ignored on purpose: a late answer must lose anyway.
    return answers[url.split('q=')[1]] ?? refused(404, 'not_found', 'Not found.')
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  router = createMemoryRouter(routes, { initialEntries: ['/credentials'] })
  await act(async () => root.render(<RouterProvider router={router} />))
  await settle()
  await press(document.body, 'k', { ctrlKey: true })
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

const box = () => document.querySelector('[role="combobox"]') as HTMLInputElement
const options = () => [...document.querySelectorAll('[role="option"]')].map((o) => o.querySelector('span')?.textContent)
const type = (value: string) => act(async () => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(box(), value)
  box().dispatchEvent(new Event('input', { bubbles: true }))
})

test('with no text it lists recent chats and every workspace, and the keys pick one without chats', async () => {
  expect(options()).toEqual(['Recent chat', 'Reports', 'Empty one'])
  await press(box(), 'ArrowUp')
  expect(document.getElementById(box().getAttribute('aria-activedescendant')!)?.textContent).toContain('Empty one')
  await press(box(), 'Enter')
  expect(router.state.location.pathname).toBe('/w/w2')
})

test('an older answer never replaces a newer one, and Enter waits for the answer', async () => {
  let late!: (r: Response) => void
  answers.old = new Promise((r) => (late = r))
  answers.new = Promise.resolve(ok({ chats: [chat('c9', 'The new one')], more: false }))
  await type('old')
  await wait(230)
  await press(box(), 'Enter')
  expect(router.state.location.pathname).toBe('/credentials')
  await type('new')
  await wait(230)
  await act(async () => late(ok({ chats: [chat('c8', 'The old one')], more: false })))
  expect(options()).toEqual(['The new one'])
})

test('nothing found and a failed search each say so', async () => {
  answers.zzz = Promise.resolve(ok({ chats: [], more: false }))
  await type('zzz')
  await wait(230)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Nothing matches “zzz”.')
  answers.bad = Promise.resolve(refused(503, 'unavailable', 'The service is busy.'))
  await type('bad')
  await wait(230)
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('The search did not work. The service is busy.')
})
