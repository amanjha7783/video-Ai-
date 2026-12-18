import { useCallback, useEffect, useRef, useState } from 'react'

// The callback returns true only while the API reports active work. Schedule
// after awaiting each request so a slow worker cannot create a polling backlog.
export function useJobPolling(check: (signal: AbortSignal) => Promise<boolean>) {
  const [revision, setRevision] = useState(0)
  const [stale, setStale] = useState(false)
  const request = useRef<AbortController | null>(null)
  const restart = useCallback(() => {
    request.current?.abort()
    setRevision((n) => n + 1)
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller
    request.current = controller
    let timer: number
    let failures = 0
    const poll = async () => {
      if (signal.aborted) return
      try {
        const active = await check(signal)
        if (signal.aborted) return
        setStale(false)
        failures = 0
        if (active) timer = window.setTimeout(poll, 3000)
      } catch {
        if (signal.aborted) return
        setStale(true)
        failures++
        timer = window.setTimeout(poll, Math.min(30000, 3000 * failures))
      }
    }
    void poll()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [check, revision])
  return { stale, restart }
}
