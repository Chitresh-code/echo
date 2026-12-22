import { Box, Button, ButtonBase, Typography } from '@mui/material'
import { useState } from 'react'
import type { Changed } from '../api/stream'
import { MONO } from '../theme'

const SHOWN = 5
// Git's letters in words; anything else it reports is a change of some kind.
const WORDS: Record<string, string> = { A: 'new', D: 'deleted' }
const COLORS: Record<string, string> = { A: 'success.main', D: 'error.main' }

/** The files a turn changed, under its reply. A deleted file has nothing left to open. */
export function ChangedFiles({ changed, onOpen }: { changed: Changed; onOpen: (path: string) => void }) {
  const [all, setAll] = useState(false)
  const { files, total, overlapped } = changed
  const count = `${total} file${total === 1 ? '' : 's'}`
  return (
    <Box component="section" aria-label="Changed files" sx={{ border: 1, borderColor: 'divider', borderRadius: '12px', overflow: 'hidden', fontSize: 13 }}>
      <Typography component="h3" sx={{ px: 1.5, py: 1, fontSize: 13, fontWeight: 600 }}>
        {overlapped ? `Changed while this ran: ${count}` : `${count} changed`}
      </Typography>
      <Box component="ul" sx={{ listStyle: 'none', m: 0, p: 0 }}>
        {(all ? files : files.slice(0, SHOWN)).map((f) => {
          const cut = f.path.lastIndexOf('/') + 1
          const word = WORDS[f.status] ?? 'changed'
          const row = { display: 'flex', alignItems: 'center', gap: 1, width: '100%', minHeight: { xs: 44, md: 32 }, px: 1.5, fontSize: 13, textAlign: 'left', justifyContent: 'flex-start' } as const
          const body = (
            <>
              <Box component="span" aria-hidden title={word} sx={{ width: 12, flexShrink: 0, fontFamily: MONO, fontSize: 12, color: COLORS[f.status] ?? 'warning.main' }}>{f.status}</Box>
              <Box component="span" title={f.path} sx={{ flexGrow: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', textDecoration: f.status === 'D' ? 'line-through' : undefined }}>
                {f.path.slice(cut)} <Box component="span" sx={{ color: 'text.secondary', fontSize: 12 }}>{f.path.slice(0, cut)}</Box>
              </Box>
              <Box component="span" aria-hidden sx={{ flexShrink: 0, fontFamily: MONO, fontSize: 12 }}>
                {f.added === null || f.removed === null ? (
                  <Box component="span" sx={{ color: 'text.secondary' }}>binary</Box>
                ) : (
                  <>
                    {(f.added > 0 || f.removed === 0) && <Box component="span" sx={{ color: 'var(--addText)' }}>+{f.added}</Box>}
                    {f.removed > 0 && <Box component="span" sx={{ color: 'var(--delText)', ml: 0.75 }}>−{f.removed}</Box>}
                  </>
                )}
              </Box>
            </>
          )
          const spoken = `${f.path}, ${word}, ${f.added === null || f.removed === null ? 'binary' : `${f.added} lines added, ${f.removed} removed`}`
          return (
            <Box component="li" key={f.path} sx={{ borderTop: 1, borderColor: 'divider' }}>
              {f.status === 'D' ? (
                <Box role="group" aria-label={spoken} sx={row}>{body}</Box>
              ) : (
                <ButtonBase aria-label={spoken} onClick={() => onOpen(f.path)} sx={{ ...row, '&:hover, &:focus-visible': { bgcolor: 'var(--raised)' } }}>{body}</ButtonBase>
              )}
            </Box>
          )
        })}
      </Box>
      {files.length > SHOWN && (
        <Button size="small" aria-expanded={all} onClick={() => setAll(!all)} sx={{ m: 0.5 }}>
          {all ? 'Show fewer' : `Show all ${total > files.length ? `${files.length} listed` : total}`}
        </Button>
      )}
      {total > files.length && (
        <Typography color="textSecondary" sx={{ px: 1.5, pb: 1, fontSize: 12 }}>{total - files.length} more are not listed.</Typography>
      )}
    </Box>
  )
}
