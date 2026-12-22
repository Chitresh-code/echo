import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ok, refused } from '../test/dom'
import { usePorts } from './ports'
import { PreviewFrame } from './PreviewFrame'
import { PreviewPanel } from './PreviewPanel'
import { Processes } from './Processes'

let calls: { method: string; url: string }[]
let ports: number[]
let previewAnswer: () => Response
let root: Root
let host: HTMLElement

beforeEach(() => {
  calls = []
  ports = [3000]
  previewAnswer = () => ok({ url: 'http://a-3000.preview.localhost:8000/.echo-preview/start?token=t' })
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET'
    calls.push({ method, url })
    if (url.endsWith('/processes') && method === 'GET') {
      return ok({
        processes: [
          { name: 'web', command: 'npm run dev', cwd: null, status: 'running', exit_code: null, started_at: 1 },
          { name: 'build', command: 'npm run build', cwd: null, status: 'exited', exit_code: 1, started_at: 1 },
        ],
        ports,
      })
    }
    if (url.endsWith('/logs')) return ok({ name: 'web', log: 'ready on 3000' })
    if (url.endsWith('/preview')) return previewAnswer()
    if (method === 'DELETE') return ok({})
    if (url.includes('/file?')) return ok({ path: 'a.txt', content: 'x', encoding: 'utf-8' })
    return refused(404, 'not_found', 'No.')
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

const flush = () => act(async () => { for (let i = 0; i < 10; i++) await new Promise((r) => setTimeout(r, 0)) })
const button = (text: string) => [...host.querySelectorAll('button')].find((b) => b.textContent === text)!
const click = async (el: Element) => { await act(async () => (el as HTMLElement).click()); await flush() }

// The page's wiring: the hook, the Processes list and the Preview panel.
let ports_: ReturnType<typeof usePorts>
function Harness({ active = true, preview = false }: { active?: boolean; preview?: boolean }) {
  const p = usePorts('a', active, preview)
  const [port, setPort] = useState<number | null>(null)
  ports_ = p
  return (
    <>
      <Processes agentId="a" ports={p} onShow={setPort} />
      <PreviewPanel agentId="a" ports={p} port={port} onPort={setPort} />
    </>
  )
}
const load = () => act(async () => { await ports_.load() })
const tabs = () => [...host.querySelectorAll('[role="tab"]')].map((t) => `${t.textContent}${t.getAttribute('aria-selected') === 'true' ? '*' : ''}`)
const frames = () => [...host.querySelectorAll('iframe')].map((f) => f.title)

test('shows processes, their state, output and the listening ports', async () => {
  await act(async () => root.render(<Harness />))
  await flush()
  const text = host.textContent ?? ''
  expect(text).toContain('npm run dev')
  expect(text).toContain('exited 1')
  expect(button('3000')).toBeTruthy()
  expect([...host.querySelectorAll('button')].filter((b) => b.textContent === 'Stop')).toHaveLength(1)
  await click(button('Output'))
  expect(host.textContent).toContain('ready on 3000')
  calls = []
  await click(button('Stop'))
  expect(calls[0]).toEqual({ method: 'DELETE', url: '/api/agents/a/processes/web' })
  expect(calls[1]).toEqual({ method: 'GET', url: '/api/agents/a/processes' })
})

test('a port that starts listening is news until Preview is opened', async () => {
  await act(async () => root.render(<Harness />))
  await flush()
  // Already running when first seen.
  expect(ports_.fresh).toBe(false)
  ports = [3000, 5173]
  await load()
  expect(ports_.fresh).toBe(true)
  expect(tabs()).toEqual(['Port 3000*', 'Port 5173'])
  await act(async () => root.render(<Harness preview />))
  expect(ports_.fresh).toBe(false)
  ports = [3000, 5173, 8080]
  await load()
  expect(ports_.fresh).toBe(false)
})

test('a page keeps its tab while on screen, though its server stopped, and stays loaded behind others', async () => {
  ports = [3000, 5173]
  await act(async () => root.render(<Harness preview />))
  await flush()
  expect(frames()).toEqual(['Preview of port 3000'])
  await click(button('5173'))
  expect(frames()).toEqual(['Preview of port 3000', 'Preview of port 5173'])
  ports = [3000]
  await load()
  expect(tabs()).toEqual(['Port 3000', 'Port 5173*'])
  expect(host.textContent).toContain('Nothing is listening on port 5173')
  await click(button('Port 3000'))
  expect(tabs()).toEqual(['Port 3000*'])
})

test('with nothing running Preview says how to start something', async () => {
  ports = []
  await act(async () => root.render(<Harness preview />))
  await flush()
  expect(host.textContent).toContain('Ask the agent to start your app')
})

test('nothing is asked while no panel needs it', async () => {
  await act(async () => root.render(<Harness active={false} />))
  await flush()
  expect(calls).toEqual([])
})

test('a preview is a sandboxed frame with a full screen button', async () => {
  await act(async () => root.render(<PreviewFrame agentId="a" port={3000} listening shown />))
  await flush()
  const frame = host.querySelector('iframe')!
  expect(frame.getAttribute('src')).toBe('http://a-3000.preview.localhost:8000/.echo-preview/start?token=t')
  expect(frame.getAttribute('sandbox')).toBe('allow-scripts allow-forms allow-same-origin allow-popups allow-downloads')
  const requestFullscreen = vi.fn(() => Promise.resolve())
  host.querySelector('section')!.requestFullscreen = requestFullscreen
  await click(host.querySelector('[aria-label="Full screen"]')!)
  expect(requestFullscreen).toHaveBeenCalled()
})

test('with previews off the tab says so and shows no frame', async () => {
  previewAnswer = () => refused(404, 'preview_off', 'Off.')
  await act(async () => root.render(<PreviewFrame agentId="a" port={3000} listening={false} shown />))
  await flush()
  expect(host.querySelector('iframe')).toBeNull()
  expect(host.textContent).toContain('Previews are not set up')
  expect(host.textContent).toContain('Nothing is listening on port 3000')
})
