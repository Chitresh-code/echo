import ArrowBack from '@mui/icons-material/ArrowBack'
import Close from '@mui/icons-material/Close'
import DashboardOutlined from '@mui/icons-material/DashboardOutlined'
import MenuIcon from '@mui/icons-material/Menu'
import MoreHoriz from '@mui/icons-material/MoreHoriz'
import TerminalIcon from '@mui/icons-material/Terminal'
import {
  Alert, Box, Button, ButtonBase, Divider, IconButton, Link, Menu, MenuItem, Tooltip, Typography, useMediaQuery,
} from '@mui/material'
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { Link as RouterLink, useLocation, useNavigate, useOutletContext, useParams } from 'react-router'
import { api, ApiError, errorText } from '../api/client'
import type { Agent, GitFileStatus, Storage, Tree } from '../api/types'
import { BottomPanel } from '../agent/BottomPanel'
import { Chat } from '../agent/Chat'
import { chatPath, takeOldChat } from '../agent/chats'
import type { NewKind } from '../agent/Explorer'
import { useOpenFiles } from '../agent/files'
import { FilesPanel } from '../agent/FilesPanel'
import { Learned } from '../agent/Knowledge'
import { Overview } from '../agent/Overview'
import {
  asPanel, clampWidth, DEFAULT_WIDTH, defaultPanel, maxWidth, MIN_WIDTH, PANEL, PANEL_NAMES, PANEL_WIDTH, PANELS, panelWidth, placement, RAIL_WIDTH, readPanel, useWidth,
  type Panel,
} from '../agent/panels'
import { usePorts } from '../agent/ports'
import { PreviewPanel } from '../agent/PreviewPanel'
import { Processes } from '../agent/Processes'
import { Rail, railId } from '../agent/Rail'
import { statusLetters } from '../agent/tree'
import { useMcpServers } from '../agent/workspaceCommands'
import { useChats } from '../layout/chats'
import { DeleteChat } from '../layout/DeleteChat'
import type { ShellContext } from '../layout/Shell'
import { DeleteDialog, NameInput } from '../layout/WorkspaceActions'
import { useWorkspaces } from '../layout/workspaces'
import { read, write } from '../storage'
import { AgentDialog } from './AgentDialog'
import type { Handover } from './Home'

/** Set on the history entry a phone's panel was opened with, so closing it can go back to the chat. */
type PanelState = { panel?: boolean } | null

export default function Workspace() {
  const { agentId = '', chatId = null } = useParams()
  // A new workspace id means a new page: every panel starts fresh.
  return <WorkspacePage key={agentId} agentId={agentId} chatId={chatId} />
}

