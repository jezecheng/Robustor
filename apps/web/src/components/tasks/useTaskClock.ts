import { useEffect, useState } from 'react'
import { anchoredServerNow } from './taskProgress'
import type { TaskClockAnchor } from './taskView'

export function useTaskPageVisible() {
  const readForeground = () => document.visibilityState !== 'hidden' && document.hasFocus()
  const [visible, setVisible] = useState(readForeground)
  useEffect(() => {
    const update = () => setVisible(readForeground())
    const blur = () => setVisible(false)
    document.addEventListener('visibilitychange', update)
    window.addEventListener('focus', update)
    window.addEventListener('blur', blur)
    return () => {
      document.removeEventListener('visibilitychange', update)
      window.removeEventListener('focus', update)
      window.removeEventListener('blur', blur)
    }
  }, [])
  return visible
}

/** Elapsed display only. No local timer may increase processed units or estimated progress. */
export function useTaskClock(anchor: TaskClockAnchor | undefined, active: boolean) {
  const visible = useTaskPageVisible()
  const [localNowMs, setLocalNowMs] = useState(Date.now)
  useEffect(() => {
    setLocalNowMs(Date.now())
    if (!active || !anchor) return
    const timer = window.setInterval(() => setLocalNowMs(Date.now()), visible ? 1000 : 15000)
    return () => window.clearInterval(timer)
  }, [anchor?.serverNowMs, anchor?.receivedAtMs, active, visible])
  return anchor ? anchoredServerNow(anchor, Math.max(localNowMs, anchor.receivedAtMs)) : null
}
