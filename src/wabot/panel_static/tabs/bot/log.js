import '/core/status.js';  // runs before this file (load order, ADR 0004)
import { $ } from '/core/i18n.js';
import { api } from '/core/dom.js';
export { refreshLog, resetLog };

// One request at a time, and an answer from before the log was opened again (logGen) is
// dropped: it would append to the fresh log with the old offset (audit 4, C-4).
let logOffset = null, logFile = null, logGen = 0, logBusy = false;
// The log tab opened again, or a logout: a fresh log.
function resetLog() {
  logGen++; logBusy = false; logOffset = null; logFile = null;
}
async function refreshLog() {
  if (logBusy) return;
  logBusy = true;
  const gen = ++logGen;
  let data;
  try { data = await api('/api/logs' + (logOffset === null ? '' : '?offset=' + logOffset + (logFile ? '&file=' + encodeURIComponent(logFile) : ''))); }
  finally { if (gen === logGen) logBusy = false; }
  if (gen !== logGen) return;
  const log = $('#log');
  if (data.reset) log.textContent = '';
  if (data.text) {
    log.textContent += data.text;
    if (log.textContent.length > 400000) log.textContent = log.textContent.slice(-300000);
    if ($('#follow').checked) log.scrollTop = log.scrollHeight;
  }
  logOffset = data.offset;
  logFile = data.file || null;
}
