import { Alert, Box, Button, ButtonBase, CircularProgress, Typography } from '@mui/material'
import { useEffect, useState } from 'react'
import { MONO } from '../theme'
import type { Ports } from './ports'
import { PreviewFrame } from './PreviewFrame'

type Props = {
  agentId: string
  ports: Ports
  /** The port on screen, or null until there is one. */
  port: number | null
  onPort: (port: number) => void
}

/** The pages the agent's servers show, one tab per port. */
export function PreviewPanel({ agentId, ports, port, onPort }: Props) {
  const listening = ports.data?.ports ?? []
  // A server that stops keeps its tab while its page is the one on screen.
  const tabs = port === null || listening.includes(port) ? listening : [...listening, port].sort((a, b) => a - b)
  // Each page loads when first looked at, and then stays loaded behind the others.
  const [opened, setOpened] = useState<number[]>([])

  useEffect(() => {
    if (port === null) {
      if (listening.length) onPort(listening[0])
    } else setOpened((all) => (all.includes(port) ? all : [...all, port]))
  }, [port, listening[0], onPort])

  if (!tabs.length) {
    return (
      <Box sx={{ p: 2 }}>
        {ports.error ? (
          <Alert severity="error" action={<Button size="small" onClick={ports.load}>Retry</Button>}>Could not look for running pages. {ports.error}</Alert>
        ) : ports.data ? (
          <Typography color="textSecondary" sx={{ fontSize: 13.5 }}>Nothing is running yet. Ask the agent to start your app, or start it in the terminal.</Typography>
        ) : (
          <CircularProgress size={20} aria-label="Looking for running pages" />
        )}
      </Box>
    )
  }
  return (
    <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      <Box role="tablist" aria-label="Running pages" sx={{ display: 'flex', overflowX: 'auto', flexShrink: 0, borderBottom: 1, borderColor: 'divider' }}>
        {tabs.map((p) => (
          <ButtonBase
            key={p}
            role="tab"
            aria-selected={p === port}
            onClick={() => onPort(p)}
            sx={{ gap: 1, px: 1.5, minHeight: 36, flexShrink: 0, fontFamily: MONO, fontSize: 12.5, color: p === port ? 'text.primary' : 'text.secondary', borderBottom: 2, borderColor: p === port ? 'primary.main' : 'transparent' }}
          >
            <Box component="span" aria-hidden sx={{ width: 7, height: 7, borderRadius: '50%', bgcolor: listening.includes(p) ? 'success.main' : 'text.disabled' }} />
            Port {p}
          </ButtonBase>
        ))}
      </Box>
      {tabs.filter((p) => opened.includes(p)).map((p) => (
        <PreviewFrame key={p} agentId={agentId} port={p} listening={listening.includes(p)} shown={p === port} />
      ))}
    </Box>
  )
}
