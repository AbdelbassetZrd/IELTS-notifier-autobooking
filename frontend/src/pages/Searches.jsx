import { useEffect, useState } from 'react'
import { api } from '../api'
import AutoBook, { AutoBookBadge } from '../components/AutoBook'
import { SearchControls, SessionsTable } from '../components/SearchControls'
import { Badge, Modal, Switch } from '../components/ui'
import { fmtDateTime, nextCheckText, paceText, resultBadge, searchBadge } from '../format'
import { useApi, useLive, useNow } from '../live'

function AddSearch({ onClose }) {
  const { refresh, toast } = useLive()
  const [countries, setCountries] = useState([])
  const [cities, setCities] = useState([])
  const [country, setCountry] = useState('')
  const [city, setCity] = useState('')
  const [intervalS, setIntervalS] = useState(60)
  const [every, setEvery] = useState(false)
  const [speaking, setSpeaking] = useState(true)
  const [loading, setLoading] = useState('')
  const [err, setErr] = useState('')

  const loadCountries = async (refreshList = false) => {
    setLoading('countries'); setErr('')
    try {
      const d = await api.get(`/api/locations/countries${refreshList ? '?refresh=true' : ''}`)
      setCountries(d.countries)
    } catch (e) { setErr(e.message) } finally { setLoading('') }
  }
  const loadCities = async (c, refreshList = false) => {
    if (!c) return
    setLoading('cities'); setErr(''); setCities([]); setCity('')
    try {
      const d = await api.get(`/api/locations/cities?country=${encodeURIComponent(c)}${refreshList ? '&refresh=true' : ''}`)
      setCities(d.cities)
    } catch (e) { setErr(e.message) } finally { setLoading('') }
  }
  useEffect(() => { loadCountries() }, [])

  const save = async () => {
    setErr('')
    try {
      await api.post('/api/searches', { country, city, interval_s: Number(intervalS), alert_every_check: every, require_speaking: speaking, start: true })
      toast(`Watching ${city}, ${country}`)
      refresh()
      onClose()
    } catch (e) { setErr(e.message) }
  }

  return (
    <Modal title="New search" onClose={onClose} footer={<>
      <button onClick={onClose}>Cancel</button>
      <button className="primary" disabled={!country || !city || !!loading} onClick={save}>Save & start</button>
    </>}>
      <p className="small">The lists come from the IELTS site itself (the scraper's Chrome opens them the first
        time, then they are cached). This can take ~30 s.</p>
      <div className="form-grid">
        <label className="field">Country / territory
          <select value={country} disabled={loading === 'countries'}
                  onChange={(e) => { setCountry(e.target.value); loadCities(e.target.value) }}>
            <option value="">{loading === 'countries' ? 'Loading countries…' : '— choose —'}</option>
            {countries.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label className="field">City
          <select value={city} disabled={!country || loading === 'cities'} onChange={(e) => setCity(e.target.value)}>
            <option value="">{loading === 'cities' ? 'Loading cities…' : '— choose —'}</option>
            {cities.map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label className="field">Check every (seconds, min 45)
          <input type="number" min={45} max={3600} step={15} value={intervalS} onChange={(e) => setIntervalS(e.target.value)} />
        </label>
        <label className="field">Alerts
          <span className="check"><input type="checkbox" checked={every} onChange={(e) => setEvery(e.target.checked)} />
            Alert on every check while dates exist (default: only when NEW dates appear)</span>
          <span className="check"><input type="checkbox" checked={speaking} onChange={(e) => setSpeaking(e.target.checked)} />
            Only alert when the test date also has a Speaking test available</span>
        </label>
        <div className="full row">
          <button className="sm" disabled={!!loading} onClick={() => loadCountries(true)}>↻ Reload countries from site</button>
          <button className="sm" disabled={!!loading || !country} onClick={() => loadCities(country, true)}>↻ Reload cities from site</button>
        </div>
      </div>
      {err && <div className="alert-box bad" style={{ marginTop: 12 }}>{err}</div>}
    </Modal>
  )
}

function SearchCard({ s, worker }) {
  const { refresh, toast } = useLive()
  const [open, setOpen] = useState(false)
  const [booking, setBooking] = useState(false)
  const patch = async (body) => {
    try { await api.patch(`/api/searches/${s.id}`, body); refresh() } catch (e) { toast(e.message, 'warn') }
  }
  const remove = async () => {
    if (!confirm(`Delete the search for ${s.city}, ${s.country}?`)) return
    try { await api.del(`/api/searches/${s.id}`); refresh() } catch (e) { toast(e.message, 'warn') }
  }
  return (
    <div className="card">
      <div className="page-head">
        <h2 style={{ margin: 0 }}>{s.city}<span className="small"> · {s.country}</span></h2>
        <Badge pair={searchBadge(s, worker)} />
        <Badge pair={resultBadge(s.last_result)} />
        <div className="spacer" />
        <AutoBookBadge search={s} onOpen={() => setBooking(true)} />
        <SearchControls search={s} />
        <button className="sm danger" onClick={remove}>Delete</button>
      </div>
      <div className="row small" style={{ marginTop: 10, gap: 16 }}>
        <span>Every <input type="number" min={45} max={3600} step={15} defaultValue={s.interval_s} style={{ width: 80 }}
          onBlur={(e) => Number(e.target.value) !== s.interval_s && patch({ interval_s: Number(e.target.value) })} /> s</span>
        <span className="row"><Switch checked={s.alert_every_check} onChange={(v) => patch({ alert_every_check: v })} />
          alert on every check</span>
        <span className="row"><Switch checked={s.require_speaking} onChange={(v) => patch({ require_speaking: v })} />
          only with Speaking test</span>
        <span>Last check: {fmtDateTime(s.last_check_at)}</span>
        <span>Next: {nextCheckText(s, worker)}</span>
        {s.same_streak > 0 && <span className="badge warn" title="Same dates as the last check: checks slow down (5 min, +1 min each), back to normal as soon as the dates change">🐢 {paceText(s)}</span>}
        <span>{s.checks_count} checks · {s.found_count} with dates</span>
      </div>
      {s.last_error && <div className="alert-box warn" style={{ marginTop: 10 }}>{s.last_error}</div>}
      {s.booking?.last_message && s.booking.status !== 'idle' &&
        <div className="alert-box info" style={{ marginTop: 10 }}>⚡ {s.booking.last_message}</div>}
      {booking && <AutoBook search={s} onClose={() => setBooking(false)} />}
      {s.sessions.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <button className="sm" onClick={() => setOpen(!open)}>
            {open ? 'Hide' : 'Show'} {s.sessions.length} session(s), {s.speaking_sessions} with Speaking
            {s.closest_with_speaking && <> — closest with Speaking {s.closest_with_speaking.date} {s.closest_with_speaking.time}</>}
          </button>
          {open && <div style={{ marginTop: 10 }}><SessionsTable sessions={s.sessions} /></div>}
        </div>
      )}
    </div>
  )
}

export default function Searches() {
  const { data, error } = useApi('/api/searches')
  const { worker } = useLive()
  const [adding, setAdding] = useState(false)
  useNow()
  return (
    <>
      <div className="page-head">
        <h1>Searches</h1>
        <div className="spacer" />
        <button className="primary" onClick={() => setAdding(true)}>+ New search</button>
      </div>
      <p className="small" style={{ margin: 0 }}>Each search = one country + city for IELTS Academic. Searches run one
        after another in the same Chrome window (keep it open; you can minimise it).</p>
      {error && <div className="alert-box bad">{error}</div>}
      {data && data.length === 0 && <div className="card empty">No searches yet. Click <b>+ New search</b>.</div>}
      {data?.map((s) => <SearchCard key={s.id} s={s} worker={worker} />)}
      {adding && <AddSearch onClose={() => setAdding(false)} />}
    </>
  )
}
