import { NavLink, Route, Routes } from 'react-router-dom'
import { api } from './api'
import { Badge } from './components/ui'
import { fmtDateTime, fromNow, isBlockPause, workerBadge } from './format'
import { useApi, useLive } from './live'
import Dashboard from './pages/Dashboard'
import Bookings from './pages/Bookings'
import History from './pages/History'
import Notifications from './pages/Notifications'
import Searches from './pages/Searches'

function TopBar() {
  const { worker, connected, soundEnabled, enableSound, ringing, stopAllSound, refresh, toast } = useLive()
  const act = async (path) => {
    try {
      await api.post(path)
      refresh()
    } catch (e) {
      toast(e.message, 'warn')
    }
  }
  const w = worker?.state
  return (
    <header className="topbar">
      <span className="small">Worker</span>
      <Badge pair={connected ? workerBadge(w) : ['Backend offline', 'bad']} />
      {w === 'checking' && <span className="small">{worker.current_label}</span>}
      {connected && worker && <span className="small">Chrome {worker.browser_open ? 'open' : 'closed'}</span>}
      {connected && (w === 'paused' ? (
        <button className="sm good" onClick={() => act('/api/worker/resume')}>Resume</button>
      ) : (
        <button className="sm" onClick={() => act('/api/worker/pause')}>Pause all</button>
      ))}
      <div className="spacer" />
      {!soundEnabled && <button className="sm" onClick={enableSound}>🔔 Enable sound</button>}
      {ringing && <button className="alarm" onClick={stopAllSound}>🔕 Stop sound</button>}
    </header>
  )
}

function PauseBanner() {
  const { worker, connected, refresh, toast } = useLive()
  if (!connected || worker?.state !== 'paused') return null
  const blocked = isBlockPause(worker)
  const resume = async () => {
    try { await api.post('/api/worker/resume'); refresh() } catch (e) { toast(e.message, 'warn') }
  }
  return (
    <div className={`pause-banner ${blocked ? 'bad' : 'warn'}`}>
      <b>{blocked ? '⛔ The site blocked the scraper — ALL searches are paused.' : '⏸ ALL searches are paused.'}</b>{' '}
      {worker.pause_reason}.{' '}
      {worker.paused_until
        ? <>Checks resume automatically at <b>{fmtDateTime(worker.paused_until)}</b> ({fromNow(worker.paused_until)}).</>
        : <>Checks resume only when you press Resume.</>}
      {blocked && <span className="small"> Resuming early may get blocked again.</span>}
      <button className="sm" onClick={resume}>Resume now</button>
    </div>
  )
}

function Toasts() {
  const { toasts } = useLive()
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.kind}`}>{t.text}</div>
      ))}
    </div>
  )
}

export default function App() {
  const { connected } = useLive()
  const { data: unread } = useApi('/api/notifications?unread=true')
  const n = unread?.length ?? 0
  return (
    <div className="app">
      <aside className="sidebar">
        <div className="brand">
          IELTS Notifier<small>Academic · British Council</small>
        </div>
        <nav className="nav">
          <NavLink to="/" end>Dashboard</NavLink>
          <NavLink to="/searches">Searches</NavLink>
          <NavLink to="/notifications">
            Notifications {n > 0 && <span className="count">{n}</span>}
          </NavLink>
          <NavLink to="/bookings">Bookings</NavLink>
          <NavLink to="/history">History</NavLink>
        </nav>
        <div className="sidebar-foot">
          <span className={`dot ${connected ? 'on' : 'off'}`} />
          {connected ? 'Live' : 'Reconnecting…'}
        </div>
      </aside>
      <div className="main">
        <TopBar />
        <PauseBanner />
        <main className="content">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/searches" element={<Searches />} />
            <Route path="/notifications" element={<Notifications />} />
            <Route path="/bookings" element={<Bookings />} />
            <Route path="/history" element={<History />} />
          </Routes>
        </main>
      </div>
      <Toasts />
    </div>
  )
}
