import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { api, ApiError, errorText } from '../api/client'
import type { UserChat } from '../agent/chats'
import { useWorkspaces } from './workspaces'

type ChatRef = { agent_id: string; id: string }
type Page = { chats: UserChat[]; more: boolean }
type Chats = {
  /** Every workspace's chats, most recently used first; null until the first load ends. */
  chats: UserChat[] | null
  more: boolean
  /** Why nothing could be loaded; a failed refresh keeps the list and says nothing. */
  error: string
  loadingMore: boolean
  /** Why older chats could not be loaded. */
  moreError: string
  /** Asks for the newest chats again: after a turn starts or ends, or a chat is deleted. */
  refresh: () => void
  loadMore: () => void
  /** Takes a deleted chat off the list. */
  drop: (chat: ChatRef) => void
}

// How often the list is asked for: often while a turn runs, so an approval shows soon after it is needed.
const ACTIVE_MS = 5000
const IDLE_MS = 30000

const ChatsContext = createContext<Chats | null>(null)

export function useChats(): Chats {
  const value = useContext(ChatsContext)
  if (!value) throw new Error('useChats needs a ChatsProvider')
  return value
}

/** A chat id is unique only within its workspace. */
export const chatKey = (c: ChatRef) => `${c.agent_id}.${c.id}`

const without = (chats: UserChat[], others: ChatRef[]) => {
  const keys = new Set(others.map(chatKey))
  return chats.filter((c) => !keys.has(chatKey(c)))
}

/** The newest page over what is on screen: older pages already loaded stay below it. */
export function merge(first: Page, shown: Page | null): Page {
  const last = first.chats.at(-1)
  if (!shown || !first.more || !last) return first
  const older = without(shown.chats, first.chats).filter((c) => c.updated_at <= last.updated_at)
  return older.length ? { chats: [...first.chats, ...older], more: shown.more } : first
}

/** The signed-in user's chats in every workspace, kept current while the page is visible. */
export function ChatsProvider({ children }: { children: ReactNode }) {
  const { workspaces, reload: reloadWorkspaces } = useWorkspaces()
  const [page, setPage] = useState<Page | null>(null)
  const [error, setError] = useState('')
  const [loadingMore, setLoadingMore] = useState(false)
  const [moreError, setMoreError] = useState('')
  const busy = useRef(false)
  const again = useRef(false)

  const refresh = useCallback(async () => {
    // One request at a time; a call during one asks once more after it, since its answer may be older.
    if (busy.current) {
      again.current = true
      return
    }
    busy.current = true
    try {
      do {
        again.current = false
        const first = await api<Page>('/api/chats')
        setPage((shown) => merge(first, shown))
        setError('')
      } while (again.current)
    } catch (e) {
      setError(errorText(e))
    } finally {
      busy.current = false
    }
  }, [])

  // Also when a workspace was added or deleted, which adds or deletes chats.
  const count = workspaces?.length
  useEffect(() => void refresh(), [refresh, count])

  const active = page?.chats.some((c) => c.running) ?? false
  useEffect(() => {
    const tick = () => document.visibilityState === 'visible' && void refresh()
    const timer = setInterval(tick, active ? ACTIVE_MS : IDLE_MS)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [active, refresh])

  // A chat of a workspace this page does not know was started in another tab. Asked once per workspace.
  const asked = useRef(new Set<string>())
  useEffect(() => {
    if (!workspaces || !page) return
    const known = new Set(workspaces.map((w) => w.id))
    const unknown = page.chats.map((c) => c.agent_id).filter((id) => !known.has(id) && !asked.current.has(id))
    if (!unknown.length) return
    unknown.forEach((id) => asked.current.add(id))
    reloadWorkspaces()
  }, [workspaces, page, reloadWorkspaces])

  const last = page?.chats.at(-1)
  const loadMore = useCallback(async () => {
    if (!last) return
    setLoadingMore(true)
    setMoreError('')
    try {
      const next = await api<Page>(`/api/chats?before=${chatKey(last)}`)
      setPage((shown) => ({ chats: [...(shown?.chats ?? []), ...without(next.chats, shown?.chats ?? [])], more: next.more }))
    } catch (e) {
      if (e instanceof ApiError && e.code === 'chat_not_found') {
        // The last chat was deleted in another tab, so there is no place to go on from.
        setPage(null)
        void refresh()
      } else setMoreError(errorText(e))
    } finally {
      setLoadingMore(false)
    }
  }, [last, refresh])

  const drop = useCallback((chat: ChatRef) => {
    setPage((shown) => shown && { ...shown, chats: without(shown.chats, [chat]) })
    void refresh()
  }, [refresh])

  const value = useMemo(
    () => ({ chats: page?.chats ?? null, more: page?.more ?? false, error, loadingMore, moreError, refresh, loadMore, drop }),
    [page, error, loadingMore, moreError, refresh, loadMore, drop],
  )
  return <ChatsContext.Provider value={value}>{children}</ChatsContext.Provider>
}
