import ArrowBack from '@mui/icons-material/ArrowBack'
import { Box, Button, CircularProgress } from '@mui/material'
import { lazy, Suspense } from 'react'
import type { Storage, Tree } from '../api/types'
import { Explorer, type NewKind } from './Explorer'
import type { OpenFiles } from './files'

// Monaco is most of the page's weight; it loads the first time a panel needs it.
const Editor = lazy(() => import('./Editor').then((m) => ({ default: m.Editor })))

type Props = {
  agentId: string
  tree: Tree | null
  letters: Map<string, string>
  storage: Storage | null
  files: OpenFiles
  onOpen: (path: string) => void
  onRefresh: () => void
  onCreate: (kind: NewKind, path: string) => Promise<void>
  /** row: the file list beside the editor. column: above it. tree or editor: only that one, on a phone. */
  view: 'row' | 'column' | 'tree' | 'editor'
  /** Back from the editor to the file list, on a phone. */
  onBrowse: () => void
}

/** The workspace's files and the editor. */
export function FilesPanel({ agentId, tree, letters, storage, files, onOpen, onRefresh, onCreate, view, onBrowse }: Props) {
  const row = view === 'row'
  const single = view === 'tree' || view === 'editor'
  // Both stay mounted whatever the view, so unsaved edits and the open folders survive a change of it.
  return (
    <Box sx={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: row ? 'row' : 'column' }}>
      <Box
        sx={{
          display: view === 'editor' ? 'none' : 'flex', flexDirection: 'column', minHeight: 0,
          ...(single ? { flexGrow: 1, '& li button': { minHeight: 44 } } : { flexShrink: 0, width: row ? 220 : 'auto', height: row ? 'auto' : 220, borderRight: row ? 1 : 0, borderBottom: row ? 0 : 1, borderColor: 'divider' }),
        }}
      >
        <Explorer agentId={agentId} tree={tree} letters={letters} active={files.active} onOpen={onOpen} onRefresh={onRefresh} onCreate={onCreate} storage={storage} />
      </Box>
      <Box sx={{ flexGrow: 1, minWidth: 0, minHeight: 0, display: view === 'tree' ? 'none' : 'flex', flexDirection: 'column' }}>
        {view === 'editor' && (
          <Button onClick={onBrowse} startIcon={<ArrowBack />} sx={{ alignSelf: 'flex-start', minHeight: 44 }}>All files</Button>
        )}
        <Box sx={{ flexGrow: 1, minHeight: 0 }}>
          <Suspense fallback={<Box sx={{ display: 'grid', placeItems: 'center', height: '100%' }}><CircularProgress size={20} aria-label="Loading the editor" /></Box>}>
            <Editor agentId={agentId} files={files} letters={letters} />
          </Suspense>
        </Box>
      </Box>
    </Box>
  )
}
