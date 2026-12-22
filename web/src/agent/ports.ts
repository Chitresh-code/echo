import { useCallback, useEffect, useRef, useState } from 'react'
import { api, errorText } from '../api/client'
import type { Processes } from '../api/types'

const POLL_MS = 5000

/** The agent's processes and listening ports, polled while `active` and the page is visible.
 *  `fresh` is true from when a port starts listening until its page can be seen in Preview. */
export function usePorts(agentId: string, active: boolean, previewOpen: boolean) {
  const [data, setData] = useState<Processes | null>(null)
  const [error, setError] = useState('')
  const [fresh, setFresh] = useState(false)
  // Ports seen on the last poll; those of the first poll were already running, so they are not news.
  const seen = useRef<Set<number> | null>(null)
  const previewRef = useRef(previewOpen)
  previewRef.current = previewOpen

  const load = useCallback(async () => {
    try {
      const next = await api<Processes>(`/api/agents/${agentId}/processes`)
      setData(next)
      setError('')
      const started = seen.current !== null && next.ports.some((p) => !seen.current!.has(p))
      seen.current = new Set(next.ports)
      if (!next.ports.length) setFresh(false)
      else if (started && !previewRef.current) setFresh(true)
    } catch (e) {
      setError(errorText(e))
    }
  }, [agentId])

  useEffect(() => {
    if (!active) return
    const tick = () => document.visibilityState === 'visible' && load()
    tick()
    const timer = setInterval(tick, POLL_MS)
    document.addEventListener('visibilitychange', tick)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [active, load])

  useEffect(() => {
    if (previewOpen) setFresh(false)
  }, [previewOpen])

  return { data, error, clearError: () => setError(''), load, fresh }
}

export type Ports = ReturnType<typeof usePorts>
