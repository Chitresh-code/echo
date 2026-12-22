import AccountTree from '@mui/icons-material/AccountTree'
import AutoStories from '@mui/icons-material/AutoStories'
import CheckCircleOutline from '@mui/icons-material/CheckCircleOutlineOutlined'
import ChevronRight from '@mui/icons-material/ChevronRight'
import ErrorOutlined from '@mui/icons-material/ErrorOutlined'
import ExpandMore from '@mui/icons-material/ExpandMore'
import RadioButtonUnchecked from '@mui/icons-material/RadioButtonUnchecked'
import Terminal from '@mui/icons-material/Terminal'
import { Box, ButtonBase, CircularProgress, Link } from '@mui/material'
import { useState } from 'react'
import { Link as RouterLink } from 'react-router'
import type { PlanItem } from '../api/stream'
import { duration } from '../format'
import { MONO } from '../theme'
import { ApprovalCard, type ApprovalPart } from './ApprovalCard'
import { Markdown } from './Markdown'

// ok is missing until the call's result arrives.
export type ToolPart = { kind: 'tool'; id: string; name: string; skill?: string; detail?: string; ok?: boolean }
// A subagent, in place of the subagent call that started it.
export type DelegatePart = { kind: 'delegate'; id: string; task: string; tools: ToolPart[]; ok?: boolean }
// An MCP server the turn could not use: the reason the agent was given, and for the user only, what the server said.
type UnavailablePart = { kind: 'unavailable'; server: string; reason: string; detail: string }
export type Part = { kind: 'text'; text: string } | ToolPart | DelegatePart | { kind: 'plan'; items: PlanItem[] } | ApprovalPart | UnavailablePart

const rowSx = { display: 'flex', alignItems: 'center', gap: 1, px: 1.25, py: 0.75, border: 1, borderColor: 'divider', borderRadius: '8px', bgcolor: 'background.default', fontSize: 12, minWidth: 0 } as const
const ellipsis = { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0 } as const

function ToolRow({ tool }: { tool: ToolPart }) {
  const failed = tool.ok === false
  return (
    <Box sx={{ ...rowSx, ...(failed && { borderColor: 'error.main' }) }}>
      {failed ? (
        <ErrorOutlined aria-label="Failed" sx={{ fontSize: 14, color: 'error.main' }} />
      ) : tool.skill !== undefined ? (
        <AutoStories sx={{ fontSize: 14, color: 'primary.main' }} />
      ) : (
        <Terminal sx={{ fontSize: 14, color: 'text.secondary' }} />
      )}
      <Box component="span" sx={{ fontFamily: MONO, color: 'text.secondary', fontWeight: 600, flexShrink: 0 }}>{tool.name}</Box>
      {tool.skill ? (
        <Box component="span" sx={{ color: 'text.secondary', ...ellipsis }}>used {tool.skill}</Box>
      ) : (
        tool.detail && <Box component="span" title={tool.detail} sx={{ fontFamily: MONO, color: 'text.secondary', ...ellipsis }}>{tool.detail}</Box>
      )}
    </Box>
  )
}

function DelegateBlock({ part, running }: { part: DelegatePart; running: boolean }) {
  const [open, setOpen] = useState(true)
  const status =
    part.ok === true ? (
      <CheckCircleOutline aria-label="Finished" sx={{ fontSize: 14, color: 'success.main' }} />
    ) : part.ok === false ? (
      <ErrorOutlined aria-label="Failed" sx={{ fontSize: 14, color: 'error.main' }} />
    ) : running ? (
      <CircularProgress aria-label="Running" size={12} />
    ) : null
  return (
    <Box sx={{ border: 1, borderColor: part.ok === false ? 'error.main' : 'divider', borderRadius: '8px', fontSize: 12 }}>
      <ButtonBase onClick={() => setOpen(!open)} aria-expanded={open} sx={{ display: 'flex', alignItems: 'center', gap: 1, width: '100%', px: 1.25, py: 0.75, justifyContent: 'flex-start', textAlign: 'left', borderRadius: '8px' }}>
        {open ? <ExpandMore sx={{ fontSize: 16 }} /> : <ChevronRight sx={{ fontSize: 16 }} />}
        <AccountTree sx={{ fontSize: 14, color: 'primary.main' }} />
        <Box component="span" sx={{ fontWeight: 600, flexShrink: 0 }}>Subagent</Box>
        <Box component="span" title={part.task} sx={{ color: 'text.secondary', flexGrow: 1, ...ellipsis }}>{part.task}</Box>
        {status}
      </ButtonBase>
      {open && part.tools.length > 0 && (
        <Box sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, pl: 3.5, pr: 1.25, pb: 1 }}>
          {part.tools.map((t) => (
            <ToolRow key={t.id} tool={t} />
          ))}
        </Box>
      )}
    </Box>
  )
}

