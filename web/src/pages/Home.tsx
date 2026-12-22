import FolderOutlined from '@mui/icons-material/FolderOutlined'
import { Alert, Box, Button, NativeSelect, Typography } from '@mui/material'
import { useState } from 'react'
import { Link as RouterLink, useNavigate } from 'react-router'
import { api, ApiError, errorText } from '../api/client'
import type { Agent } from '../api/types'
import { useModelChoice } from '../agent/modelChoice'
import { SettingsLabel } from '../composer/SettingsLabel'
import { useAuth } from '../auth'
import { Composer } from '../composer/Composer'
import { useWorkspaces } from '../layout/workspaces'

/** What the workspace page sends as its first turn, handed over in the navigation state. */
export type Handover = { send: string }

/** The page a signed-in user lands on: a message box. Each message starts a chat, in a new workspace
 *  or in one the user picks. */
export function Home() {
  const { user } = useAuth()
  const { workspaces, upsert, reload } = useWorkspaces()
  const navigate = useNavigate()
  const models = useModelChoice()
  const [error, setError] = useState('')
  const [where, setWhere] = useState('')
  const noKey = models.keys?.length === 0
  const first = user?.name?.split(' ')[0]

  async function start(markdown: string): Promise<boolean> {
    setError('')
    if (!models.choice) {
      setError('Choose a model with /model first.')
      return false
    }
    try {
      // Read first, so one deleted in another tab is found while the message is still here.
      const agent = where ? await api<Agent>(`/api/agents/${where}`) : await api<Agent>('/api/agents', { method: 'POST', body: {} })
      upsert(agent)
      navigate(`/w/${agent.id}`, { state: { send: markdown } satisfies Handover })
      return true
    } catch (e) {
      if (where && e instanceof ApiError && e.status === 404) {
        setError('That workspace was deleted. Send again to start a new one, or choose another.')
        setWhere('')
        reload()
      } else setError(errorText(e))
      return false
    }
  }

  return (
    <Box component="main" sx={{ maxWidth: 760, minHeight: '100%', boxSizing: 'border-box', mx: 'auto', px: 2, py: 4, display: 'flex', flexDirection: 'column', justifyContent: 'center', gap: 3 }}>
      <Typography component="h1" sx={{ fontSize: 28, fontWeight: 600, letterSpacing: '-0.01em', textAlign: 'center' }}>
        {first ? `What are we working on, ${first}?` : 'What are we working on?'}
      </Typography>
      {noKey && (
        <Alert
          severity="info"
          action={<Button component={RouterLink} to="/credentials" size="small" sx={{ minHeight: 32 }}>Add a key</Button>}
        >
          Add a model key to start a workspace.
        </Alert>
      )}
      {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
      <Composer
        draftKey="home"
        autoFocus
        disabled={noKey}
        onSend={start}
        placeholder="Ask Echo to build, fix or research something, or type / for commands"
        commands={models.commands}
        footer={noKey ? null : <SettingsLabel state={models} />}
      />
      {!!workspaces?.length && (
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 1, fontSize: 13, color: 'text.secondary', minWidth: 0 }}>
          <FolderOutlined sx={{ fontSize: 16 }} />
          <label htmlFor="start-in" style={{ flexShrink: 0 }}>Start in</label>
          <NativeSelect
            value={workspaces.some((w) => w.id === where) ? where : ''}
            onChange={(e) => setWhere(e.target.value)}
            inputProps={{ id: 'start-in' }}
            sx={{ fontSize: 13, minHeight: 32, maxWidth: 260 }}
          >
            <option value="">A new workspace</option>
            {workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </NativeSelect>
        </Box>
      )}
      <Typography color="textSecondary" sx={{ fontSize: 13, textAlign: 'center' }}>
        Echo is AI and can make mistakes. Check its work.
      </Typography>
    </Box>
  )
}
