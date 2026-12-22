import ChevronRight from '@mui/icons-material/ChevronRight'
import { Alert, Box, Button, ButtonBase, Divider, Link, Skeleton, Switch, Typography } from '@mui/material'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Link as RouterLink } from 'react-router'
import { api, errorText } from '../api/client'
import type { ApprovalMode, Note, Skills, Storage, UsageReport } from '../api/types'
import { bytes, compact, money, storageLevel } from '../format'
import { MONO } from '../theme'
import { chatUrl } from './chats'
import type { Ports } from './ports'
import { NOT_READY, type McpServers } from './workspaceCommands'

type Props = {
  agentId: string
  chatId: string | null
  /** Bumped after every turn, which may have changed any of this. */
  version: number
  /** Files that differ from the last commit; null until they are read. */
  changed: number | null
  filesError: string
  onRetryFiles: () => void
  storage: Storage | null
  mode: ApprovalMode | undefined
  ports: Ports
  mcp: McpServers
  onFiles: () => void
  onPreview: (port?: number) => void
  onLearned: () => void
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

/** Reads something again when `version` changes, keeping the last answer on screen meanwhile. */
function useLoaded<T>(read: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [again, setAgain] = useState(0)
  useEffect(() => {
    let gone = false
    setError('')
    read().then((d) => !gone && setData(d), (e) => !gone && setError(errorText(e)))
    return () => {
      gone = true
    }
  }, [...deps, again])
  return { data, error, retry: useCallback(() => setAgain((n) => n + 1), []) }
}

function Section({ title, error, onRetry, children }: { title: string; error?: string; onRetry?: () => void; children: ReactNode }) {
  return (
    <Box component="section" aria-label={title}>
      <Typography component="h3" sx={{ fontSize: 13, fontWeight: 600, mb: 0.5 }}>{title}</Typography>
      {error ? (
        <Box role="alert" sx={{ fontSize: 13, color: 'text.secondary' }}>
          This did not load. {error}
          <Button size="small" onClick={onRetry} sx={{ display: 'block', mt: 0.5, minHeight: 32 }}>Retry</Button>
        </Box>
      ) : children}
    </Box>
  )
}

const rowSx = { display: 'flex', alignItems: 'center', gap: 1, minHeight: { xs: 36, md: 26 }, fontSize: 13 } as const

function Row({ name, children }: { name: string; children: ReactNode }) {
  return (
    <Box sx={rowSx}>
      <Box component="span" sx={{ flexGrow: 1, color: 'text.secondary' }}>{name}</Box>
      <span>{children}</span>
    </Box>
  )
}

const Waiting = () => <Skeleton width={56} aria-label="Loading" />
const LEVEL = { ok: undefined, warning: 'warning.main', error: 'error.main' } as const

/** This chat and its workspace at a glance. Each section loads and fails on its own. */
export function Overview({ agentId, chatId, version, changed, filesError, onRetryFiles, storage, mode, ports, mcp, onFiles, onPreview, onLearned }: Props) {
  const usage = useLoaded(async () => (chatId ? await api<UsageReport['totals']>(`${chatUrl(agentId, chatId)}/usage`) : null), [agentId, chatId, version])
  const learned = useLoaded(
    () => Promise.all([api<Skills>(`/api/agents/${agentId}/skills`), api<Note[]>(`/api/agents/${agentId}/notes`)]).then(([s, n]) => ({ skills: s.skills.length, notes: n.length })),
    [agentId, version],
  )
  const [refused, setRefused] = useState('')

  const used = usage.data
  const running = ports.data?.processes.filter((p) => p.status === 'running') ?? []
  const listening = ports.data?.ports ?? []

  function flip(id: string, on: boolean) {
    setRefused('')
    mcp.save(on ? [...mcp.chosen, id] : mcp.chosen.filter((s) => s !== id)).catch((e) => setRefused(errorText(e)))
  }

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, px: 2, py: 1.75 }}>
      {(usage.error || !!used?.turns) && (
        <>
          <Section title="This chat" error={usage.error} onRetry={usage.retry}>
            {used && (
              <>
                <Row name="Tokens">{compact(used.input_tokens + used.cache_read_tokens + used.cache_write_tokens)} in · {compact(used.output_tokens)} out</Row>
                {/* A model with no known price has no cost to show, and one used among others makes the sum a minimum. */}
                {(used.cost_micros > 0 || !used.unpriced_tokens) && <Row name="Cost">{used.unpriced_tokens ? 'at least ' : ''}{money(used.cost_micros)}</Row>}
              </>
            )}
          </Section>
          <Divider />
        </>
      )}

      <Section title="Workspace" error={filesError} onRetry={onRetryFiles}>
        <Row name="Changed files">
          {changed === null ? <Waiting /> : changed === 0 ? 'None' : <Link component="button" type="button" onClick={onFiles} sx={{ fontSize: 13 }}>{changed}</Link>}
        </Row>
        {storage && (
          <Row name="Storage">
            <Box component="span" sx={{ color: LEVEL[storageLevel(storage.used_bytes, storage.limit_bytes)] }}>{bytes(storage.used_bytes)} of {bytes(storage.limit_bytes)}</Box>
          </Row>
        )}
        <Row name="Tools">{mode === undefined ? <Waiting /> : mode === 'ask' ? 'Ask first' : 'Run without asking'}</Row>
      </Section>
      <Divider />

      <Section title="Running" error={ports.data ? '' : ports.error} onRetry={ports.load}>
        {!ports.data ? <Waiting /> : running.length === 0 && listening.length === 0 ? (
          <Typography color="textSecondary" sx={{ fontSize: 13 }}>Nothing is running.</Typography>
        ) : (
          <>
            {running.map((p) => (
              <Box key={p.name} sx={rowSx}>
                <Box component="span" aria-hidden sx={{ width: 7, height: 7, flexShrink: 0, borderRadius: '50%', bgcolor: 'success.main' }} />
                <Box component="span" title={p.command} sx={{ fontFamily: MONO, fontSize: 12.5, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.command}</Box>
              </Box>
            ))}
            {listening.map((p) => (
              <Box key={p} sx={rowSx}>
                <Box component="span" sx={{ flexGrow: 1, color: 'text.secondary' }}>Port {p}</Box>
                <Button size="small" aria-label={`Open preview of port ${p}`} onClick={() => onPreview(p)} sx={{ minHeight: 28, py: 0 }}>Open preview</Button>
              </Box>
            ))}
          </>
        )}
      </Section>
      <Divider />

      <Section title="Connectors" error={mcp.loadError} onRetry={mcp.load}>
        {mcp.servers === null ? <Waiting /> : mcp.servers.length === 0 ? (
          <Typography color="textSecondary" sx={{ fontSize: 13 }}>You have none yet. <Link component={RouterLink} to="/mcp">Add one in Connectors</Link>.</Typography>
        ) : (
          mcp.servers.map((s) => (
            <Box key={s.id} sx={{ ...rowSx, minHeight: { xs: 44, md: 32 } }}>
              <Box sx={{ flexGrow: 1, minWidth: 0 }}>
                <Box sx={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.name}</Box>
                {NOT_READY[s.status] && <Link component={RouterLink} to="/mcp" sx={{ fontSize: 12, color: 'warning.main' }}>{NOT_READY[s.status]}</Link>}
              </Box>
              <Switch size="small" checked={mcp.chosen.includes(s.id)} onChange={(e) => flip(s.id, e.target.checked)} slotProps={{ input: { 'aria-label': s.name } }} />
            </Box>
          ))
        )}
        {refused && <Alert severity="error" onClose={() => setRefused('')} sx={{ mt: 1, fontSize: 13 }}>Connectors were not changed. {refused}</Alert>}
      </Section>
      <Divider />

      {learned.error ? (
        <Section title="Learned" error={learned.error} onRetry={learned.retry}>{null}</Section>
      ) : (
        <ButtonBase onClick={onLearned} sx={{ display: 'flex', gap: 1, minHeight: { xs: 44, md: 36 }, mx: -1, px: 1, borderRadius: '8px', fontSize: 13, textAlign: 'left', '&:hover': { bgcolor: 'var(--raised)' } }}>
          <Box component="span" sx={{ flexGrow: 1, fontWeight: 600 }}>Learned</Box>
          <Box component="span" sx={{ color: 'text.secondary' }}>
            {learned.data ? `${plural(learned.data.skills, 'skill')} · ${plural(learned.data.notes, 'note')}` : <Waiting />}
          </Box>
          <ChevronRight sx={{ fontSize: 16, color: 'text.secondary' }} />
        </ButtonBase>
      )}
    </Box>
  )
}
