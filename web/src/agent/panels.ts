import { useLayoutEffect, useState, type RefObject } from 'react'
import { read } from '../storage'

export const PANELS = ['overview', 'files', 'preview', 'learned'] as const
export type Panel = (typeof PANELS)[number]
export const PANEL_NAMES: Record<Panel, string> = { overview: 'Overview', files: 'Files', preview: 'Preview', learned: 'Learned' }

export const PANEL = 'echo.panel'
export const PANEL_WIDTH = 'echo.panel.width'
export const DEFAULT_WIDTH = 640
/** An editor any narrower is not usable. */
export const MIN_WIDTH = 320
export const RAIL_WIDTH = 52
const CHAT_MIN = 360
const LEARNED_WIDTH = 400
const OVERVIEW_WIDTH = 300
// The chat's own 720 px, the Overview card and the rail.
const CARD_FROM = 1072
// The chat at its narrowest, a panel at its narrowest and the rail, with a little to spare.
const SIDE_FROM = 772

export const asPanel = (value: string | null): Panel | null => PANELS.find((p) => p === value) ?? null

/** The panel last left open: null for none, undefined when it was never chosen. */
export function readPanel(): Panel | null | undefined {
  const value = read(PANEL)
  // Stored before there was more than one panel.
  if (value === 'open') return 'files'
  if (value === 'closed' || value === 'none') return null
  return asPanel(value) ?? undefined
}

/** How a panel shows in the width left beside the sidebar: a card or a column next to the chat, or over it. */
export function placement(panel: Panel, space: number): 'card' | 'side' | 'cover' {
  if (space < SIDE_FROM) return 'cover'
  return panel === 'overview' && space >= CARD_FROM ? 'card' : 'side'
}

/** Overview opens by itself only where it costs the chat nothing. */
export const defaultPanel = (space: number): Panel | null => (space >= CARD_FROM ? 'overview' : null)

export const maxWidth = (space: number) => Math.max(MIN_WIDTH, space - RAIL_WIDTH - CHAT_MIN)
export const clampWidth = (width: number, space: number) => Math.round(Math.max(MIN_WIDTH, Math.min(width, maxWidth(space))))

/** A panel's width beside the chat; Files and Preview share the one the user sets. */
export function panelWidth(panel: Panel, chosen: number, space: number): number {
  if (panel === 'overview') return OVERVIEW_WIDTH
  return clampWidth(panel === 'learned' ? LEARNED_WIDTH : chosen, space)
}

/** The element's width, kept current; the window's until it is first measured. */
export function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [width, setWidth] = useState(window.innerWidth)
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const measure = () => setWidth(el.clientWidth)
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [ref])
  return width
}
