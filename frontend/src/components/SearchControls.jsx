import { api } from '../api'
import { useLive } from '../live'

export function SearchControls({ search, compact }) {
  const { refresh, toast } = useLive()
  const act = async (path) => {
    try {
      await api.post(`/api/searches/${search.id}/${path}`)
      refresh()
    } catch (e) {
      toast(e.message, 'warn')
    }
  }
  return (
    <div className="row">
      {search.status === 'running' ? (
        <>
          <button className="sm" onClick={() => act('stop')}>■ Stop</button>
          {!compact && <button className="sm" onClick={() => act('check-now')}>Check now</button>}
        </>
      ) : (
        <button className="sm good" onClick={() => act('start')}>▶ Start</button>
      )}
    </div>
  )
}

// Test sessions: date / time / venue / price. First row = closest.
export function SessionsTable({ sessions, newKeys = [] }) {
  if (!sessions?.length) return <div className="empty">No test dates.</div>
  const isNew = new Set(newKeys)
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>#</th><th>Date</th><th>Time</th><th>Speaking test</th><th>Venue</th><th>Format</th><th>Price</th></tr></thead>
        <tbody>
          {sessions.map((s, i) => (
            <tr key={s.key ?? i} className={i === 0 ? 'best' : ''}>
              <td className="num">{i + 1}</td>
              <td className="num">
                {s.date}
                {i === 0 && <span className="badge good" style={{ marginLeft: 8 }}>Closest</span>}
                {isNew.has(s.key) && <span className="badge accent" style={{ marginLeft: 8 }}>New</span>}
              </td>
              <td className="num">{s.time || '—'}</td>
              <td><Speaking s={s} /></td>
              <td>{s.venue || '—'}</td>
              <td className="small">{s.fmt || '—'}</td>
              <td className="num">{s.price || '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

// Speaking slots of one session: first slot + how many in total.
export function Speaking({ s }) {
  if (s.speaking == null) return <span className="small">unknown</span>
  if (!s.speaking.length) return <span className="badge bad">✖ None</span>
  const first = s.speaking[0]
  return (
    <span className="num" title={s.speaking.map((x) => `${x.date} ${x.time}`).join('\n')}>
      <span className="badge good">✔</span> {first.date === s.date ? '' : `${first.date} `}{first.time}
      {s.speaking.length > 1 && <span className="small"> (+{s.speaking.length - 1} more)</span>}
    </span>
  )
}

export const BOOK_URL = 'https://ieltsregistration.britishcouncil.org/'
