import { useEffect, useState } from 'react'
import { api } from '../api'
import { bookingBadge } from '../format'
import { useLive } from '../live'
import { COUNTRIES, EDUCATION, GENDERS, ID_TYPES, LANGUAGES } from '../options'
import { Badge, Modal, Switch } from './ui'

const PERSONAL = [
  ['first_name', 'First / given name(s)', 'As on your ID'],
  ['last_name', 'Last / family name', 'As on your ID'],
  ['date_of_birth', 'Date of birth', '', 'date'],
  ['gender', 'Gender', '', GENDERS],
  ['nationality', 'Nationality', '', COUNTRIES],
  ['first_language', 'First language', '', LANGUAGES],
  ['phone', 'Mobile phone', 'with country code'],
  ['id_type', 'ID document type', '', ID_TYPES],
  ['id_number', 'ID / passport number', ''],
  ['id_expiry', 'ID expiry date', '', 'date'],
  ['issuing_authority', 'Issuing authority', 'as written on your ID'],
  ['address', 'Address', 'street + number'],
  ['city', 'Town / city', ''],
  ['postcode', 'Postcode', ''],
  ['country_residence', 'Country of residence', '', COUNTRIES],
]

// "Your profile" page of the booking (step 3 of 5 on the site). Text answers must be written exactly like
// the site's choices: they were learned from your recorded booking.
const TT_PROFILE = [
  ['years_english', 'How many years studying English?', 'exactly as the site’s choice'],
  ['education_level', 'Level of education completed', '', EDUCATION],
  ['occupation_level', 'Occupation level', 'exactly as the site’s choice'],
  ['occupation_sector', 'Occupation sector', 'exactly as the site’s choice'],
  ['reason_for_test', 'Why are you taking the test?', 'exactly as the site’s choice'],
  ['destination_country', 'Country you want to study / work / live in', '', COUNTRIES],
]

// Dropdown that keeps a value saved earlier as free text (matched ignoring capitals, else shown as is).
function Choice({ value, options, onChange }) {
  const match = options.find((o) => o.toLowerCase() === (value || '').trim().toLowerCase())
  const current = match ?? value
  const list = current && !match ? [current, ...options] : options
  return (
    <select value={current || ''} onChange={(e) => onChange(e.target.value)}>
      <option value="">— choose —</option>
      {list.map((o) => <option key={o} value={o}>{o}</option>)}
    </select>
  )
}

const STEPS = ['Account', 'Personal details', 'Period & auto-book']

