import { useState } from 'react'
import { Badge } from '../components/ui'
import { attemptBadge, fmtDateTime } from '../format'
import { useApi } from '../live'

function Attempt({ a, searches }) {
  const [open, setOpen] = useState(a.status !== 'slot_gone')
  const s = searches?.find((x) => x.id === a.search_id)
  return (
    <div className="card">
      <div className="note-head">
        <div className="title">
          {a.session?.date} {a.session?.time} · {s ? `${s.city}, ${s.country}` : '—'}
          <div className="small">{fmtDateTime(a.started_at)} · {a.duration_s != null ? `${a.duration_s}s` : 'running…'}</div>
        </div>
        <Badge pair={attemptBadge(a.status)} />
        <button className="sm" onClick={() => setOpen(!open)}>{open ? 'Hide' : 'Details'}</button>
      </div>
      {a.message && <div className={`alert-box ${['booked', 'payment_pending'].includes(a.status) ? 'info' : 'warn'}`}>{a.message}</div>}
      {open && a.steps?.length > 0 && (
        <ol className="small" style={{ margin: '10px 0 0', paddingLeft: 18 }}>
          {a.steps.map((st, i) => <li key={i} style={{ listStyle: 'none' }}>{st}</li>)}
        </ol>
      )}
      {open && a.debug_path && <div className="small" style={{ marginTop: 6 }}>Pages saved in <code>backend/data/debug/booking_{a.id}_*</code></div>}
    </div>
  )
}

export default function Bookings() {
  const { data, error } = useApi('/api/bookings')
  const { data: searches } = useApi('/api/searches')
  return (
    <>
      <div className="page-head"><h1>Bookings</h1></div>
      <p className="small" style={{ margin: 0 }}>Every auto-book attempt. After a booking stops (paid page, question
        it couldn't answer, confirmation), Chrome stays on that page and checks are paused until you press Resume.</p>
      {error && <div className="alert-box bad">{error}</div>}
      {data && data.length === 0 && <div className="card empty">No booking attempts yet. Turn on ⚡ Auto-book on a search.</div>}
      {data?.map((a) => <Attempt key={a.id} a={a} searches={searches} />)}
    </>
  )
}