function WorkspacePage({ agentId, chatId }: { agentId: string; chatId: string | null }) {
  const location = useLocation()
  const navigate = useNavigate()
  const { workspaces, upsert } = useWorkspaces()
  const { chats, refresh: refreshChats, drop } = useChats()
  const { openSidebar } = useOutletContext<ShellContext>()
  const wideScreen = useMediaQuery('(min-width:900px)', { noSsr: true })

  // The message typed on home: taken once and dropped from the history entry, so a reload or
  // going back and forth never sends it again.
  const [initial] = useState(() => (location.state as Handover | null)?.send)
  const arrived = useRef(false)
  useEffect(() => {
    if (arrived.current) return
    arrived.current = true
    if (initial) navigate(location.pathname, { replace: true, state: null })
    else if (!chatId) {
      // A tab open from before chats had addresses goes back to the chat it was in.
      const old = takeOldChat(agentId)
      if (old) navigate(chatPath(agentId, old), { replace: true })
    }
  }, [initial, location.pathname, navigate, agentId, chatId])

  // The chat on screen. A new chat getting its address keeps the same Chat, mid-turn; any other
  // change of address (New chat, the chat list, back and forward) opens the chat it names.
  const [shown, setShown] = useState({ key: 0, id: chatId })
  const adoptedId = useRef<string | null>(null)
  // Read when a turn starts, by a callback made before it did.
  const here = useRef(location)
  here.current = location
  if (shown.id !== chatId) setShown({ key: chatId && chatId === adoptedId.current ? shown.key : shown.key + 1, id: chatId })
  const adopted = (id: string) => {
    adoptedId.current = id
    // The panel open over a phone's chat stays open: it is part of the address there.
    const { search, state } = here.current
    navigate({ pathname: chatPath(agentId, id), search }, { replace: true, state: (state as PanelState)?.panel ? { panel: true } : null })
  }

  const [agent, setAgent] = useState<Agent | null>(null)
  const [missing, setMissing] = useState(false)
  const [tree, setTree] = useState<Tree | null>(null)
  const [treeError, setTreeError] = useState('')
  const [statuses, setStatuses] = useState<GitFileStatus[]>([])
  const [storage, setStorage] = useState<Storage | null>(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [mcpError, setMcpError] = useState('')
  const mcp = useMcpServers(agentId, setMcpError)
  const [version, setVersion] = useState(0)
  const [renaming, setRenaming] = useState(false)
  const [menu, setMenu] = useState<HTMLElement | null>(null)
  const [dialog, setDialog] = useState<'purpose' | 'delete' | 'deleteChat' | null>(null)
  const [loaded, setLoaded] = useState<{ id: string | null; title: string } | null>(null)
  const [terminal, setTerminal] = useState(false)
  const [port, setPort] = useState<number | null>(null)
  // On a phone the files show as the list or the editor, one at a time.
  const [browsing, setBrowsing] = useState(true)

  const grid = useRef<HTMLDivElement>(null)
  const space = useWidth(grid)
  const [chosen, setChosen] = useState(readPanel)
  const [width, setWidth] = useState(() => Number(read(PANEL_WIDTH)) || DEFAULT_WIDTH)
  // On a phone the open panel is in the address, so the phone's Back button returns to the chat.
  const panel = !wideScreen ? asPanel(new URLSearchParams(location.search).get('panel')) : chosen === undefined ? defaultPanel(space) : chosen
  const place = !panel ? null : wideScreen ? placement(panel, space) : 'cover'
  // Files and Preview mount when first opened and stay, so unsaved edits and a page's state survive closing them.
  const [kept, setKept] = useState<Panel[]>([])
  if (panel && !kept.includes(panel)) setKept([...kept, panel])

  const chat = chats?.find((c) => c.agent_id === agentId && c.id === shown.id)
  const title = chat?.title ?? (loaded && loaded.id === shown.id ? loaded.title : shown.id && shown.id !== adoptedId.current ? '' : 'New chat')
  const running = chats?.some((c) => c.agent_id === agentId && c.running) ?? false
  const ports = usePorts(agentId, terminal || panel === 'overview' || panel === 'preview' || running, panel === 'preview')
  const files = useOpenFiles(agentId)
  const letters = useMemo(() => statusLetters(statuses), [statuses])

  // The sidebar's copy is the live one: a rename there shows here at once.
  const live = workspaces?.find((a) => a.id === agentId) ?? agent
  const liveRef = useRef(live)
  liveRef.current = live

  useEffect(() => {
    if (!live) return
    document.title = [title, live.name, 'Echo'].filter(Boolean).join(' · ')
    return () => {
      document.title = 'Echo'
    }
  }, [live, title])

  const refreshTree = useCallback(async () => {
    try {
      const [t, s] = await Promise.all([
        api<Tree>(`/api/agents/${agentId}/tree`),
        api<GitFileStatus[]>(`/api/agents/${agentId}/git/status`),
      ])
      setTree(t)
      setStatuses(s)
      setTreeError('')
    } catch (e) {
      setTreeError(errorText(e))
    }
    // Only a hint, so a failure leaves the line out instead of showing an error.
    api<Storage>(`/api/agents/${agentId}/usage`).then(setStorage, () => setStorage(null))
  }, [agentId])

  useEffect(() => {
    api<Agent>(`/api/agents/${agentId}`).then(
      (a) => {
        setAgent(a)
        refreshTree()
      },
      (e) => (e instanceof ApiError && e.status === 404 ? setMissing(true) : setError(errorText(e))),
    )
  }, [agentId, refreshTree])

  const { refresh } = files
  const { load: loadPorts } = ports
  const afterTurn = useCallback(() => {
    refreshTree()
    refresh()
    refreshChats()
    // The turn may have started a server after the last poll.
    loadPorts()
    setVersion((v) => v + 1)
  }, [refreshTree, refresh, refreshChats, loadPorts])

  // The api names a new workspace and marks it used when a turn starts: the sidebar catches up.
  const turnStarted = useCallback(() => {
    refreshChats()
    api<Agent>(`/api/agents/${agentId}`).then((a) => (setAgent(a), upsert(a)), () => {})
  }, [agentId, upsert, refreshChats])

  const saved = useCallback((a: Agent) => (setAgent(a), upsert(a)), [upsert])

  const titled = useCallback((name: string) => {
    const current = liveRef.current
    if (current) upsert({ ...current, name })
  }, [upsert])

  // Where the focus goes once a panel that covered the chat, or was closed from inside, is gone.
  const returnTo = useRef<string | null>(null)
  function showPanel(next: Panel | null) {
    if (!next && panel) returnTo.current = wideScreen ? railId(panel) : 'open-workspace'
    if (wideScreen) {
      setChosen(next)
      write(PANEL, next ?? 'none')
    } else if (next) {
      navigate({ search: `?panel=${next}` }, { replace: !!panel, state: panel ? location.state : { panel: true } })
    } else if ((location.state as PanelState)?.panel) navigate(-1)
    else navigate({ search: '' }, { replace: true })
  }

  const back = useRef<HTMLButtonElement>(null)
  const phonePanel = !wideScreen && !!panel
  const wasPhonePanel = useRef(false)
  useEffect(() => {
    if (phonePanel && !wasPhonePanel.current) back.current?.focus()
    else if (!panel && (returnTo.current || wasPhonePanel.current)) document.getElementById(returnTo.current ?? 'open-workspace')?.focus()
    wasPhonePanel.current = phonePanel
    returnTo.current = null
  }, [panel, phonePanel])

  // Ctrl+` as in VS Code. Capture phase, so it works while a terminal or the editor has focus.
  useEffect(() => {
    const key = (e: globalThis.KeyboardEvent) => {
      if (e.ctrlKey && !e.altKey && !e.metaKey && e.code === 'Backquote') {
        e.preventDefault()
        e.stopPropagation()
        setTerminal((t) => !t)
      }
    }
    window.addEventListener('keydown', key, true)
    return () => window.removeEventListener('keydown', key, true)
  }, [])

  const openFile = (path: string, diff = false) => {
    showPanel('files')
    setBrowsing(false)
    // A file already open stays as it is, unless its changes were asked for.
    if (diff && letters.has(path) && files.files.some((f) => f.path === path)) files.setMode(path, 'diff')
    files.open(path, letters.has(path))
  }

  function openPreview(p?: number) {
    if (p !== undefined) setPort(p)
    showPanel('preview')
  }

  // Errors go back to the explorer's name box, which says what to change.
  async function create(kind: NewKind, path: string) {
    if (kind === 'folder') await api(`/api/agents/${agentId}/folders`, { method: 'POST', body: { path } })
    else await api(`/api/agents/${agentId}/file`, { method: 'PUT', body: { path, content: '', create: true } })
    await refreshTree()
    if (kind === 'file') {
      setBrowsing(false)
      files.open(path, false)
    }
  }

  // A running turn goes on without this page, and stays in the sidebar to come back to.
  const newChat = () => navigate(chatPath(agentId, null))

  const chatGone = useCallback(() => {
    setNotice('This chat does not exist. It may have been deleted. You are in a new chat.')
    navigate(chatPath(agentId, null), { replace: true })
  }, [agentId, navigate])

  function resize(e: PointerEvent<HTMLElement>) {
    const startX = e.clientX
    // From what is on screen, which a narrow window can hold below the stored width.
    const startWidth = clampWidth(width, space)
    const handle = e.currentTarget
    handle.setPointerCapture(e.pointerId)
    let last = startWidth
    const move = (ev: globalThis.PointerEvent) => setWidth((last = clampWidth(startWidth + startX - ev.clientX, space)))
    const up = () => {
      handle.removeEventListener('pointermove', move)
      handle.removeEventListener('pointerup', up)
      write(PANEL_WIDTH, String(last))
    }
    handle.addEventListener('pointermove', move)
    handle.addEventListener('pointerup', up)
  }

  function resizeByKey(e: KeyboardEvent<HTMLElement>) {
    const step = e.key === 'ArrowLeft' ? 32 : e.key === 'ArrowRight' ? -32 : 0
    if (!step) return
    e.preventDefault()
    const next = clampWidth(clampWidth(width, space) + step, space)
    setWidth(next)
    write(PANEL_WIDTH, String(next))
  }

  const chatsButton = openSidebar && (
    <IconButton aria-label="Chats" onClick={openSidebar} sx={{ width: 44, height: 44, flexShrink: 0 }}>
      <MenuIcon />
    </IconButton>
  )

  if (missing) {
    return (
      <>
        {chatsButton}
        <Box component="main" sx={{ maxWidth: 960, mx: 'auto', px: 2, py: 6 }}>
          <Typography component="h1" sx={{ fontSize: 20, fontWeight: 600 }}>This workspace does not exist or was deleted</Typography>
          <Typography color="textSecondary">
            <Link component={RouterLink} to="/">Start a new workspace</Link>
          </Typography>
        </Box>
      </>
    )
  }

  const ellipsis = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } as const
  const resizable = place === 'side' && (panel === 'files' || panel === 'preview')
  const beside = panel && place !== 'cover' ? panelWidth(panel, width, space) + (place === 'card' ? 12 : 0) : 0
  // The terminal belongs to what is being worked on: the open panel, or the chat when that is all there is.
  const underPanel = place === 'side' && panel !== 'overview'
  const covered = place === 'cover' || (!wideScreen && terminal)
  const choose = (action: () => void) => () => (menu?.focus(), action(), setMenu(null))

  return (
    <Box component="main" sx={{ height: '100%', display: 'flex', flexDirection: 'column', position: 'relative' }}>
      <Box component="header" inert={covered && !wideScreen} sx={{ display: 'flex', alignItems: 'center', gap: 1, pl: { xs: 0.5, md: 2 }, pr: 1, minHeight: { xs: 60, md: 52 }, borderBottom: 1, borderColor: 'divider' }}>
        {chatsButton}
        {renaming && live ? (
          <NameInput agent={live} onDone={(e) => (setRenaming(false), setError(e ?? ''))} sx={{ width: '100%', maxWidth: 420 }} />
        ) : (
          <Box sx={{ display: 'flex', flexDirection: { xs: 'column-reverse', md: 'row' }, alignItems: { xs: 'flex-start', md: 'center' }, minWidth: 0, fontSize: 14 }}>
            <ButtonBase
              onClick={() => setRenaming(true)}
              disabled={!live}
              title={live?.job || 'Rename the workspace'}
              aria-label={live ? `${live.name}, rename` : undefined}
              sx={{ maxWidth: { xs: '100%', md: 280 }, flexShrink: 0, px: 0.75, py: { xs: 0, md: 0.5 }, borderRadius: '6px', font: 'inherit', fontSize: { xs: 12.5, md: 14 }, color: 'text.secondary', '&:hover': { bgcolor: 'var(--raised)' } }}
            >
              <Box component="span" sx={ellipsis}>{live?.name ?? ''}</Box>
            </ButtonBase>
            <Box component="span" aria-hidden sx={{ color: 'text.secondary', px: 0.5, display: { xs: 'none', md: 'inline' } }}>/</Box>
            <Typography component="h1" title={title} sx={{ fontSize: { xs: 15, md: 14 }, fontWeight: { xs: 600, md: 500 }, px: 0.75, maxWidth: '100%', boxSizing: 'border-box', ...ellipsis }}>{title}</Typography>
          </Box>
        )}
        <IconButton aria-label="Chat and workspace options" aria-haspopup="menu" disabled={!live} onClick={(e) => setMenu(e.currentTarget)} sx={{ width: { xs: 44, md: 32 }, height: { xs: 44, md: 32 }, ml: { xs: 'auto', md: 0 }, flexShrink: 0 }}>
          <MoreHoriz sx={{ fontSize: 18 }} />
        </IconButton>
        {!wideScreen && (
          <IconButton id="open-workspace" aria-label={ports.fresh ? 'Workspace, new page running' : 'Workspace'} onClick={() => showPanel('overview')} sx={{ width: 44, height: 44, flexShrink: 0 }}>
            <DashboardOutlined />
            {ports.fresh && <Box component="span" sx={{ position: 'absolute', top: 8, right: 8, width: 7, height: 7, borderRadius: '50%', bgcolor: 'primary.main' }} />}
          </IconButton>
        )}
      </Box>
      {/* Focus goes back to the options button by hand, except on Rename: there it belongs to the
          name field, and the menu's own restore (fixed when it opens) would end the rename at once. */}
      <Menu anchorEl={menu} open={!!menu} onClose={() => (menu?.focus(), setMenu(null))} disableRestoreFocus>
        <MenuItem onClick={choose(newChat)}>New chat in this workspace</MenuItem>
        <MenuItem onClick={() => (setRenaming(true), setMenu(null))}>Rename workspace</MenuItem>
        <MenuItem onClick={choose(() => setDialog('purpose'))}>Name and purpose…</MenuItem>
        <Divider />
        <MenuItem disabled={!shown.id || chat?.running} onClick={choose(() => setDialog('deleteChat'))} sx={{ color: 'error.main' }}>Delete chat…</MenuItem>
        <MenuItem onClick={choose(() => setDialog('delete'))} sx={{ color: 'error.main' }}>Delete workspace…</MenuItem>
      </Menu>
      {mcpError && <Alert severity="error" onClose={() => setMcpError('')} sx={{ borderRadius: 0 }}>{mcpError}</Alert>}
      {error && <Alert severity="error" onClose={() => setError('')} sx={{ borderRadius: 0 }}>{error}</Alert>}
      {treeError && panel !== 'overview' && (
        <Alert severity="error" sx={{ borderRadius: 0 }} action={<Button size="small" onClick={refreshTree}>Retry</Button>}>The files did not load. {treeError}</Alert>
      )}
      {notice && <Alert severity="info" onClose={() => setNotice('')} sx={{ borderRadius: 0 }}>{notice}</Alert>}

      {/* The chat, the panel, the terminal and the rail only ever change place in this grid, never
          parent: moving the terminal's element would close its connection. */}
      <Box ref={grid} sx={{ flexGrow: 1, minHeight: 0, display: 'grid', gridTemplateColumns: `minmax(0, 1fr) ${beside}px ${wideScreen ? RAIL_WIDTH : 0}px`, gridTemplateRows: 'minmax(160px, 1fr) minmax(0, max-content)' }}>
        <Box inert={covered} sx={{ gridArea: `1 / 1 / ${underPanel ? 3 : 2} / 2`, minWidth: 0, minHeight: 0 }}>
          <Chat
            key={shown.key}
            agentId={agentId}
            agent={agent}
            onAgent={saved}
            chatId={shown.id}
            updatedAt={chat?.updated_at}
            initial={shown.key === 0 ? initial : undefined}
            onChatId={adopted}
            onMissing={chatGone}
            onTurnStart={turnStarted}
            onTurnDone={afterTurn}
            onTitle={titled}
            onLoaded={(title) => setLoaded({ id: shown.id, title })}
            onOpen={openFile}
            mcp={mcp.command}
          />
        </Box>

        <Box
          component="section"
          aria-label={panel ? PANEL_NAMES[panel] : undefined}
          inert={!wideScreen && terminal}
          onKeyDown={(e) => {
            if (e.key !== 'Escape' || e.defaultPrevented || place !== 'cover') return
            e.preventDefault()
            showPanel(null)
          }}
          sx={{
            display: panel ? 'flex' : 'none', flexDirection: 'column', minWidth: 0, minHeight: 0, bgcolor: 'background.paper',
            ...(place === 'card' && { gridArea: '1 / 2 / 2 / 3', alignSelf: 'start', maxHeight: 'calc(100% - 24px)', m: '12px 12px 12px 0', border: 1, borderColor: 'divider', borderRadius: '14px' }),
            ...(place === 'side' && { gridArea: '1 / 2 / 2 / 3', borderLeft: 1, borderColor: 'divider', position: 'relative' }),
            ...(place === 'cover' && (wideScreen ? { gridArea: '1 / 1 / 2 / 3', zIndex: 2 } : { position: 'absolute', inset: 0, zIndex: 3 })),
          }}
        >
          {resizable && (
            <Box
              role="separator"
              aria-orientation="vertical"
              aria-label="Resize the panel"
              aria-valuemin={MIN_WIDTH}
              aria-valuemax={maxWidth(space)}
              aria-valuenow={clampWidth(width, space)}
              tabIndex={0}
              onPointerDown={resize}
              onKeyDown={resizeByKey}
              sx={{ position: 'absolute', left: -4, top: 0, bottom: 0, width: 7, zIndex: 2, cursor: 'col-resize', touchAction: 'none', '&:hover, &:focus-visible': { bgcolor: 'primary.main', outline: 'none' } }}
            />
          )}
          {!wideScreen ? (
            <>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, minHeight: 60, px: 0.5 }}>
                <IconButton ref={back} aria-label="Back to the chat" onClick={() => showPanel(null)} sx={{ width: 44, height: 44 }}><ArrowBack /></IconButton>
                <Typography component="h2" sx={{ fontSize: 16, fontWeight: 600, ...ellipsis }}>{live?.name}</Typography>
              </Box>
              <Box role="group" aria-label="Panels" sx={{ display: 'flex', gap: 0.5, px: 1, pb: 1, borderBottom: 1, borderColor: 'divider' }}>
                {PANELS.map((p) => (
                  <ButtonBase key={p} aria-pressed={p === panel} aria-label={p === 'preview' && ports.fresh ? 'Preview, new page running' : undefined} onClick={() => p !== panel && showPanel(p)} sx={{ flex: 1, minHeight: 44, borderRadius: '8px', fontSize: 13.5, fontWeight: 500, ...(p === panel ? { bgcolor: 'var(--accentSoft)', color: 'primary.main' } : { color: 'text.secondary' }) }}>
                    {PANEL_NAMES[p]}
                    {p === 'preview' && ports.fresh && <Box component="span" sx={{ width: 7, height: 7, ml: 0.75, borderRadius: '50%', bgcolor: 'primary.main' }} />}
                  </ButtonBase>
                ))}
              </Box>
            </>
          ) : place !== 'card' && panel && (
            <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, minHeight: 44, pl: 2, pr: 1, borderBottom: 1, borderColor: 'divider', flexShrink: 0 }}>
              <Typography component="h2" sx={{ fontSize: 13.5, fontWeight: 600 }}>{PANEL_NAMES[panel]}</Typography>
              <Typography color="textSecondary" sx={{ fontSize: 12, flexGrow: 1 }}>{panel === 'files' && statuses.length > 0 && `${statuses.length} changed`}</Typography>
              <Tooltip title="Close">
                <IconButton size="small" aria-label={`Close ${PANEL_NAMES[panel]}`} onClick={() => showPanel(null)}><Close sx={{ fontSize: 18 }} /></IconButton>
              </Tooltip>
            </Box>
          )}
          {panel === 'overview' && (
            <Box sx={{ overflowY: 'auto', minHeight: 0 }}>
              <Overview
                agentId={agentId}
                chatId={shown.id}
                version={version}
                changed={tree ? statuses.length : null}
                filesError={treeError}
                onRetryFiles={refreshTree}
                storage={storage}
                mode={agent?.approval_mode}
                ports={ports}
                mcp={mcp}
                onFiles={() => showPanel('files')}
                onPreview={openPreview}
                onLearned={() => showPanel('learned')}
              />
              {!wideScreen && (
                <Box sx={{ px: 2, pb: 3 }}>
                  <Button variant="outlined" fullWidth startIcon={<TerminalIcon />} onClick={() => setTerminal(true)} sx={{ minHeight: 44 }}>Open the terminal</Button>
                </Box>
              )}
            </Box>
          )}
          {kept.includes('files') && (
            <Box sx={{ flexGrow: 1, minHeight: 0, display: panel === 'files' ? 'block' : 'none' }}>
              <FilesPanel
                agentId={agentId}
                tree={tree}
                letters={letters}
                storage={storage}
                files={files}
                onOpen={openFile}
                onRefresh={afterTurn}
                onCreate={create}
                view={!wideScreen ? (browsing || !files.active ? 'tree' : 'editor') : (place === 'cover' ? space - RAIL_WIDTH : clampWidth(width, space)) >= 560 ? 'row' : 'column'}
                onBrowse={() => setBrowsing(true)}
              />
            </Box>
          )}
          {kept.includes('preview') && (
            <Box sx={{ flexGrow: 1, minHeight: 0, display: panel === 'preview' ? 'block' : 'none' }}>
              <PreviewPanel agentId={agentId} ports={ports} port={port} onPort={setPort} />
            </Box>
          )}
          {panel === 'learned' && (
            <Box sx={{ flexGrow: 1, minHeight: 0 }}>
              <Learned agentId={agentId} version={version} onOpen={openFile} />
            </Box>
          )}
        </Box>

        <BottomPanel
          agentId={agentId}
          open={terminal}
          onClose={() => setTerminal(false)}
          full={!wideScreen}
          sx={wideScreen ? { gridArea: underPanel ? '2 / 2 / 3 / 3' : '2 / 1 / 3 / 3' } : { position: 'absolute', inset: 0, zIndex: 4 }}
          extra={[{ key: 'processes', label: 'Processes', body: <Processes agentId={agentId} ports={ports} onShow={(p) => (!wideScreen && setTerminal(false), openPreview(p))} /> }]}
        />
        {wideScreen && <Rail panel={panel} terminal={terminal} fresh={ports.fresh} onPanel={showPanel} onTerminal={() => setTerminal((t) => !t)} />}
      </Box>

      {dialog === 'purpose' && live && (
        <AgentDialog
          title="Name and purpose"
          submitLabel="Save"
          initial={{ name: live.name, job: live.job, approval_mode: agent?.approval_mode ?? 'ask' }}
          mcp={mcp}
          onClose={() => setDialog(null)}
          onSubmit={async (value) => {
            saved(await api<Agent>(`/api/agents/${agentId}`, { method: 'PATCH', body: value }))
            setDialog(null)
          }}
        />
      )}
      {dialog === 'delete' && live && <DeleteDialog agent={live} onClose={() => setDialog(null)} onDeleted={() => navigate('/')} />}
      {dialog === 'deleteChat' && shown.id && (
        <DeleteChat
          agentId={agentId}
          chat={{ id: shown.id, title: title || 'this chat' }}
          onClose={() => setDialog(null)}
          onDeleted={() => {
            setDialog(null)
            drop({ agent_id: agentId, id: shown.id! })
            navigate(chatPath(agentId, null), { replace: true })
          }}
        />
      )}
    </Box>
  )
}
