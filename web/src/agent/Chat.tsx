import AutoStories from '@mui/icons-material/AutoStories'
import { Alert, Box, Button, CircularProgress, Link, Typography } from '@mui/material'
import { keyframes } from '@mui/material/styles'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, errorText } from '../api/client'
import { streamTurn, type Changed, type HeldBack, type Remembered, type TurnEvent } from '../api/stream'
import type { Agent, Usage } from '../api/types'
import { compact, duration, money } from '../format'
import { MONO } from '../theme'
import type { Command } from '../composer/commands'
import { Composer, readDraft, writeDraft } from '../composer/Composer'
import { ChangedFiles } from './ChangedFiles'
import { Markdown } from './Markdown'
import { Steps, type DelegatePart, type Part, type ToolPart } from './Steps'
import { SettingsLabel } from '../composer/SettingsLabel'
import { useModelChoice } from './modelChoice'
import { useApprovalMode } from './workspaceCommands'
import { chatsUrl, chatUrl, INTERRUPTED, seconds, TRUNCATED, turnUrl, type ChatDetail, type StoredTurn } from './chats'

type Message =
  | { role: 'user'; text: string }
  | {
      role: 'agent'
      /** Its turn, once started: what a turn sends after its end can arrive when a newer message is on screen. */
      turn?: string
      parts: Part[]
      changed?: Changed
      usage?: Usage
      learned?: string[]
      remembered?: Remembered[]
      heldBack?: HeldBack[]
      seconds?: number
      error?: string
      stopped?: boolean
      truncated?: boolean
    }
type AgentMessage = Extract<Message, { role: 'agent' }>

// The plan shows what todo_write wrote, and checking on background tasks says nothing to the user.
const HIDDEN_TOOLS = new Set(['todo_write', 'strands_manage_background_task'])

const updateTool = (tools: ToolPart[], id: string, change: Partial<ToolPart>) => tools.map((t) => (t.id === id ? { ...t, ...change } : t))

/** Adds one stream event to the agent's message: text joins the text before it, each tool gets a
 *  row, a subagent replaces the row of the call that started it, and the plan is kept in one place. */

type LearnedItem = { key: string; label: string; path?: string }

/** The Learned line: skills the turn changed or was asked to keep, AGENTS.md when it was asked to
 * change it, and notes by title. Notes live with the server, not in the files, so they have no link. */
export function learnedItems(m: Message): LearnedItem[] {
  if (m.role !== 'agent') return []
  const remembered = m.remembered ?? []
  const skills = new Set([...(m.learned ?? []), ...remembered.filter((r) => r.kind === 'skill').map((r) => r.name)])
  return [
    ...[...skills].map((name) => ({ key: `skill:${name}`, label: name, path: `.agent/skills/${name}/SKILL.md` })),
    ...(remembered.some((r) => r.kind === 'agents_md') ? [{ key: 'agents_md', label: 'AGENTS.md', path: 'AGENTS.md' }] : []),
    ...remembered.filter((r) => r.kind === 'note').map((r) => ({ key: `note:${r.name}`, label: `note “${r.name}”` })),
  ]
}

