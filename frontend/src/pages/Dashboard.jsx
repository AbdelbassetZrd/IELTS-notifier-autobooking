import { Link } from 'react-router-dom'
import { api } from '../api'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { SearchControls } from '../components/SearchControls'
import { Badge, Kpi } from '../components/ui'
import { fmtDateTime, fromNow, nextCheckText, paceText, resultBadge, searchBadge, workerBadge } from '../format'
import { useApi, useLive, useNow } from '../live'

export default function Dashboard() {
  const { data, error } = useApi('/api/stats')
  const { worker, refresh, toast } = useLive()
  useNow()
  const newProfile = async () => {
    try {
      const w = await api.post('/api/worker/new-profile')
      toast(`Chrome will use ${w.profile} from the next check`)
      refresh()
    } catch (e) { toast(e.message, 'warn') }
  }
  if (error) return <div className="alert-box bad">Backend not reachable: {error}. Is the backend running on port 8000?</div>
  if (!data) return <div className="empty">Loading…</div>
  const t = data.totals
  const w = worker ?? data.worker

  return (
    <>
      <div className="page-head">
        <h1>Dashboard</h1>
      </div>

      <div className="kpis">
        <Kpi label="Active searches" value={t.running} sub={`${t.searches} total`} />
        <Kpi label="Checks today" value={t.checks_today} sub={`${t.ok_today} ok · ${t.blocked_today} blocked`} />
        <Kpi label="Checks with dates + Speaking today" value={t.found_today}
             sub={t.last_found_at ? `last seen ${fmtDateTime(t.last_found_at)}` : 'none yet'} />
        <Kpi label="Unread notifications" value={t.notifications_unread} sub={<Link to="/notifications">Open</Link>} />
        <Kpi label="Avg check time" value={t.avg_check_s ? `${t.avg_check_s}s` : '—'} sub="per check today" />
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Checks per hour (today)</h2>
          <div style={{ height: 240 }}>
            <ResponsiveContainer>
              <BarChart data={data.by_hour} margin={{ left: -20, right: 8 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="var(--border)" />
                <XAxis dataKey="hour" tickFormatter={(h) => `${h}h`} tick={{ fill: 'var(--muted)', fontSize: 12 }} />
                <YAxis allowDecimals={false} tick={{ fill: 'var(--muted)', fontSize: 12 }} />
                <Tooltip contentStyle={{ background: 'var(--panel)', border: '1px solid var(--border)' }}
                         labelFormatter={(h) => `${h}:00 – ${h}:59`} />
                <Legend />
                <Bar dataKey="checks" name="Checks" fill="#94a3b8" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                <Bar dataKey="found" name="Dates found" fill="#15803d" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                <Bar dataKey="errors" name="Errors/blocks" fill="#b91c1c" radius={[3, 3, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card">
          <h2>Worker</h2>
          <table>
            <tbody>
              <tr><td className="small">State</td><td><Badge pair={workerBadge(w.state)} /></td></tr>
              {w.current_label && <tr><td className="small">Now</td><td>{w.current_label}</td></tr>}
              {w.pause_reason && <tr><td className="small">Reason</td><td>{w.pause_reason}</td></tr>}
              <tr><td className="small">Chrome</td><td>{w.browser_open ? 'open' : 'closed'}</td></tr>
              <tr><td className="small">Profile</td><td className="row">{w.profile ?? '—'}
                {w.profile_switches > 0 && <span className="small">({w.profile_switches} switch{w.profile_switches > 1 ? 'es' : ''})</span>}
                <button className="sm" disabled={w.state === 'checking' || w.state === 'loading'} onClick={newProfile}
                        title="Close Chrome and use the next profile (e.g. the site blocked this one)">Switch profile</button></td></tr>
              <tr><td className="small">Checks since start</td><td className="num">{w.checks_total}</td></tr>
              <tr><td className="small">Last check</td><td>{fmtDateTime(w.last_check_at)} <Badge pair={resultBadge(w.last_status)} /></td></tr>
              <tr><td className="small">Running since</td><td>{fmtDateTime(w.started_at)}</td></tr>
            </tbody>
          </table>
          <p className="small">One Chrome, one check at a time. Each search every ~interval with random jitter;
            ≥ 45 s between any two checks (searches share it);
            when the site blocks the Chrome profile, the scraper switches to the next one (profile-1 … 5) and
            resumes after 3 min; if a fresh profile is blocked at once, everything pauses 20 → 40 → 80 → 160 → 180 min.</p>
        </div>
      </div>

      <div className="card">
        <div className="page-head" style={{ marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>Searches</h2>
          <div className="spacer" />
          <Link className="btn" to="/searches">Manage searches</Link>
        </div>
        {data.searches.length === 0 ? (
          <div className="empty">No searches yet. <Link to="/searches">Add a country + city</Link>.</div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>City</th><th>Status</th><th>Last result</th><th>Closest date with Speaking</th><th>Last check</th>
                  <th>Next check</th><th>Checks</th><th>Success</th><th>Times with dates</th><th></th>
                </tr>
              </thead>
              <tbody>
                {data.searches.map((s) => (
                  <tr key={s.id}>
                    <td>{s.city}<div className="small">{s.country} · {paceText(s)}</div></td>
                    <td><Badge pair={searchBadge(s, w)} /></td>
                    <td><Badge pair={resultBadge(s.last_result)} /></td>
                    <td>{s.closest_with_speaking ? <>{s.closest_with_speaking.date}
                      <div className="small">{s.closest_with_speaking.time} · Speaking {s.closest_with_speaking.speaking?.[0]?.time ?? '?'}
                        · {s.speaking_sessions}/{s.sessions.length} sessions</div></>
                      : s.sessions.length ? <span className="small">{s.sessions.length} session(s), none with Speaking</span> : '—'}</td>
                    <td>{s.last_check_at ? fromNow(s.last_check_at) : '—'}</td>
                    <td>{nextCheckText(s, w)}</td>
                    <td className="num">{s.checks_count}</td>
                    <td className="num">{s.success_rate != null ? `${s.success_rate}%` : '—'}</td>
                    <td className="num">{s.found_count}</td>
                    <td><SearchControls search={s} /></td>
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
