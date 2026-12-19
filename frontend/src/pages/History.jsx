import { useState } from 'react'
import { Badge } from '../components/ui'
import { fmtTime, resultBadge } from '../format'
import { useApi } from '../live'

export default function History() {
  const [searchId, setSearchId] = useState('')
  const { data: searches } = useApi('/api/searches')
  const { data, error } = useApi(`/api/runs?limit=300${searchId ? `&search_id=${searchId}` : ''}`)
  return (
    <>
      <div className="page-head">
        <h1>Check history</h1>
        <div className="spacer" />
        <select value={searchId} onChange={(e) => setSearchId(e.target.value)} style={{ width: 240 }}>
          <option value="">All searches</option>
          {searches?.map((s) => <option key={s.id} value={s.id}>{s.city}, {s.country}</option>)}
        </select>
      </div>
      {error && <div className="alert-box bad">{error}</div>}
      <div className="card">
        {!data?.length ? <div className="empty">No checks yet.</div> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>When</th><th>City</th><th>Result</th><th>Sessions</th><th>With Speaking</th><th>New</th><th>Duration</th><th>Details</th></tr></thead>
              <tbody>
                {data.map((r) => (
                  <tr key={r.id}>
                    <td className="num">{new Date(r.started_at).toLocaleDateString('en-GB')} {fmtTime(r.started_at)}</td>
                    <td>{r.city}<div className="small">{r.country}</div></td>
                    <td><Badge pair={resultBadge(r.status)} /></td>
                    <td className="num">{r.sessions_count || '—'}</td>
                    <td className="num">{r.sessions_count ? r.speaking_count : '—'}</td>
                    <td className="num">{r.new_count || '—'}</td>
                    <td className="num">{r.duration_s != null ? `${r.duration_s}s` : '…'}</td>
                    <td className="small" style={{ maxWidth: 420 }}>{r.error ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </>
  )
}
