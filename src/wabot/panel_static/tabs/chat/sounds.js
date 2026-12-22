import { me } from '/core/i18n.js';
import { UI } from '/tabs/map/map.js';
export { showNote, sounds };

// Sounds. A browser plays them only after the first click or key on the page, so one sound
// player is made then and kept (a new one each time stayed silent).
class SoundPlayer {
  constructor() {
    this.ctx = null;  // the AudioContext, made on the first click or key
  }
  init() {
    for (const kind of ['pointerdown', 'keydown', 'touchend']) document.addEventListener(kind, () => this.unlock(), {capture: true, passive: true});
  }
  unlock() {
    try {
      this.ctx = this.ctx || new (window.AudioContext || window.webkitAudioContext)();
      if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {});
    } catch { this.ctx = null; }
    return this.ctx;
  }
  // Sound settings, per browser (2026-12-01).
  settings() {
    const s = UI.sound || {};
    return {at: s.at !== false, alarm: s.alarm !== false, red: s.red !== false, all: !!s.all, vol: typeof s.vol === 'number' ? s.vol : 70};
  }
  tone(ctx, freq, at, length, volume, type = 'sine') {
    if (me && me.status === 'dnd') return;  // Do Not Disturb: every sound and note of the site
    volume = Math.max(0.0002, volume * this.settings().vol / 70);
    const osc = ctx.createOscillator(), gain = ctx.createGain();
    osc.type = type; osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, at);
    gain.gain.exponentialRampToValueAtTime(volume, at + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
    osc.connect(gain).connect(ctx.destination); osc.start(at); osc.stop(at + length + 0.02);
  }
  beep(times = 1) {
    const ctx = this.unlock(); if (!ctx) return;
    for (let i = 0; i < times; i++) this.tone(ctx, times > 1 ? 990 : 880, ctx.currentTime + 0.03 + i * 0.22, 0.18, 0.14);
  }
  chime() {  // @your name: two rising notes
    const ctx = this.unlock(); if (!ctx) return;
    this.tone(ctx, 784, ctx.currentTime + 0.03, 0.16, 0.16); this.tone(ctx, 1175, ctx.currentTime + 0.2, 0.28, 0.16);
  }
  softTick() {  // any new message, when turned on
    const ctx = this.unlock(); if (!ctx) return;
    this.tone(ctx, 1320, ctx.currentTime + 0.03, 0.08, 0.06);
  }
  alarm() {  // fight / help: a short siren, three times
    const ctx = this.unlock(); if (!ctx) return;
    for (let i = 0; i < 6; i++) this.tone(ctx, i % 2 ? 660 : 990, ctx.currentTime + 0.03 + i * 0.2, 0.18, 0.2, 'triangle');
  }
}
const sounds = new SoundPlayer();

async function showNote(title, options) {
  if (me && me.status === 'dnd') return;
  try {
    const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null;
    if (reg) await reg.showNotification(title, options);  // phones only allow this way
    else new Notification(title, options);
  } catch { /* no notification here */ }
}
