import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, test } from 'vitest'
import { click } from '../test/dom'
import { ChangedFiles } from './ChangedFiles'

let root: Root
let host: HTMLElement
let opened: string[]
beforeEach(() => {
  opened = []
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

type File = { path: string; status: string; added: number | null; removed: number | null }
const file = (path: string, status = 'M', added: number | null = 3, removed: number | null = 1): File => ({ path, status, added, removed })
const render = (files: File[], total = files.length, overlapped = false) =>
  act(async () => root.render(<ChangedFiles changed={{ files, total, overlapped }} onOpen={(p) => opened.push(p)} />))
const rows = () => [...host.querySelectorAll('li > *')].map((r) => r.getAttribute('aria-label'))
const button = (text: string) => [...host.querySelectorAll('button')].find((b) => b.textContent === text)!

test('each file says what happened to it, and a deleted one is not a link', async () => {
  await render([file('src/a.ts'), file('b.png', 'A', null, null), file('old.ts', 'D', 0, 9)])
  expect(rows()).toEqual(['src/a.ts, changed, 3 lines added, 1 removed', 'b.png, new, binary', 'old.ts, deleted, 0 lines added, 9 removed'])
  expect(host.querySelector('h3')?.textContent).toBe('3 files changed')
  expect(host.querySelectorAll('li button')).toHaveLength(2)
  await click(host.querySelector('li button') as HTMLElement)
  expect(opened).toEqual(['src/a.ts'])
})

test('five show at first, and the rest on request', async () => {
  await render(Array.from({ length: 12 }, (_, i) => file(`f${i}`)))
  expect(rows()).toHaveLength(5)
  await click(button('Show all 12'))
  expect(rows()).toHaveLength(12)
  await click(button('Show fewer'))
  expect(rows()).toHaveLength(5)
})

test('past what the api lists it says how many are missing, and that another turn ran too', async () => {
  await render(Array.from({ length: 100 }, (_, i) => file(`f${i}`)), 130, true)
  expect(host.querySelector('h3')?.textContent).toBe('Changed while this ran: 130 files')
  expect(button('Show all 100 listed')).toBeTruthy()
  expect(host.textContent).toContain('30 more are not listed.')
})
