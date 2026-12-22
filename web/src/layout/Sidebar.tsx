import CableOutlined from '@mui/icons-material/CableOutlined'
import Close from '@mui/icons-material/Close'
import InsightsOutlined from '@mui/icons-material/InsightsOutlined'
import DeleteOutline from '@mui/icons-material/DeleteOutlined'
import EditOutlined from '@mui/icons-material/EditOutlined'
import FolderOutlined from '@mui/icons-material/FolderOutlined'
import DarkModeOutlined from '@mui/icons-material/DarkModeOutlined'
import KeyOutlined from '@mui/icons-material/KeyOutlined'
import LightModeOutlined from '@mui/icons-material/LightModeOutlined'
import PanToolOutlined from '@mui/icons-material/PanToolOutlined'
import PersonOutlined from '@mui/icons-material/PersonOutlined'
import Search from '@mui/icons-material/Search'
import ViewSidebarOutlined from '@mui/icons-material/ViewSidebarOutlined'
import {
  Alert, Box, Button, Divider, IconButton, Link, ListItemIcon, Menu, MenuItem, Skeleton, Tooltip, Typography,
} from '@mui/material'
import { keyframes } from '@mui/material/styles'
import { useEffect, useState, type ReactNode } from 'react'
import { Link as RouterLink, NavLink, useMatch, useNavigate } from 'react-router'
import { chatPath, type UserChat } from '../agent/chats'
import { useAuth } from '../auth'
import { ago } from '../format'
import { useMode } from '../theme'
import { chatKey, useChats } from './chats'
import { DeleteChat } from './DeleteChat'
import { Logo } from './Logo'
import { SearchDialog } from './SearchDialog'
import { useWorkspaces } from './workspaces'

const rowSx = {
  display: 'flex', alignItems: 'center', gap: 1.25, minHeight: 36, px: 1.25, borderRadius: '8px', color: 'text.primary',
  textDecoration: 'none', fontSize: 14, minWidth: 0,
  '&:hover': { bgcolor: 'var(--raised)' },
  '&.active, &[aria-current="page"]': { bgcolor: 'var(--accentSoft)', fontWeight: 500 },
  '&:focus-visible': { outline: '2px solid var(--accent)', outlineOffset: -2 },
}

const touch = { width: 44, height: 44 }

function NavItem({ to, icon, label, collapsed, end }: { to: string; icon: ReactNode; label: string; collapsed: boolean; end?: boolean }) {
  const link = (
    <Link component={NavLink} to={to} end={end} aria-label={collapsed ? label : undefined} sx={{ ...rowSx, justifyContent: collapsed ? 'center' : undefined }}>
      {icon}
      {!collapsed && label}
    </Link>
  )
  return collapsed ? <Tooltip title={label} placement="right">{link}</Tooltip> : link
}

type Props = {
  /** The thin rail on wide screens: links as icons, no chats. */
  collapsed?: boolean
  /** Collapses or expands, on wide screens. */
  onToggle?: () => void
  /** Closes the phone's drawer. Set there only, where everything is also sized for a finger. */
  onClose?: () => void
}

const MAC = /Mac|iPhone|iPad/.test(navigator.platform)

/** The left side of every signed-in page: new chat, search, every workspace's chats, account. */
export function Sidebar({ collapsed = false, onToggle, onClose }: Props) {
  const phone = !!onClose
  const [searching, setSearching] = useState(false)
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((MAC ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearching(true)
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  const search = (
    <Tooltip title={`Search (${MAC ? '⌘' : 'Ctrl+'}K)`} placement={collapsed ? 'right' : 'bottom'}>
      <IconButton size="small" onClick={() => setSearching(true)} aria-label="Search chats" aria-haspopup="dialog" sx={phone ? touch : undefined}>
        <Search fontSize="small" />
      </IconButton>
    </Tooltip>
  )
  return (
    <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', gap: 1, p: 1, bgcolor: 'var(--side)' }}>
      <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: collapsed ? 'center' : undefined, minHeight: 40, pl: collapsed ? 0 : 1 }}>
        {!collapsed && (
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, fontWeight: 600, fontSize: 15, flexGrow: 1 }}>
            <Logo />
            Echo
          </Box>
        )}
        {!collapsed && search}
        {onClose && (
          <IconButton onClick={onClose} aria-label="Close the chat list" sx={touch}>
            <Close fontSize="small" />
          </IconButton>
        )}
        {onToggle && (
          <Tooltip title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} placement="right">
            <IconButton size="small" onClick={onToggle} aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={!collapsed}>
              <ViewSidebarOutlined fontSize="small" />
            </IconButton>
          </Tooltip>
        )}
      </Box>
      {!phone && <NavItem to="/" end icon={<EditOutlined fontSize="small" />} label="New chat" collapsed={collapsed} />}
      {collapsed && <Box sx={{ display: 'flex', justifyContent: 'center' }}>{search}</Box>}
      {collapsed ? <Box sx={{ flexGrow: 1 }} /> : <ChatRows phone={phone} onOpen={onClose} />}
      <Account collapsed={collapsed} />
      {phone && (
        <Button component={RouterLink} to="/" onClick={onClose} variant="contained" startIcon={<EditOutlined />} sx={{ minHeight: 48, flexShrink: 0, mb: 'env(safe-area-inset-bottom)' }}>New chat</Button>
      )}
      {searching && <SearchDialog onClose={() => setSearching(false)} />}
    </Box>
  )
}

