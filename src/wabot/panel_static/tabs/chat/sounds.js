import '/tabs/chat/chat.js';  // runs before this file (load order, ADR 0004)
import { UI } from '/tabs/map/map.js';
export { alarm, audio, beep, chime, showNote, softTick, sound };

// Sounds. A browser plays them only after the first click or key on the page, so one sound
// player is made then and kept (a new one each time stayed silent).
let audioCtx = null;
function audio() {
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
  } catch { audioCtx = null; }
  return audioCtx;
}
for (const kind of ['pointerdown', 'keydown', 'touchend']) document.addEventListener(kind, audio, {capture: true, passive: true});
// Sound settings, per browser (2026-12-01).
function sound() {
  const s = UI.sound || {};
  return {at: s.at !== false, alarm: s.alarm !== false, red: s.red !== false, all: !!s.all, vol: typeof s.vol === 'number' ? s.vol : 70};
}
function tone(ctx, freq, at, length, volume, type = 'sine') {
  volume = Math.max(0.0002, volume * sound().vol / 70);
  const osc = ctx.createOscillator(), gain = ctx.createGain();
  osc.type = type; osc.frequency.value = freq;
  gain.gain.setValueAtTime(0.0001, at);
  gain.gain.exponentialRampToValueAtTime(volume, at + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, at + length);
  osc.connect(gain).connect(ctx.destination); osc.start(at); osc.stop(at + length + 0.02);
}
function beep(times = 1) {
  const ctx = audio(); if (!ctx) return;
  for (let i = 0; i < times; i++) tone(ctx, times > 1 ? 990 : 880, ctx.currentTime + 0.03 + i * 0.22, 0.18, 0.14);
}
function chime() {  // @your name: two rising notes
  const ctx = audio(); if (!ctx) return;
  tone(ctx, 784, ctx.currentTime + 0.03, 0.16, 0.16); tone(ctx, 1175, ctx.currentTime + 0.2, 0.28, 0.16);
}
function softTick() {  // any new message, when turned on
  const ctx = audio(); if (!ctx) return;
  tone(ctx, 1320, ctx.currentTime + 0.03, 0.08, 0.06);
}
function alarm() {  // fight / help: a short siren, three times
  const ctx = audio(); if (!ctx) return;
  for (let i = 0; i < 6; i++) tone(ctx, i % 2 ? 660 : 990, ctx.currentTime + 0.03 + i * 0.2, 0.18, 0.2, 'triangle');
}
async function showNote(title, options) {
  try {
    const reg = 'serviceWorker' in navigator ? await navigator.serviceWorker.getRegistration() : null;
    if (reg) await reg.showNotification(title, options);  // phones only allow this way
    else new Notification(title, options);
  } catch { /* no notification here */ }
}