export default function AutoBook({ search, onClose }) {
  const { refresh, toast } = useLive()
  const [step, setStep] = useState(0)
  const [p, setP] = useState(null)
  const [password, setPassword] = useState('')
  const [extraText, setExtraText] = useState('')
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')

  useEffect(() => {
    api.get(`/api/searches/${search.id}/booking`).then((d) => {
      setP({ ...d, details: d.details ?? {} })
      setExtraText(Object.entries(d.details?.extra ?? {}).map(([k, v]) => `${k} = ${v}`).join('\n'))
    }).catch((e) => setErr(e.message))
  }, [search.id])

  if (!p) return <Modal title={`Auto-book · ${search.city}`} onClose={onClose}><div className="empty">{err || 'Loading…'}</div></Modal>

  const set = (k, v) => setP((x) => ({ ...x, [k]: v }))
  const setD = (k, v) => setP((x) => ({ ...x, details: { ...x.details, [k]: v } }))
  const extra = Object.fromEntries(extraText.split('\n').map((l) => l.split('=')).filter((a) => a.length >= 2)
    .map(([k, ...v]) => [k.trim(), v.join('=').trim()]).filter(([k, v]) => k && v))

  const save = async (enabled = p.enabled) => {
    setErr('')
    const saved = await api.put(`/api/searches/${search.id}/booking`, {
      enabled, email: p.email, password: password || null, details: p.details, extra,
      date_from: p.date_from || null, date_to: p.date_to || null, accept_terms: p.accept_terms,
    })
    setPassword('')
    setP({ ...saved, details: saved.details ?? {} })
    refresh()
    return saved
  }
  const run = async (name, fn) => {
    setBusy(name); setErr('')
    try { await fn() } catch (e) { setErr(e.message) } finally { setBusy('') }
  }
  const testLogin = () => run('login', async () => {
    await save()
    const r = await api.post(`/api/searches/${search.id}/booking/test-login`)
    toast(r.message)
    setP((x) => ({ ...x, login_ok_at: new Date().toISOString() }))
  })
  const finish = (enabled) => run('save', async () => {
    await save(enabled)
    toast(enabled ? `Auto-book ON for ${search.city}` : 'Saved')
    onClose()
  })

  return (
    <Modal title={`Auto-book · ${search.city}, ${search.country}`} onClose={onClose} footer={<>
      {step > 0 && <button onClick={() => setStep(step - 1)}>← Back</button>}
      <div className="spacer" style={{ flex: 1 }} />
      {step < 2 && <button className="primary" onClick={() => run('save', async () => { await save(); setStep(step + 1) })}>Save & next →</button>}
      {step === 2 && <>
        <button disabled={!!busy} onClick={() => finish(false)}>Save (auto-book OFF)</button>
        <button className="primary" disabled={!!busy} onClick={() => finish(true)}>Save & turn auto-book ON</button>
      </>}
    </>}>
      <div className="tabs" style={{ marginBottom: 14 }}>
        {STEPS.map((s, i) => <button key={s} className={i === step ? 'sm on' : 'sm'} onClick={() => setStep(i)}>{i + 1}. {s}</button>)}
        <div className="spacer" style={{ flex: 1 }} />
        <Badge pair={bookingBadge(p.enabled ? p.status : p.status && p.status !== 'idle' ? p.status : 'off')} />
      </div>

      {step === 0 && <>
        <p className="small">Your British Council IELTS account (the one you use on ieltsregistration.britishcouncil.org).
          Stored encrypted on this computer. <b>Test login</b> logs in once in the scraper's Chrome, so a booking
          doesn't lose seconds on the login page.</p>
        <div className="form-grid">
          <label className="field">E-mail
            <input type="email" value={p.email} onChange={(e) => set('email', e.target.value)} autoComplete="off" />
          </label>
          <label className="field">Password {p.password_set && <span className="small">(saved — leave empty to keep)</span>}
            <input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
                   placeholder={p.password_set ? '••••••••' : ''} autoComplete="new-password" />
          </label>
          <div className="full row">
            <button disabled={!!busy || !p.email || (!password && !p.password_set)} onClick={testLogin}>
              {busy === 'login' ? 'Logging in… (Chrome opens)' : 'Test login'}</button>
            {p.login_ok_at && <span className="badge good">✔ login OK {new Date(p.login_ok_at).toLocaleString('en-GB')}</span>}
          </div>
        </div>
      </>}

      {step === 1 && <>
        <p className="small">Used to fill the booking forms (matched by each field's label). Fields already filled
          from your IELTS account are kept. Leave empty what you don't want the bot to type.</p>
        <div className="form-grid">
          {PERSONAL.map(([k, label, ph, type]) => (
            <label key={k} className="field">{label}
              {Array.isArray(type)
                ? <Choice value={p.details[k] ?? ''} options={type} onChange={(v) => setD(k, v)} />
                : <input type={type || 'text'} value={p.details[k] ?? ''} placeholder={ph} onChange={(e) => setD(k, e.target.value)} />}
            </label>
          ))}
          <div className="full" style={{ marginTop: 6 }}><b>Test-taker profile</b> <span className="small">(the site's "Your profile" questions)</span></div>
          {TT_PROFILE.map(([k, label, ph, type]) => (
            <label key={k} className="field">{label}
              {Array.isArray(type)
                ? <Choice value={p.details[k] ?? ''} options={type} onChange={(v) => setD(k, v)} />
                : <input value={p.details[k] ?? ''} placeholder={ph} onChange={(e) => setD(k, e.target.value)} />}
            </label>
          ))}
          <label className="field full">Extra answers — one per line: <code>words of the question = answer</code>
            <textarea rows={4} value={extraText} onChange={(e) => setExtraText(e.target.value)}
                      placeholder={'taken IELTS before = No\nreason for taking = Higher education\nlevel of education = Bachelor'} />
            <span className="small">When the bot stops on a question it doesn't know, the notification names it: add it here.</span>
          </label>
        </div>
      </>}

      {step === 2 && <>
        <p className="small">When a check finds dates, the bot books <b>the first (closest) session inside this period that
          has a Speaking test</b>, immediately, in the same Chrome window — then stops at the <b>payment page</b> and rings:
          you pay there yourself. It never enters card details.</p>
        <div className="form-grid">
          <label className="field">Book from
            <input type="date" value={p.date_from ?? ''} onChange={(e) => set('date_from', e.target.value)} />
          </label>
          <label className="field">to
            <input type="date" value={p.date_to ?? ''} onChange={(e) => set('date_to', e.target.value)} />
          </label>
          <label className="field full">
            <span className="check"><input type="checkbox" checked={p.accept_terms} onChange={(e) => set('accept_terms', e.target.checked)} />
              I accept the British Council booking terms: the bot may tick the terms / declaration boxes for me
              (marketing boxes are never ticked).</span>
          </label>
        </div>
        {p.last_message && <div className="alert-box info" style={{ marginTop: 12 }}>Last booking: {p.last_message}</div>}
      </>}

      {err && <div className="alert-box bad" style={{ marginTop: 12 }}>{err}</div>}
    </Modal>
  )
}

// Small summary + button for a search card.
export function AutoBookBadge({ search, onOpen }) {
  const b = search.booking
  return (
    <span className="row">
      <Badge pair={bookingBadge(b?.enabled ? b.status : b?.status && b.status !== 'idle' ? b.status : 'off')} />
      {b?.enabled && b.date_from && <span className="small">{b.date_from} → {b.date_to}</span>}
      <button className="sm" onClick={onOpen}>⚡ Auto-book</button>
    </span>
  )
}
