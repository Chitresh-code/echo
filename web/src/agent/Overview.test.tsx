import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { click, ok, refused, settle } from '../test/dom'
import { Overview } from './Overview'
import { usePorts } from './ports'
import { useMcpServers } from './workspaceCommands'

const totals = { cost_micros: 90_000, input_tokens: 1200, output_tokens: 300, cache_read_tokens: 40_000, cache_write_tokens: 0, turns: 2, unpriced_tokens: 0 }
const server = (id: string, name: string, status = 'ok') => ({ id, name, kind: 'remote', url: '', status })
let answers: Record<string, () => Response>
let puts: unknown[]
let root: Root
let host: HTMLElement

beforeEach(() => {
  puts = []
  answers = {
    '/api/agents/a/chats/c1/usage': () => ok(totals),
    '/api/agents/a/skills': () => ok({ skills: [{ name: 's' }], truncated: false }),
    '/api/agents/a/notes': () => ok([{ name: 'n' }, { name: 'm' }]),
    '/api/agents/a/processes': () => ok({ processes: [{ name: 'web', command: 'npm run dev', status: 'running' }, { name: 'old', command: 'npm run build', status: 'exited' }], ports: [5173] }),
    '/api/mcp-servers': () => ok([server('s1', 'linear'), server('s2', 'sentry', 'needs_auth')]),
    '/api/agents/a/mcp-servers': () => ok([server('s1', 'linear')]),
  }
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    if (init.method === 'PUT') puts.push(JSON.parse(init.body as string))
    return answers[init.method === 'PUT' ? `PUT ${url}` : url]?.() ?? refused(404, 'not_found', 'Not found.')
  })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(() => {
  act(() => root.unmount())
  host.remove()
  vi.unstubAllGlobals()
})

const onPreview = vi.fn()
function Page({ version = 0, chatId = 'c1', filesError = '' }: { version?: number; chatId?: string | null; filesError?: string }) {
  const ports = usePorts('a', true, false)
  const mcp = useMcpServers('a', () => {})
  return (
    <Overview agentId="a" chatId={chatId} version={version} changed={3} filesError={filesError} onRetryFiles={() => {}} storage={{ used_bytes: 2048, limit_bytes: 4096 }}
      mode="ask" ports={ports} mcp={mcp} onFiles={() => {}} onPreview={onPreview} onLearned={() => {}} />
  )
}
async function render(props: Parameters<typeof Page>[0] = {}) {
  await act(async () => root.render(<MemoryRouter><Page {...props} /></MemoryRouter>))
  await settle()
}
const section = (name: string) => host.querySelector(`section[aria-label="${name}"]`)
const toggle = (name: string) => host.querySelector(`input[aria-label="${name}"]`) as HTMLInputElement
const retry = (name: string) => [...section(name)!.querySelectorAll('button')].find((b) => b.textContent === 'Retry')!

test('shows the chat, the workspace, what runs, the connectors and what was learned', async () => {
  await render()
  expect(section('This chat')?.textContent).toBe('This chatTokens41k in · 300 outCost$0.09')
  expect(section('Workspace')?.textContent).toBe('WorkspaceChanged files3Storage2 KB of 4 KBToolsAsk first')
  expect(section('Running')?.textContent).toContain('npm run dev')
  expect(section('Running')?.textContent).not.toContain('npm run build')
  await click(host.querySelector('[aria-label="Open preview of port 5173"]') as HTMLElement)
  expect(onPreview).toHaveBeenCalledWith(5173)
  expect(section('Connectors')?.textContent).toContain('Needs connecting in Connectors')
  expect(host.textContent).toContain('1 skill · 2 notes')
})

test('the cost follows each turn, and is left out for a model without a price', async () => {
  await render()
  answers['/api/agents/a/chats/c1/usage'] = () => ok({ ...totals, cost_micros: 120_000 })
  await render({ version: 1 })
  expect(section('This chat')?.textContent).toContain('$0.12')
  answers['/api/agents/a/chats/c1/usage'] = () => ok({ ...totals, cost_micros: 0, unpriced_tokens: 41_500 })
  await render({ version: 2 })
  expect(section('This chat')?.textContent).toBe('This chatTokens41k in · 300 out')
})

test('a new chat has no numbers yet', async () => {
  await render({ chatId: null })
  expect(section('This chat')).toBeNull()
})

test('each section fails and retries on its own', async () => {
  const good = { ...answers }
  for (const url of Object.keys(answers)) answers[url] = () => refused(503, 'unavailable', 'The service is busy.')
  await render({ filesError: 'The service is busy.' })
  for (const name of ['This chat', 'Workspace', 'Running', 'Connectors', 'Learned']) expect(section(name)?.textContent).toContain('This did not load. The service is busy.')
  answers = good
  await click(retry('This chat'))
  await settle()
  expect(section('This chat')?.textContent).toContain('$0.09')
  expect(section('Running')?.textContent).toContain('did not load')
  for (const name of ['Running', 'Connectors', 'Learned']) await click(retry(name))
  await settle()
  expect(host.textContent).toContain('npm run dev')
  expect(toggle('linear').checked).toBe(true)
})

test('a connector switch saves, and goes back with the reason when refused', async () => {
  await render()
  answers['PUT /api/agents/a/mcp-servers'] = () => ok([server('s1', 'linear'), server('s2', 'sentry')])
  await click(toggle('sentry'))
  await settle()
  expect(puts).toEqual([{ server_ids: ['s1', 's2'] }])
  expect(toggle('sentry').checked).toBe(true)
  answers['PUT /api/agents/a/mcp-servers'] = () => refused(503, 'unavailable', 'The service is busy.')
  await click(toggle('linear'))
  await settle()
  expect(toggle('linear').checked).toBe(true)
  expect(host.textContent).toContain('Connectors were not changed. The service is busy.')
})
