export const $ = (s) => document.querySelector(s),
  $$ = (s) => [...document.querySelectorAll(s)];
export const esc = (s) =>
  String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
export const nf = (n) => Number(n).toLocaleString('en-US');
export const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

export function fmt(ms, digits = 1) {
  const scale = 10 ** digits;
  const ticks = Math.round((Math.abs(ms) * scale) / 1000);
  const seconds = ((ticks % (60 * scale)) / scale).toFixed(digits);
  return (
    (ms < 0 && ticks ? '-' : '') + Math.floor(ticks / (60 * scale)) + ':' + seconds.padStart(digits + 3, '0')
  );
}

export function parseTime(text) {
  const parts = /^(-?)(?:(\d+):)?(\d+(?:\.\d{1,3})?)$/.exec(text.trim());
  if (!parts || (parts[2] && +parts[3] >= 60)) return null;
  return (parts[1] ? -1 : 1) * Math.round(((+parts[2] || 0) * 60 + +parts[3]) * 1000);
}
let toastT;
export const toast = (m) => {
  const e = $('#toast');
  ($('#dlg').open ? $('#dlg') : document.body).append(e);
  e.textContent = m;
  e.classList.add('on');
  clearTimeout(toastT);
  toastT = setTimeout(() => e.classList.remove('on'), 2600);
};
export const fill = (r) => r.style.setProperty('--p', ((r.value - r.min) / (r.max - r.min)) * 100 + '%');
