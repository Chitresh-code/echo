import FolderOutlined from '@mui/icons-material/FolderOutlined'
import ChatBubbleOutline from '@mui/icons-material/ChatBubbleOutlineOutlined'
import Search from '@mui/icons-material/Search'
import { Alert, Box, Dialog, InputBase, Typography } from '@mui/material'
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { useNavigate } from 'react-router'
import { api, errorText } from '../api/client'
import { chatPath, type UserChat } from '../agent/chats'
import { ago } from '../format'
import { chatKey, useChats } from './chats'
import { useWorkspaces } from './workspaces'

const WAIT_MS = 200
// The api's limit on the search text.
const QUERY_CHARS = 100

type Row = { key: string; to: string; label: string; detail: string; workspace: boolean }

/** Finds a chat by its title or workspace, or a workspace by name, which also reaches one with no chats. */
export function SearchDialog({ onClose }: { onClose: () => void }) {
  const { chats: recent } = useChats()
  const { workspaces } = useWorkspaces()
  const navigate = useNavigate()
  const [text, setText] = useState('')
  const [found, setFound] = useState<{ query: string; chats: UserChat[] } | null>(null)
  const [error, setError] = useState('')
  const [active, setActive] = useState(0)
  const list = useRef<HTMLUListElement>(null)
  const query = text.trim()

  useEffect(() => {
    setActive(0)
    setError('')
    if (!query) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      api<{ chats: UserChat[] }>(`/api/chats?q=${encodeURIComponent(query)}`, { signal: controller.signal }).then(
        ({ chats }) => !controller.signal.aborted && setFound({ query, chats }),
        (e) => !controller.signal.aborted && setError(errorText(e)),
      )
    }, WAIT_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query])

  const names = new Map(workspaces?.map((w) => [w.id, w.name]))
  const chats = query ? (found?.chats ?? []) : (recent ?? []).slice(0, 10)
  const waiting = !!query && !error && found?.query !== query
  const rows: Row[] = [
    ...chats.map((c) => ({ key: chatKey(c), to: chatPath(c.agent_id, c.id), label: c.title, detail: [names.get(c.agent_id), ago(c.updated_at)].filter(Boolean).join(' · '), workspace: false })),
    ...(workspaces ?? []).filter((w) => w.name.toLowerCase().includes(query.toLowerCase())).map((w) => ({ key: w.id, to: chatPath(w.id, null), label: w.name, detail: 'New chat in this workspace', workspace: true })),
  ]
  const at = Math.min(active, rows.length - 1)

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [at])

  function pick(row: Row) {
    onClose()
    navigate(row.to)
  }

  function onKeyDown(e: KeyboardEvent) {
    if (e.nativeEvent.isComposing) return
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && rows.length) {
      e.preventDefault()
      setActive((at + (e.key === 'ArrowDown' ? 1 : -1) + rows.length) % rows.length)
    }
    // While an answer is on its way the rows belong to older text, so Enter waits for it.
    if (e.key === 'Enter' && rows[at] && !waiting) pick(rows[at])
  }

  const heading = (row: Row, i: number) => i === 0 || rows[i - 1].workspace !== row.workspace
  return (
    <Dialog open onClose={onClose} fullWidth maxWidth="sm" aria-label="Search chats and workspaces" sx={{ '& .MuiDialog-container': { alignItems: 'flex-start' } }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, px: 2, borderBottom: 1, borderColor: 'divider' }}>
        <Search fontSize="small" sx={{ color: 'text.secondary' }} />
        <InputBase
          autoFocus
          fullWidth
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Search chats and workspaces"
          inputProps={{
            'aria-label': 'Search chats and workspaces', maxLength: QUERY_CHARS, role: 'combobox', 'aria-expanded': rows.length > 0,
            'aria-controls': 'search-results', 'aria-activedescendant': rows[at] ? `search-${at}` : undefined,
          }}
          sx={{ minHeight: 48 }}
        />
      </Box>
      {error && <Alert severity="error" sx={{ borderRadius: 0 }}>The search did not work. {error}</Alert>}
      <Box component="ul" id="search-results" role="listbox" aria-label="Results" aria-busy={waiting} ref={list} sx={{ listStyle: 'none', m: 0, p: 1, overflowY: 'auto', maxHeight: '60vh', '&:empty': { p: 0 } }}>
        {rows.map((row, i) => (
          <Box component="li" role="presentation" key={row.key}>
            {heading(row, i) && (
              <Typography aria-hidden sx={{ px: 1, pt: 1, pb: 0.5, fontSize: 12, fontWeight: 600, color: 'text.secondary' }}>{row.workspace ? 'Workspaces' : 'Chats'}</Typography>
            )}
            <Box
              role="option"
              id={`search-${i}`}
              aria-selected={i === at}
              onClick={() => pick(row)}
              onMouseMove={() => setActive(i)}
              sx={{ display: 'flex', alignItems: 'center', gap: 1, minHeight: 40, px: 1, borderRadius: '8px', cursor: 'pointer', fontSize: 14, bgcolor: i === at ? 'var(--raised)' : undefined }}
            >
              {row.workspace ? <FolderOutlined sx={{ fontSize: 16, color: 'text.secondary' }} /> : <ChatBubbleOutline sx={{ fontSize: 16, color: 'text.secondary' }} />}
              <Box component="span" sx={{ flexGrow: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{row.label}</Box>
              <Box component="span" sx={{ flexShrink: 0, maxWidth: '45%', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontSize: 12, color: 'text.secondary' }}>{row.detail}</Box>
            </Box>
          </Box>
        ))}
      </Box>
      {/* Always in the page, so a screen reader hears it change. */}
      <Typography role="status" color="textSecondary" sx={{ px: 2, pb: waiting || !rows.length ? 2 : 0, pt: rows.length ? 0 : 1, fontSize: 13 }}>
        {waiting ? 'Searching…' : !rows.length && !error ? (query ? `Nothing matches “${query}”.` : 'Your chats and workspaces show up here.') : ''}
      </Typography>
    </Dialog>
  )
}
