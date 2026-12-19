import { useState } from 'react'
import { api } from '../api'
import { BOOK_URL, SessionsTable } from '../components/SearchControls'
import { fmtDateTime } from '../format'
import { useApi, useLive } from '../live'

function NoteCard({ n }) {
  const { refresh, toast } = useLive()
  const [open, setOpen] = useState(!n.read)
  const act = async (path) => {
    try { await api.post(`/api/notifications/${n.id}/${path}`); refresh() } catch (e) { toast(e.message, 'warn') }
  }
  const cls = ['card', 'note', n.kind === 'attention' && 'attention', n.read && 'read'].filter(Boolean).join(' ')
  return (
    <div className={cls}>
      <div className="note-head">
        <div className="title">
          {n.kind === 'attention' ? '⚠ ' : n.kind === 'booking' ? '' : '🟢 '}{n.title}
          <div className="small">{fmtDateTime(n.created_at)}{n.search_label && ` · ${n.search_label}`}
            {n.body && ` · ${n.body}`}</div>
        </div>
        <div className="row">
          {n.sound_on && <button className="sm alarm" onClick={() => act('stop-sound')}>🔕 Stop sound</button>}
          {n.kind === 'dates' && <a className="btn sm primary" href={BOOK_URL} target="_blank" rel="noreferrer">Book on IELTS site ↗</a>}
          {n.sessions.length > 0 && <button className="sm" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Show'} {n.sessions.length} session(s)</button>}
          {!n.read && <button className="sm" onClick={() => act('read')}>Mark read</button>}
        </div>
      </div>
      {open && n.sessions.length > 0 && <SessionsTable sessions={n.sessions} newKeys={n.new_keys} />}
    </div>
  )
}

export default function Notifications() {
  const [onlyUnread, setOnlyUnread] = useState(false)
  const { data, error } = useApi(`/api/notifications${onlyUnread ? '?unread=true' : ''}`)
  const { refresh, toast } = useLive()
  const readAll = async () => {
    try { await api.post('/api/notifications/read-all'); refresh() } catch (e) { toast(e.message, 'warn') }
  }
  return (
    <>
      <div className="page-head">
        <h1>Notifications</h1>
        <div className="tabs">
          <button className={!onlyUnread ? 'sm on' : 'sm'} onClick={() => setOnlyUnread(false)}>All</button>
          <button className={onlyUnread ? 'sm on' : 'sm'} onClick={() => setOnlyUnread(true)}>Unread</button>
        </div>
        <div className="spacer" />
        <button className="sm" onClick={readAll}>Mark all read</button>
      </div>
      {error && <div className="alert-box bad">{error}</div>}
      {data && data.length === 0 && <div className="card empty">Nothing yet. You'll hear the alarm when dates appear
        (click 🔔 Enable sound once).</div>}
      {data?.map((n) => <NoteCard key={n.id} n={n} />)}
    </>
  )
}
