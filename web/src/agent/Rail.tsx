import AutoStoriesOutlined from '@mui/icons-material/AutoStoriesOutlined'
import DashboardOutlined from '@mui/icons-material/DashboardOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import Language from '@mui/icons-material/Language'
import TerminalIcon from '@mui/icons-material/Terminal'
import { Box, IconButton, Tooltip } from '@mui/material'
import { useState, type KeyboardEvent, type ReactNode } from 'react'
import { PANEL_NAMES, RAIL_WIDTH, type Panel } from './panels'

type Item = Panel | 'terminal'
const ITEMS: [Item, ReactNode][] = [
  ['overview', <DashboardOutlined sx={{ fontSize: 20 }} />],
  ['files', <FolderOutlined sx={{ fontSize: 20 }} />],
  ['preview', <Language sx={{ fontSize: 20 }} />],
  ['terminal', <TerminalIcon sx={{ fontSize: 20 }} />],
  ['learned', <AutoStoriesOutlined sx={{ fontSize: 20 }} />],
]

export const railId = (item: Item) => `rail-${item}`

type Props = {
  panel: Panel | null
  terminal: boolean
  /** A page started running that has not been looked at. */
  fresh: boolean
  onPanel: (panel: Panel | null) => void
  onTerminal: () => void
}

/** The strip on the right edge that opens the panels, one at a time, and the terminal. */
export function Rail({ panel, terminal, fresh, onPanel, onTerminal }: Props) {
  // One tab stop: the arrow keys move between the buttons.
  const [stop, setStop] = useState(0)

  function move(e: KeyboardEvent<HTMLElement>) {
    const last = ITEMS.length - 1
    const next = { ArrowDown: stop === last ? 0 : stop + 1, ArrowUp: stop === 0 ? last : stop - 1, Home: 0, End: last }[e.key]
    if (next === undefined) return
    e.preventDefault()
    setStop(next)
    document.getElementById(railId(ITEMS[next][0]))?.focus()
  }

  return (
    <Box
      role="toolbar"
      aria-label="Panels"
      aria-orientation="vertical"
      onKeyDown={move}
      sx={{ gridArea: '1 / 3 / 3 / 4', width: RAIL_WIDTH, boxSizing: 'border-box', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 0.75, py: 1, borderLeft: 1, borderColor: 'divider', bgcolor: 'var(--side)' }}
    >
      {ITEMS.map(([item, icon], i) => {
        const on = item === 'terminal' ? terminal : item === panel
        const news = item === 'preview' && fresh
        const name = item === 'terminal' ? 'Terminal' : PANEL_NAMES[item]
        return (
          <Tooltip key={item} title={item === 'terminal' ? 'Terminal (Ctrl+`)' : news ? 'Preview: a new page is running' : name} placement="left">
            <IconButton
              id={railId(item)}
              aria-label={news ? 'Preview, new page running' : name}
              aria-pressed={on}
              tabIndex={i === stop ? 0 : -1}
              onFocus={() => setStop(i)}
              onClick={() => (item === 'terminal' ? onTerminal() : onPanel(on ? null : item))}
              sx={{ width: 36, height: 36, borderRadius: '8px', color: on ? 'primary.main' : 'text.secondary', bgcolor: on ? 'var(--accentSoft)' : undefined }}
            >
              {icon}
              {news && <Box component="span" sx={{ position: 'absolute', top: 6, right: 6, width: 7, height: 7, borderRadius: '50%', bgcolor: 'primary.main' }} />}
            </IconButton>
          </Tooltip>
        )
      })}
    </Box>
  )
}