export function apply(message: AgentMessage, event: TurnEvent): AgentMessage {
  const parts = [...message.parts]
  const last = parts.at(-1)
  const tools = (change: (p: ToolPart) => ToolPart, id: string) => parts.map((p) => (p.kind === 'tool' && p.id === id ? change(p) : p))
  const delegate = (id: string, change: (p: DelegatePart) => DelegatePart) => parts.map((p) => (p.kind === 'delegate' && p.id === id ? change(p) : p))
  switch (event.event) {
    case 'text':
      if (last?.kind === 'text') parts[parts.length - 1] = { ...last, text: last.text + event.data.text }
      else parts.push({ kind: 'text', text: event.data.text })
      return { ...message, parts }
    case 'tool':
      if (HIDDEN_TOOLS.has(event.data.name)) return message
      return { ...message, parts: [...parts, { kind: 'tool' as const, id: event.data.id, name: event.data.name }] }
    case 'skill':
      return { ...message, parts: tools((p) => ({ ...p, skill: event.data.name }), event.data.id) }
    case 'tool_detail':
      return { ...message, parts: tools((p) => ({ ...p, detail: event.data.detail }), event.data.id) }
    case 'tool_result':
      return { ...message, parts: tools((p) => ({ ...p, ok: event.data.ok }), event.data.id) }
    case 'todos': {
      const at = parts.findIndex((p) => p.kind === 'plan')
      if (at < 0) return { ...message, parts: [...parts, { kind: 'plan', items: event.data.items }] }
      parts[at] = { kind: 'plan', items: event.data.items }
      return { ...message, parts }
    }
    case 'delegate': {
      const block: DelegatePart = { kind: 'delegate', id: event.data.id, task: event.data.task, tools: [] }
      const at = parts.findIndex((p) => p.kind === 'tool' && p.id === event.data.id)
      if (at < 0) return { ...message, parts: [...parts, block] }
      parts[at] = block
      return { ...message, parts }
    }
    case 'delegate_tool': {
      const { delegate: id, ...tool } = event.data
      if (HIDDEN_TOOLS.has(tool.name)) return message
      return { ...message, parts: delegate(id, (p) => ({ ...p, tools: [...p.tools, { kind: 'tool', ...tool }] })) }
    }
    case 'delegate_tool_result':
      return { ...message, parts: delegate(event.data.delegate, (p) => ({ ...p, tools: updateTool(p.tools, event.data.id, { ok: event.data.ok }) })) }
    case 'delegate_done':
      return { ...message, parts: delegate(event.data.id, (p) => ({ ...p, ok: event.data.ok })) }
    case 'approval_needed':
      return { ...message, parts: [...parts, { kind: 'approval', ...event.data }] }
    case 'approval_done':
      return { ...message, parts: parts.map((p) => (p.kind === 'approval' && p.id === event.data.id ? { ...p, decision: event.data.decision } : p)) }
    case 'mcp_unavailable':
      return { ...message, parts: [...parts, { kind: 'unavailable', ...event.data, detail: event.data.detail ?? '' }] }
    case 'done':
      return { ...message, usage: event.data.usage, learned: event.data.learned, remembered: event.data.remembered, heldBack: event.data.held_back }
    case 'error':
      return { ...message, error: event.data.request_id ? `${event.data.message} (request ${event.data.request_id})` : event.data.message }
    case 'stopped':
      return { ...message, stopped: true }
    case 'changed':
      return { ...message, changed: event.data }
    case 'turn':
    case 'title':
      return message
  }
}

/** A stored chat as messages, rebuilt from each turn's events the same way they were shown live. */
export function fromTurns(turns: StoredTurn[]): Message[] {
  return turns.flatMap((turn): Message[] => {
    const agent = turn.events.reduce(apply, { role: 'agent', turn: turn.id, parts: [] } as AgentMessage)
    return [
      { role: 'user', text: turn.prompt },
      {
        ...agent,
        // The stored count is final: it adds the work the turn did after its reply was sent.
        usage: turn.usage ?? agent.usage,
        seconds: seconds(turn),
        truncated: turn.truncated || undefined,
        error: agent.error ?? (turn.status === 'interrupted' ? INTERRUPTED : undefined),
      },
    ]
  })
}

const pulse = keyframes`50% { opacity: .35 }`

/** How long the turn has run. Hidden from screen readers, which would read out every second. */
function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  return <span aria-hidden>{duration(Math.max(0, Math.round((now - since) / 1000)))}</span>
}

type Props = {
  agentId: string
  /** The workspace, once loaded: its approval mode backs `/approvals`. */
  agent: Agent | null
  onAgent: (agent: Agent) => void
  /** The chat to open, or null for a new one. */
  chatId: string | null
  /** When the chat was last used, as the sidebar knows it: it moves when another tab sends a message here. */
  updatedAt?: string
  /** A message to send as soon as the models are known, once: the one typed on the home page. */
  initial?: string
  /** A new chat got its id: its first turn has started. */
  onChatId: (id: string) => void
  /** This chat does not exist (deleted, or never written to). */
  onMissing: () => void
  onTurnStart: () => void
  onTurnDone: () => void
  onTitle: (name: string) => void
  /** A stored chat was read: its own title, which the list of recent chats may not have. */
  onLoaded: (title: string) => void
  /** `diff` when it is opened to see what changed. */
  onOpen: (path: string, diff?: boolean) => void
  /** `/mcp`, whose state the workspace shares with its Name and purpose dialog. */
  mcp?: Command
}

