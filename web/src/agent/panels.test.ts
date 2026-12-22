import { afterEach, expect, test } from 'vitest'
import { clampWidth, defaultPanel, panelWidth, placement, readPanel } from './panels'

afterEach(() => localStorage.clear())

test('Overview is a card, then a panel, then covers the chat, as the width shrinks', () => {
  expect([1072, 1071, 772, 771].map((w) => placement('overview', w))).toEqual(['card', 'side', 'side', 'cover'])
  expect([1072, 771].map((w) => placement('files', w))).toEqual(['side', 'cover'])
  expect([1072, 1071].map(defaultPanel)).toEqual(['overview', null])
})

test('a panel is never too narrow to use, and leaves the chat 360 px', () => {
  expect(clampWidth(100, 1400)).toBe(320)
  expect(clampWidth(5000, 1400)).toBe(1400 - 52 - 360)
  for (const width of [772, 900, 1300]) for (const panel of ['overview', 'files', 'learned'] as const) {
    expect(width - 52 - panelWidth(panel, 640, width)).toBeGreaterThanOrEqual(360)
  }
})

test('what was stored before there were several panels still counts', () => {
  const stored = (value: string) => (localStorage.setItem('echo.panel', value), readPanel())
  expect(readPanel()).toBeUndefined()
  expect(['open', 'closed', 'none', 'learned', 'nonsense'].map(stored)).toEqual(['files', null, null, 'learned', undefined])
})
