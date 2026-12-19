export function fmtDateTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })
}

export function fmtTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function fromNow(iso) {
  if (!iso) return '—'
  const s = Math.round((new Date(iso) - Date.now()) / 1000)
  const a = Math.abs(s)
  const txt = a < 60 ? `${a}s` : a < 3600 ? `${Math.floor(a / 60)} min ${a % 60 ? `${a % 60}s` : ''}`.trim() : `${Math.round(a / 3600)} h`
  return s >= 0 ? `in ${txt}` : `${txt} ago`
}

const RESULT = {
  available: ['Dates available', 'good'],
  none: ['No dates', 'muted'],
  no_speaking: ['Dates, but no Speaking', 'warn'],
  blocked: ['Blocked', 'bad'],
  layout: ['Page changed', 'warn'],
  not_found: ['City not offered', 'bad'],
  error: ['Error', 'bad'],
  browser: ['Chrome error', 'bad'],
  running: ['Checking…', 'accent'],
}
export function resultBadge(status) {
  if (!status) return ['Not checked yet', 'muted']
  return RESULT[status] ?? [status, 'muted']
}

export const isBlockPause = (w) => w?.state === 'paused' && /block/i.test(w.pause_reason ?? '')

const SEARCH_STATUS = { running: ['Running', 'good'], stopped: ['Stopped', 'muted'] }
export const searchBadge = (s, worker) => {
  if (s.status === 'running' && worker?.current_search_id === s.id) return ['Checking…', 'accent']
  if (s.status === 'running' && worker?.state === 'paused')
    return [isBlockPause(worker) ? '⛔ Paused (site blocked)' : 'Paused', isBlockPause(worker) ? 'bad' : 'warn']
  return SEARCH_STATUS[s.status] ?? [s.status, 'muted']
}

export const nextCheckText = (s, worker) => {
  if (s.status !== 'running') return '—'
  if (worker?.current_search_id === s.id) return 'now'
  if (worker?.state === 'paused') return worker.paused_until ? `after pause (${fromNow(worker.paused_until)})` : 'paused until Resume'
  if (!s.next_check_at || new Date(s.next_check_at) <= Date.now()) return 'soon'
  return fromNow(s.next_check_at)
}

const WORKER = { idle: ['Idle', 'muted'], checking: ['Checking…', 'good'], booking: ['⚡ BOOKING…', 'accent'], loading: ['Loading list…', 'accent'], paused: ['Paused', 'warn'], stopped: ['Stopped', 'bad'] }
export const workerBadge = (s) => WORKER[s] ?? [s ?? 'Offline', 'bad']

const BOOKING = {
  off: ['Auto-book OFF', 'muted'],
  idle: ['⚡ Auto-book ON', 'accent'],
  booking: ['⚡ Booking…', 'accent'],
  booked: ['✅ Booked', 'good'],
  payment_pending: ['💳 Pay now in Chrome', 'warn'],
  needs_action: ['⚠ Finish in Chrome', 'warn'],
  uncertain: ['❓ Check by hand', 'bad'],
  login_failed: ['Login refused', 'bad'],
  failed: ['Failed', 'bad'],
}
export const bookingBadge = (s) => BOOKING[s] ?? [s, 'muted']

const ATTEMPT = {
  running: ['Booking…', 'accent'],
  booked: ['✅ Booked', 'good'],
  payment_pending: ['💳 Seat held — pay in Chrome', 'warn'],
  needs_action: ['⚠ Needed you', 'warn'],
  uncertain: ['❓ Uncertain', 'bad'],
  slot_gone: ['Slot taken first', 'muted'],
  login_failed: ['Login refused', 'bad'],
  failed: ['Failed', 'bad'],
}
export const attemptBadge = (s) => ATTEMPT[s] ?? [s, 'muted']

// "every 60s" or "slowed: same dates 3× → every 7 min"
export const paceText = (s) => s.same_streak > 0
  ? `slowed: same dates ${s.same_streak}× → every ${Math.round(s.effective_interval_s / 60)} min`
  : `every ${s.interval_s}s`
