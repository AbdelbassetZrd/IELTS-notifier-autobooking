// Looping alarm made with the Web Audio API (no sound file needed).
// Browsers only allow audio after a user click, so `unlock()` must run from a click handler.
let ctx = null
let timer = null

export function audioReady() {
  return ctx !== null && ctx.state === 'running'
}

export async function unlock() {
  if (!ctx) ctx = new (window.AudioContext || window.webkitAudioContext)()
  if (ctx.state !== 'running') await ctx.resume()
  return audioReady()
}

function beep(at, freq, dur) {
  const osc = ctx.createOscillator()
  const gain = ctx.createGain()
  osc.type = 'square'
  osc.frequency.value = freq
  gain.gain.setValueAtTime(0.0001, at)
  gain.gain.exponentialRampToValueAtTime(0.25, at + 0.02)
  gain.gain.exponentialRampToValueAtTime(0.0001, at + dur)
  osc.connect(gain).connect(ctx.destination)
  osc.start(at)
  osc.stop(at + dur + 0.05)
}

function pattern() {
  if (!audioReady()) return
  const t = ctx.currentTime
  ;[0, 0.25, 0.5].forEach((d, i) => beep(t + d, i === 2 ? 1320 : 880, 0.18))
}

export function startAlarm() {
  if (timer) return
  pattern()
  timer = setInterval(pattern, 1600)
}

export function stopAlarm() {
  clearInterval(timer)
  timer = null
}

export function alarmPlaying() {
  return timer !== null
}
