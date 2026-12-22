import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Typography } from '@mui/material'
import { useState } from 'react'
import { api, errorText } from '../api/client'
import { chatUrl } from '../agent/chats'

/** Asks first; a refusal (a turn started meanwhile) stays in the dialog. */
export function DeleteChat({ agentId, chat, onClose, onDeleted }: { agentId: string; chat: { id: string; title: string }; onClose: () => void; onDeleted: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function confirm() {
    setBusy(true)
    setError('')
    try {
      await api(chatUrl(agentId, chat.id), { method: 'DELETE' })
      onDeleted()
    } catch (e) {
      setError(errorText(e))
      setBusy(false)
    }
  }

  return (
    <Dialog open onClose={onClose}>
      <DialogTitle>Delete {chat.title}?</DialogTitle>
      <DialogContent sx={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {error && <Alert severity="error">{error}</Alert>}
        <Typography color="textSecondary">
          Its messages and the agent's memory of it are removed for good. Files the agent changed and what it learned stay. This cannot be undone.
        </Typography>
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2 }}>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant="contained" color="error" disabled={busy} onClick={confirm}>Delete</Button>
      </DialogActions>
    </Dialog>
  )
}