/** A server the agent went without this turn, and why; the server's own output folds out when it left some. */
function Unavailable({ part }: { part: UnavailablePart }) {
  return (
    <Box sx={{ px: 1.25, py: 0.75, borderRadius: '8px', border: 1, borderColor: 'divider', fontSize: 13 }}>
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }}>
        <ErrorOutlined sx={{ fontSize: 15, color: 'warning.main' }} />
        <span>
          <Box component="span" sx={{ fontFamily: MONO, fontSize: 12 }}>{part.server}</Box> was not available: {part.reason}. <Link component={RouterLink} to="/mcp">Open Connectors</Link>
        </span>
      </Box>
      {part.detail && (
        <Box component="details" sx={{ mt: 0.5, '& summary': { cursor: 'pointer', color: 'text.secondary', fontSize: 12 } }}>
          <summary>What the server said</summary>
          <Box component="pre" sx={{ m: 0, mt: 0.5, p: 1, borderRadius: '6px', bgcolor: 'var(--raised)', fontFamily: MONO, fontSize: 12, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 200, overflowY: 'auto' }}>
            {part.detail}
          </Box>
        </Box>
      )}
    </Box>
  )
}

function Plan({ items }: { items: PlanItem[] }) {
  return (
    <Box component="ul" aria-label="Plan" sx={{ m: 0, px: 1.25, py: 1, listStyle: 'none', border: 1, borderColor: 'divider', borderRadius: '8px', fontSize: 13, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      {items.map((item, i) => (
        <Box component="li" key={i} sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
          {item.status === 'completed' ? (
            <CheckCircleOutline aria-label="Done" sx={{ fontSize: 16, mt: '2px', color: 'success.main' }} />
          ) : item.status === 'in_progress' ? (
            <ChevronRight aria-label="In progress" sx={{ fontSize: 16, mt: '2px', color: 'primary.main' }} />
          ) : (
            <RadioButtonUnchecked aria-label="To do" sx={{ fontSize: 16, mt: '2px', color: 'text.secondary' }} />
          )}
          <Box component="span" sx={{ color: item.status === 'completed' ? 'text.secondary' : 'text.primary', fontWeight: item.status === 'in_progress' ? 600 : 400 }}>{item.text}</Box>
        </Box>
      ))}
    </Box>
  )
}

/** Whether a finished turn folds this away: the work itself, but nothing the agent wrote and nothing
 *  that did not happen because of an answer or a missing server. */
export const folds = (p: Part) =>
  p.kind === 'tool' || p.kind === 'delegate' || p.kind === 'plan' || (p.kind === 'approval' && (p.decision === 'allow' || p.decision === 'always'))

/** "Worked for 1 min 12 s, 6 steps, 1 failed": what the folded part of a finished turn was. */
export function summary(parts: Part[], seconds?: number): string {
  const steps = parts.filter((p) => p.kind === 'tool' || p.kind === 'delegate')
  const failed = steps.filter((p) => p.ok === false).length
  return [
    seconds === undefined ? 'Worked' : `Worked for ${duration(seconds)}`,
    steps.length > 0 && `${steps.length} step${steps.length === 1 ? '' : 's'}`,
    failed > 0 && `${failed} failed`,
  ].filter(Boolean).join(', ')
}

/** What the agent did and wrote, in order. While the turn runs every step shows; after it, the
 *  steps fold into one line that opens them again in their places. */
export function Steps({ agentId, parts, live, seconds }: { agentId: string; parts: Part[]; live: boolean; seconds?: number }) {
  const [open, setOpen] = useState(false)
  const folded = !live && !open
  return (
    <>
      {!live && parts.some(folds) && (
        <ButtonBase onClick={() => setOpen(!open)} aria-expanded={open} sx={{ alignSelf: 'flex-start', gap: 0.5, minHeight: { xs: 44, md: 28 }, pr: 1, borderRadius: '6px', fontSize: 13, color: 'text.secondary', '&:hover': { color: 'text.primary' } }}>
          {open ? <ExpandMore sx={{ fontSize: 16 }} /> : <ChevronRight sx={{ fontSize: 16 }} />}
          {summary(parts, seconds)}
        </ButtonBase>
      )}
      {parts.map((p, j) =>
        folded && folds(p) ? null : p.kind === 'text' ? (
          <Markdown key={j} text={p.text} />
        ) : p.kind === 'tool' ? (
          <ToolRow key={p.id} tool={p} />
        ) : p.kind === 'approval' ? (
          <ApprovalCard key={p.id} agentId={agentId} part={p} live={live} />
        ) : p.kind === 'unavailable' ? (
          <Unavailable key={`mcp-${p.server}`} part={p} />
        ) : p.kind === 'delegate' ? (
          <DelegateBlock key={p.id} part={p} running={live} />
        ) : (
          <Plan key="plan" items={p.items} />
        ),
      )}
    </>
  )
}
