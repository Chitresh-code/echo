import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { UserChat } from '../agent/chats'
import { ok, settle } from '../test/dom'
import { ChatsProvider, merge, useChats } from './chats'
import { WorkspacesProvider } from './workspaces'

const chat = (id: string, minute: number, more: Partial<UserChat> = {}): UserChat => ({
  id, title: id, agent_id: 'w1', created_at: '', updated_at: `2026-01-01T00:${String(minute).padStart(2, '0')}:00Z`, running: false, waiting: false, ...more,
})
const ids = (page: { chats: UserChat[] }) => page.chats.map((c) => c.id)

let root: Root
let chats: UserChat[]
let urls: string[]
let hold: Promise<void> | null
let visible: DocumentVisibilityState
let seen: ReturnType<typeof useChats>

function Probe() {
  seen = useChats()
  return null
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
  chats = [chat('a', 1)]
  urls = []
  hold = null
  visible = 'visible'
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => visible)
  vi.stubGlobal('fetch', async (url: string) => {
    urls.push(url)
    if (url === '/api/agents') return ok([{ id: 'w1', name: 'One', created_at: '' }])
    const now = chats
    await hold
    return ok({ chats: now, more: false })
  })
  root = createRoot(document.createElement('div'))
})

afterEach(() => {
  act(() => root.unmount())
  vi.useRealTimers()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const asked = () => urls.filter((u) => u === '/api/chats').length
const pass = async (ms: number) => {
  await act(async () => void vi.advanceTimersByTime(ms))
  await settle()
}
async function render() {
  await act(async () => root.render(<WorkspacesProvider><ChatsProvider><Probe /></ChatsProvider></WorkspacesProvider>))
  await settle()
}

test('it asks every 30 s, every 5 s while a chat runs, and never while hidden', async () => {
  await render()
  let before = asked()
  await pass(29_000)
  expect(asked()).toBe(before)
  chats = [chat('a', 1, { running: true })]
  await pass(1_000)
  expect(asked()).toBe(before + 1)
  await pass(5_000)
  expect(asked()).toBe(before + 2)
  visible = 'hidden'
  before = asked()
  await pass(60_000)
  expect(asked()).toBe(before)
  visible = 'visible'
  await act(async () => void document.dispatchEvent(new Event('visibilitychange')))
  expect(asked()).toBe(before + 1)
})

test('one request at a time, and a call during one asks once more for a newer answer', async () => {
  await render()
  const before = asked()
  let release!: () => void
  hold = new Promise((r) => (release = r))
  await act(async () => { seen.refresh() })
  chats = [chat('b', 2), chat('a', 1)]
  await act(async () => { seen.refresh(); seen.refresh() })
  expect(asked()).toBe(before + 1)
  await act(async () => release())
  await settle()
  expect(asked()).toBe(before + 2)
  expect(seen.chats?.map((c) => c.id)).toEqual(['b', 'a'])
})

test('a chat of a workspace started in another tab loads the workspaces once', async () => {
  await render()
  const before = urls.filter((u) => u === '/api/agents').length
  chats = [chat('x', 3, { agent_id: 'elsewhere' })]
  await pass(30_000)
  await pass(30_000)
  expect(urls.filter((u) => u === '/api/agents')).toHaveLength(before + 1)
})

test('a new first page goes over the old one and keeps the older pages', () => {
  const shown = { chats: [chat('d', 4), chat('c', 3), chat('b', 2), chat('a', 1)], more: false }
  // b was used again: it moves up and is not listed twice.
  expect(ids(merge({ chats: [chat('b', 5), chat('d', 4)], more: true }, shown))).toEqual(['b', 'd', 'c', 'a'])
  expect(merge({ chats: [chat('b', 5), chat('d', 4)], more: true }, shown).more).toBe(false)
  // Without more pages the answer is the whole list, so what it lacks is gone.
  expect(ids(merge({ chats: [chat('d', 4)], more: false }, shown))).toEqual(['d'])
})
