import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { api } from './api'
import { alarmPlaying, audioReady, startAlarm, stopAlarm, unlock } from './alarm'

// Live connection to the backend: WebSocket events, worker state, alarm sound.
const LiveCtx = createContext(null)

export function LiveProvider({ children }) {
  const [connected, setConnected] = useState(false)
  const [worker, setWorker] = useState(null)
  const [tick, setTick] = useState(0) // bump = pages refetch
  const [soundEnabled, setSoundEnabled] = useState(false)
  const [ringing, setRinging] = useState(false)
  const [toasts, setToasts] = useState([])
  const retry = useRef(null)

  const refresh = useCallback(() => setTick((t) => t + 1), [])

  const toast = useCallback((text, kind = 'info') => {
    const id = Math.random().toString(36).slice(2)
    setToasts((t) => [...t, { id, text, kind }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 6000)
  }, [])

  const ring = useCallback(() => {
    if (audioReady()) {
      startAlarm()
      setRinging(true)
    }
  }, [])

  const silence = useCallback(() => {
    stopAlarm()
    setRinging(false)
  }, [])

  // Ring if any unread notification still has its sound on (e.g. after page reload).
  const syncSound = useCallback(async () => {
    try {
      const notes = await api.get('/api/notifications?unread=true')
      if (notes.some((n) => n.sound_on)) ring()
      else silence()
    } catch {
      /* backend down */
    }
  }, [ring, silence])

  const enableSound = useCallback(async () => {
    const ok = await unlock()
    setSoundEnabled(ok)
    if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission()
    if (ok) syncSound()
  }, [syncSound])

  const stopAllSound = useCallback(async () => {
    silence()
    try {
      await api.post('/api/notifications/stop-sound-all')
    } finally {
      refresh()
    }
  }, [silence, refresh])

  useEffect(() => {
    let ws
    let closed = false
    const connect = () => {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      ws = new WebSocket(`${proto}://${location.host}/ws`)
      ws.onopen = () => {
        setConnected(true)
        refresh()
      }
      ws.onclose = () => {
        setConnected(false)
        if (!closed) retry.current = setTimeout(connect, 3000)
      }
      ws.onmessage = (e) => {
        const ev = JSON.parse(e.data)
        if (ev.worker) setWorker(ev.worker)
        if (ev.type === 'notification') {
          const n = ev.notification
          if (n.sound_on) ring()
          toast(n.title, n.kind === 'attention' ? 'warn' : 'alert')
          if (n.kind === 'booking') window.focus()
          if ('Notification' in window && Notification.permission === 'granted') {
            new Notification('IELTS notifier', { body: `${n.title}\n${n.body ?? ''}` })
          }
        }
        if (ev.type === 'sound_stopped_all') silence()
        if (ev.type === 'notification_updated') syncSound()
        if (ev.type === 'check_finished' && ev.run?.status === 'blocked') toast('The site blocked a check: worker paused', 'warn')
        if (ev.type !== 'worker') refresh()
      }
    }
    connect()
    return () => {
      closed = true
      clearTimeout(retry.current)
      ws?.close()
    }
  }, [refresh, ring, silence, syncSound, toast])

  // Fallback polling of worker state (also covers missed events).
  useEffect(() => {
    const load = () => api.get('/api/worker').then(setWorker).catch(() => setWorker(null))
    load()
    const id = setInterval(load, 15000)
    return () => clearInterval(id)
  }, [tick])

  useEffect(() => {
    setRinging(alarmPlaying())
  }, [tick])

  const value = { connected, worker, tick, refresh, soundEnabled, enableSound, ringing, stopAllSound, toast, toasts }
  return <LiveCtx.Provider value={value}>{children}</LiveCtx.Provider>
}

export const useLive = () => useContext(LiveCtx)

// Fetch JSON and refetch whenever a live event arrives.
export function useApi(path, extraDeps = []) {
  const { tick } = useLive()
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    if (!path) return
    let alive = true
    api
      .get(path)
      .then((d) => alive && (setData(d), setError(null)))
      .catch((e) => alive && setError(e.message))
    return () => {
      alive = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, tick, ...extraDeps])
  return { data, error, setData }
}

// Re-render every second (countdowns).
export function useNow(ms = 1000) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), ms)
    return () => clearInterval(id)
  }, [ms])
  return now
}