const pulse = keyframes`50% { opacity: .35 }`

function State({ chat }: { chat: UserChat }) {
  if (chat.waiting) {
    return (
      <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.5, color: 'warning.main', fontWeight: 500 }}>
        <PanToolOutlined sx={{ fontSize: 12 }} />
        Approve
      </Box>
    )
  }
  if (chat.running) {
    return (
      <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, color: 'primary.main' }}>
        <Box component="span" aria-hidden sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: 'primary.main', animation: `${pulse} 1.6s ease-in-out infinite`, '@media (prefers-reduced-motion: reduce)': { animation: 'none' } }} />
        Working
      </Box>
    )
  }
  return <Box component="span" sx={{ color: 'text.secondary' }}>{ago(chat.updated_at)}</Box>
}

const clip = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } as const

function ChatRows({ phone, onOpen }: { phone: boolean; onOpen?: () => void }) {
  const { chats, more, error, loadingMore, moreError, refresh, loadMore, drop } = useChats()
  const { workspaces } = useWorkspaces()
  const open = useMatch('/w/:agentId/c/:chatId')?.params
  const navigate = useNavigate()
  const [deleting, setDeleting] = useState<UserChat | null>(null)
  const names = new Map(workspaces?.map((w) => [w.id, w.name]))

  const group = (heading: string, list: UserChat[]) => list.length > 0 && (
    <Box component="section" aria-label={`${heading} chats`}>
      <Typography component="h2" sx={{ px: 1.25, pt: 1.5, pb: 0.75, fontSize: 12, fontWeight: 600, color: 'text.secondary' }}>{heading}</Typography>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0, display: 'flex', flexDirection: 'column', gap: 0.25 }}>
        {list.map((chat) => (
          <Box component="li" key={chatKey(chat)} sx={{ position: 'relative', '&:hover .delete, &:focus-within .delete': { opacity: 1 } }}>
            <Link component={NavLink} to={chatPath(chat.agent_id, chat.id)} title={chat.title} onClick={onOpen} sx={{ ...rowSx, display: 'block', py: phone ? 1.25 : 0.75 }}>
              <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                <Box component="span" sx={{ ...clip, flexGrow: 1, fontSize: 13.5, fontWeight: chat.waiting ? 500 : undefined }}>{chat.title}</Box>
                <Box component="span" sx={{ flexShrink: 0, fontSize: 12 }}><State chat={chat} /></Box>
              </Box>
              <Box component="span" sx={{ display: 'flex', alignItems: 'center', gap: 0.75, pr: phone ? 5 : 3.5, mt: 0.25, minHeight: 18, fontSize: 12, fontWeight: 400, color: 'text.secondary' }}>
                <FolderOutlined sx={{ fontSize: 13 }} />
                <Box component="span" sx={clip}>{names.get(chat.agent_id)}</Box>
              </Box>
            </Link>
            {!chat.running && (
              <Tooltip title="Delete chat">
                <IconButton
                  className="delete"
                  size="small"
                  aria-label={`Delete chat ${chat.title}`}
                  onClick={() => setDeleting(chat)}
                  sx={{ position: 'absolute', right: 4, bottom: phone ? 0 : 2, width: phone ? 44 : 26, height: phone ? 44 : 26, opacity: phone ? 1 : 0, '@media (hover: none)': { opacity: 1 } }}
                >
                  <DeleteOutline sx={{ fontSize: 16 }} />
                </IconButton>
              </Tooltip>
            )}
          </Box>
        ))}
      </Box>
    </Box>
  )

  const busy = (c: UserChat) => c.running || c.waiting
  return (
    <Box sx={{ flexGrow: 1, minHeight: 0, overflowY: 'auto' }}>
      {chats === null ? (
        error ? (
          <Box role="alert" sx={{ px: 1.25, py: 1, display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 1 }}>
            <Typography color="textSecondary" sx={{ fontSize: 13 }}>Your chats did not load. {error}</Typography>
            <Button size="small" variant="outlined" onClick={refresh} sx={{ minHeight: 32 }}>Retry</Button>
          </Box>
        ) : (
          <Box role="status" aria-label="Loading your chats" sx={{ px: 1.25, py: 1, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
            {[82, 64, 74].map((w) => <Box key={w}><Skeleton width={`${w}%`} /><Skeleton width={`${w - 30}%`} height={14} /></Box>)}
          </Box>
        )
      ) : chats.length === 0 ? (
        <Typography color="textSecondary" sx={{ px: 1.25, py: 1, fontSize: 13 }}>Your chats show up here.</Typography>
      ) : (
        <>
          {group('Active', chats.filter(busy))}
          {group('Recent', chats.filter((c) => !busy(c)))}
          {moreError && <Alert severity="error" sx={{ m: 0.5, fontSize: 13 }}>Older chats did not load. {moreError}</Alert>}
          {more && (
            <Button size="small" onClick={loadMore} disabled={loadingMore} sx={{ display: 'block', mx: 'auto', mt: 0.5 }}>
              {loadingMore ? 'Loading…' : 'Show more'}
            </Button>
          )}
        </>
      )}
      {deleting && (
        <DeleteChat
          agentId={deleting.agent_id}
          chat={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={() => {
            setDeleting(null)
            drop(deleting)
            if (deleting.id === open?.chatId && deleting.agent_id === open?.agentId) navigate(chatPath(deleting.agent_id, null), { replace: true })
          }}
        />
      )}
    </Box>
  )
}

const PLACES = [
  { to: '/credentials', label: 'Credentials', icon: <KeyOutlined fontSize="small" /> },
  { to: '/mcp', label: 'Connectors', icon: <CableOutlined fontSize="small" /> },
  { to: '/usage', label: 'Usage', icon: <InsightsOutlined fontSize="small" /> },
]

function Account({ collapsed }: { collapsed: boolean }) {
  const { user, signOut } = useAuth()
  const { mode, toggle } = useMode()
  const navigate = useNavigate()
  const [menu, setMenu] = useState<HTMLElement | null>(null)
  const name = user?.name ?? 'Account'

  return (
    <>
      <Divider />
      <Box
        component="button"
        type="button"
        aria-label={collapsed ? 'Account' : undefined}
        aria-haspopup="menu"
        onClick={(e: React.MouseEvent<HTMLElement>) => setMenu(e.currentTarget)}
        sx={{ ...rowSx, border: 0, bgcolor: 'transparent', font: 'inherit', cursor: 'pointer', justifyContent: collapsed ? 'center' : undefined, minHeight: 44 }}
      >
        <Box component="span" sx={{ display: 'grid', placeItems: 'center', width: 28, height: 28, flexShrink: 0, borderRadius: 999, border: 1, borderColor: 'divider', bgcolor: 'var(--raised)' }}>
          <PersonOutlined fontSize="small" />
        </Box>
        {!collapsed && <Box component="span" sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Box>}
      </Box>
      <Menu
        anchorEl={menu}
        open={!!menu}
        onClose={() => setMenu(null)}
        anchorOrigin={{ vertical: 'top', horizontal: 'left' }}
        transformOrigin={{ vertical: 'bottom', horizontal: 'left' }}
      >
        <Box sx={{ px: 2, py: 1 }}>
          <Typography sx={{ fontWeight: 600 }}>{user?.name ?? 'Signed in'}</Typography>
          {user?.email && <Typography variant="body2" color="textSecondary">{user.email}</Typography>}
        </Box>
        <Divider />
        {PLACES.map(({ to, label, icon }) => (
          <MenuItem key={to} component={NavLink} to={to} onClick={() => setMenu(null)}>
            <ListItemIcon>{icon}</ListItemIcon>
            {label}
          </MenuItem>
        ))}
        <Divider />
        <MenuItem onClick={toggle}>
          <ListItemIcon>{mode === 'dark' ? <LightModeOutlined fontSize="small" /> : <DarkModeOutlined fontSize="small" />}</ListItemIcon>
          {mode === 'dark' ? 'Light theme' : 'Dark theme'}
        </MenuItem>
        <MenuItem
          onClick={async () => {
            setMenu(null)
            await signOut()
            navigate('/signin')
          }}
        >
          Sign out
        </MenuItem>
      </Menu>
    </>
  )
}