// Waits between attempts to follow a turn again after the connection drops: quick at first, then
// every 10 s for as long as the page stays open, since the turn runs on the server either way.
const RETRY_MS = [1000, 2000, 5000, 10000]

const wait = (ms: number, signal: AbortSignal) =>
  new Promise<void>((done) => {
    const timer = setTimeout(done, ms)
    signal.addEventListener('abort', () => (clearTimeout(timer), done()), { once: true })
  })

export function Chat({ agentId, agent, onAgent, chatId: openedId, updatedAt, initial, onChatId, onMissing, onTurnStart, onTurnDone, onTitle, onLoaded, onOpen, mcp }: Props) {
  const [messages, setMessages] = useState<Message[]>([])
  const [loading, setLoading] = useState<'loading' | string | null>(openedId ? 'loading' : null)
  const [more, setMore] = useState(false)
  const [loadingEarlier, setLoadingEarlier] = useState(false)
  const [running, setRunning] = useState(false)
  const runningNow = useRef(running)
  runningNow.current = running
  const [startedAt, setStartedAt] = useState(0)
  const [reconnecting, setReconnecting] = useState(false)
  const [notice, setNotice] = useState('')
  // Bumped to reopen the message box on a draft written for it.
  const [boxKey, setBoxKey] = useState(0)
  const models = useModelChoice()
  const approvals = useApprovalMode(agent, onAgent, setNotice)
  const commands = [...models.commands, approvals.command]
  const end = useRef<HTMLDivElement>(null)
  const sentInitial = useRef(false)
  const chatId = useRef(openedId)
  const turnId = useRef<string | null>(null)
  const firstTurnId = useRef<string | null>(null)
  // Aborted when the chat closes: only this page stops reading, the turn goes on.
  const alive = useRef(new AbortController())

  // A block body: scrollIntoView can return a promise, which React would take for a cleanup function.
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages])

  async function load(signal: AbortSignal) {
    if (!chatId.current) return
    setLoading('loading')
    try {
      const chat = await api<ChatDetail>(chatUrl(agentId, chatId.current), { signal })
      setMessages(fromTurns(chat.turns))
      onLoaded(chat.title)
      setMore(chat.more)
      firstTurnId.current = chat.turns[0]?.id ?? null
      setLoading(null)
      const last = chat.turns.at(-1)
      turnId.current = last?.id ?? null
      if (last?.status === 'running') {
        void follow(null, Date.parse(last.started_at))
      }
    } catch (e) {
      if (signal.aborted) return
      if (e instanceof ApiError && e.status === 404) onMissing()
      else setLoading(errorText(e))
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    alive.current = controller
    void load(controller.signal)
    return () => controller.abort()
    // Opened once per chat; the page gives each chat its own Chat.
  }, [])

  /** Adds the turns another tab started here since this one last looked, and follows one still running. */
  async function catchUp(signal: AbortSignal) {
    try {
      const chat = await api<ChatDetail>(chatUrl(agentId, chatId.current!), { signal })
      const last = chat.turns.at(-1)
      // This tab may have started a turn while it asked: that one is on screen already.
      if (!last || last.id === turnId.current || runningNow.current) return
      const known = chat.turns.findIndex((t) => t.id === turnId.current)
      const missed = fromTurns(chat.turns.slice(known + 1))
      if (known < 0) {
        setMore(chat.more)
        firstTurnId.current = chat.turns[0].id
      }
      setMessages((all) => (known < 0 ? missed : [...all, ...missed]))
      turnId.current = last.id
      if (last.status === 'running') void follow(null, Date.parse(last.started_at))
      else onTurnDone()
    } catch (e) {
      if (!signal.aborted) setNotice(`Newer messages in this chat did not load. ${errorText(e)}`)
    }
  }

  const lastUsed = useRef(updatedAt)
  useEffect(() => {
    const before = lastUsed.current
    lastUsed.current = updatedAt
    // A turn of this tab moves it too, and is being followed here already.
    if (before && updatedAt && before !== updatedAt && !running && !loading && chatId.current) void catchUp(alive.current.signal)
  }, [updatedAt])

  async function earlier() {
    if (!chatId.current || !firstTurnId.current) return
    setLoadingEarlier(true)
    try {
      const chat = await api<ChatDetail>(`${chatUrl(agentId, chatId.current)}?before=${firstTurnId.current}`)
      setMessages((all) => [...fromTurns(chat.turns), ...all])
      setMore(chat.more)
      firstTurnId.current = chat.turns[0]?.id ?? firstTurnId.current
    } catch (e) {
      setNotice(errorText(e))
    } finally {
      setLoadingEarlier(false)
    }
  }

  /** Reads a turn to its end: `first` is the stream that started it, or null to follow one already
   *  running. A dropped connection is followed again, and the turn's replay rebuilds the message,
   *  so nothing shown is lost or doubled. `started` hears whether a new turn began at all. */
  async function follow(first: AsyncGenerator<TurnEvent> | null, startedAt: number, started?: (ok: boolean) => void) {
    const signal = alive.current.signal
    let begun = !started
    let ended = false
    let attempt = 0
    // Null until a new turn has started: its message is then the last one, and has no turn yet.
    let mine = first ? null : turnId.current
    const update = (change: (m: AgentMessage) => AgentMessage) => {
      const id = mine
      setMessages((all) => all.map((m, i) => (m.role === 'agent' && (id ? m.turn === id : i === all.length - 1) ? change(m) : m)))
    }
    setStartedAt(startedAt)
    setRunning(true)
    const finish = () => {
      if (ended) return
      ended = true
      update((m) => ({ ...m, seconds: m.seconds ?? Math.round((Date.now() - startedAt) / 1000) }))
      setRunning(false)
      setReconnecting(false)
      // The agent may have changed files, so the explorer and open files catch up.
      onTurnDone()
    }
    for (;;) {
      try {
        const events = first ?? streamTurn(`${turnUrl(agentId, chatId.current!, turnId.current!)}/events`, undefined, signal)
        first = null
        for await (const event of events) {
          if (event.event === 'turn') {
            const id = event.data.id
            turnId.current = id
            // A rejoin replays the turn from its start, so the message is rebuilt from nothing.
            if (begun) update(() => ({ role: 'agent', turn: id, parts: [] }))
            else {
              begun = true
              setMessages((all) => all.map((m, i) => (i === all.length - 1 && m.role === 'agent' ? { ...m, turn: id } : m)))
              mine = id
              started!(true)
              onTurnStart()
              if (chatId.current && !openedId) onChatId(chatId.current)
            }
            attempt = 0
            setReconnecting(false)
          } else if (event.event === 'title') onTitle(event.data.name)
          else update((m) => apply(m, event))
          if (event.event === 'done' || event.event === 'error' || event.event === 'stopped') finish()
        }
        if (ended || signal.aborted) return
        // Closed with no ending: either the turn ended without one (the server restarted) or a
        // proxy cut a long stream. The stored chat says which.
        const chat = await api<ChatDetail>(chatUrl(agentId, chatId.current!), { signal })
        const turn = chat.turns.find((t) => t.id === turnId.current)
        if (turn?.status !== 'running') {
          update((m) => ({ ...m, error: m.error ?? (turn?.status === 'interrupted' || !turn ? INTERRUPTED : undefined), stopped: m.stopped || turn?.status === 'stopped' }))
          finish()
          return
        }
      } catch (e) {
        if (signal.aborted) {
          if (!begun) started!(false)
          return
        }
        if (!begun) {
          // Nothing ran: the message goes back in the box, and only the reason stays here.
          setMessages((all) => all.slice(0, -2))
          setRunning(false)
          setNotice(errorText(e))
          started!(false)
          // Another tab is running a turn here: show it, so this tab follows it too.
          if (e instanceof ApiError && e.code === 'chat_busy') void load(signal)
          return
        }
        if (e instanceof ApiError && e.status === 404) {
          update((m) => ({ ...m, error: 'This chat was deleted while the turn ran.' }))
          finish()
          return
        }
        // Only what comes after the reply was lost, and that is stored with the turn.
        if (ended) return
        setReconnecting(true)
      }
      await wait(RETRY_MS[Math.min(attempt++, RETRY_MS.length - 1)], signal)
      if (signal.aborted) return
    }
  }

  /** Resolves once the turn has started (true), or with false when it never did, so the message
   *  box gets the text back. The turn itself runs on after that. */
  async function send(prompt: string): Promise<boolean> {
    setNotice('')
    if (running) return false
    if (!models.choice) {
      setNotice('Choose a model with /model first.')
      return false
    }
    const choice = models.choice
    const signal = alive.current.signal
    setMessages((all) => [...all, { role: 'user', text: prompt }, { role: 'agent', parts: [] }])
    try {
      // Only an id: the chat is stored by the turn, so an unsent chat leaves nothing behind.
      chatId.current ??= (await api<{ id: string }>(chatsUrl(agentId), { method: 'POST', signal })).id
    } catch (e) {
      setMessages((all) => all.slice(0, -2))
      if (!signal.aborted) setNotice(errorText(e))
      return false
    }
    const body = { prompt, credential_id: choice.credentialId, model: choice.model, effort: models.effort }
    const stream = streamTurn(`${chatUrl(agentId, chatId.current)}/turns`, body, signal)
    return new Promise((started) => void follow(stream, Date.now(), started))
  }

  async function stop() {
    if (!chatId.current || !turnId.current) return
    try {
      // The turn's stream then ends with stopped, in this tab and any other following it.
      await api(`${turnUrl(agentId, chatId.current, turnId.current)}/stop`, { method: 'POST' })
    } catch (e) {
      setNotice(errorText(e))
    }
  }

  // The message typed on the home page, sent once the keys are known. A refused one goes in the box.
  useEffect(() => {
    if (!initial || sentInitial.current || models.keys === null) return
    sentInitial.current = true
    send(initial).then((ok) => {
      if (ok) return
      // In a workspace that was already there, a new chat may have had unsent text of its own.
      writeDraft(agentId, [initial, readDraft(agentId)].filter(Boolean).join('\n\n'))
      setBoxKey((k) => k + 1)
    })
    // send reads the latest state when called; this runs once, when the keys arrive.
  }, [initial, models.keys])

  return (
    <Box component="section" aria-label="Chat" sx={{ display: 'flex', flexDirection: 'column', minHeight: 0, height: '100%' }}>
      <Box sx={{ flexGrow: 1, minHeight: 0, overflowY: 'auto' }}>
        <Box sx={{ maxWidth: 760, mx: 'auto', p: 2, display: 'flex', flexDirection: 'column', gap: 2, fontSize: 14, lineHeight: 1.55, minHeight: '100%' }}>
          {loading === 'loading' ? (
            <Box role="status" aria-label="Loading the chat" sx={{ m: 'auto' }}>
              <CircularProgress size={20} />
            </Box>
          ) : loading ? (
            <Alert severity="error" sx={{ m: 'auto' }} action={<Button size="small" onClick={() => void load(alive.current.signal)}>Retry</Button>}>
              The chat could not be loaded. {loading}
            </Alert>
          ) : (
            messages.length === 0 && (
              <Typography color="textSecondary" sx={{ m: 'auto', textAlign: 'center', maxWidth: 360 }}>
                Give the agent a task and correct it where needed. What it learns stays with this workspace.
              </Typography>
            )
          )}
          {more && !loading && (
            <Button size="small" onClick={earlier} disabled={loadingEarlier} sx={{ alignSelf: 'center' }}>
              {loadingEarlier ? 'Loading…' : 'Show earlier messages'}
            </Button>
          )}
          {messages.map((m, i) =>
            m.role === 'user' ? (
              <Box key={i} sx={{ alignSelf: 'flex-end', maxWidth: '85%', px: 1.75, py: 1.25, borderRadius: '12px 12px 4px 12px', bgcolor: 'var(--raised)', overflowWrap: 'anywhere' }}>
                <Markdown text={m.text} />
              </Box>
            ) : (
              <Box key={i} sx={{ display: 'flex', flexDirection: 'column', gap: 1 }}>
                <Steps agentId={agentId} parts={m.parts} live={i === messages.length - 1 && running} seconds={m.seconds} />
                {m.changed && <ChangedFiles changed={m.changed} onOpen={(path) => onOpen(path, true)} />}
                {learnedItems(m).length > 0 && (
                  <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 0.75, px: 1.25, py: 0.75, borderRadius: '8px', bgcolor: 'var(--accentSoft)', fontSize: 12 }}>
                    <AutoStories sx={{ fontSize: 14, color: 'primary.main' }} />
                    <span>Learned:</span>
                    {learnedItems(m).map((item) =>
                      item.path ? (
                        <Link key={item.key} component="button" type="button" onClick={() => onOpen(item.path!)} sx={{ fontFamily: MONO, fontSize: 12 }}>
                          {item.label}
                        </Link>
                      ) : (
                        <span key={item.key}>{item.label}</span>
                      ),
                    )}
                  </Box>
                )}
                {m.heldBack?.map((h) => (
                  <Typography key={h.path} role="note" color="textSecondary" sx={{ fontSize: 12 }}>
                    {h.restored
                      ? `Put back ${h.path}: the agent changed it without being asked. Its version is kept with this turn.`
                      : `The agent changed ${h.path} without being asked, and Echo could not put it back. Check the file before the next turn.`}
                  </Typography>
                ))}
                {i === messages.length - 1 && running && (
                  <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, fontSize: 12.5, color: 'text.secondary' }}>
                    <Box component="span" aria-hidden sx={{ width: 7, height: 7, flexShrink: 0, borderRadius: '50%', bgcolor: reconnecting || m.parts.some((p) => p.kind === 'approval' && !p.decision) ? 'warning.main' : 'primary.main', animation: `${pulse} 1.6s ease-in-out infinite`, '@media (prefers-reduced-motion: reduce)': { animation: 'none' } }} />
                    <span role="status">{reconnecting
                      ? 'Connection lost. Reconnecting… The agent keeps working meanwhile.'
                      : m.parts.some((p) => p.kind === 'approval' && !p.decision)
                        ? 'Waiting for your approval…'
                        : 'Working…'}</span>
                    <Elapsed since={startedAt} />
                  </Box>
                )}
                {m.truncated && <Typography color="textSecondary" sx={{ fontSize: 12 }}>{TRUNCATED}</Typography>}
                {m.error && <Alert severity="error" sx={{ fontSize: 13 }}>{m.error}</Alert>}
                {m.stopped && (
                  <Typography color="textSecondary" sx={{ fontSize: 12 }}>
                    Stopped. What the agent already changed stays in its files.
                  </Typography>
                )}
                {(m.usage || m.seconds !== undefined) && !(i === messages.length - 1 && running) && (
                  <Typography color="textSecondary" sx={{ fontSize: 12 }}>
                    {m.usage && `${compact(m.usage.inputTokens + m.usage.cacheReadInputTokens + m.usage.cacheWriteInputTokens)} in · ${compact(m.usage.outputTokens)} out · `}
                    {m.usage?.costMicros != null && !m.usage.unpriced && `${money(m.usage.costMicros)} · `}
                    {m.seconds !== undefined && duration(m.seconds)}
                  </Typography>
                )}
              </Box>
            ),
          )}
          <div ref={end} />
        </Box>
      </Box>

      <Box sx={{ maxWidth: 760, width: '100%', mx: 'auto', px: 2, pb: 2, pt: 1, display: 'flex', flexDirection: 'column', gap: 1 }}>
        {notice && <Alert severity="error" onClose={() => setNotice('')}>{notice}</Alert>}
        <Composer
          key={boxKey}
          draftKey={openedId ? `${agentId}/${openedId}` : agentId}
          autoFocus={!initial}
          busy={running}
          disabled={models.keys?.length === 0}
          onSend={send}
          onStop={stop}
          placeholder="Give the agent a task, or type / for commands"
          commands={mcp ? [...commands, mcp] : commands}
          footer={<SettingsLabel state={{ ...models, commands }} yolo={approvals.mode === 'yolo'} />}
        />
      </Box>
    </Box>
  )
}
