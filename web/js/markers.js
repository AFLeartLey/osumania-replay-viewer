import { t as tr } from './i18n.js';
import { $, clamp, fmt, toast } from './ui.js';
export const KINDS = [
  ['break', 'break', '#ff8a5c'],
  ['miss', 'MISS', '#ff4359'],
  ['50', '50', '#c58fff'],
  ['100', '100', '#56b6ff'],
  ['200', '200', '#54d696'],
  ['300', '300', '#ffc744'],
  ['300g', 'MAX', '#62dae8'],
];
export const HIT = { miss: 'miss', 50: '50', 100: '100', 200: 'katu', 300: '300', '300g': 'geki' };
const TICK = { break: 1, miss: 1, 50: 0.8, 100: 0.66, 200: 0.5, 300: 0.36, '300g': 0.24 };

export const on = new Set(),
  color = {};
let saved;
try {
  saved = JSON.parse(localStorage.getItem('markerOptions'));
} catch {}
for (const [key, , fallback] of KINDS) {
  if (saved?.[key]?.enabled ?? ['break', 'miss', '50', '100'].includes(key)) on.add(key);
  const value = saved?.[key]?.color;
  color[key] = /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
}

export function saveMarkers() {
  const options = KINDS.map(([key]) => [key, { enabled: on.has(key), color: color[key] }]);
  localStorage.setItem('markerOptions', JSON.stringify(Object.fromEntries(options)));
}
export const shown = (m) => on.has(m[1]) || (m[2] && on.has('break'));
export const tickColor = (m) => color[on.has(m[1]) ? m[1] : 'break'];
export const label = (m) => {
  const n = m[1] === 'break' ? tr('break') : KINDS.find((k) => k[0] === m[1])?.[1] || m[1];
  return m[2] && m[1] !== 'miss' && m[1] !== 'break' ? n + ' · ' + tr('break') : n;
};

export function createTimeline(st, player, changed) {
  const { seek } = player;
  let T0,
    T1,
    GE,
    S,
    an,
    marks = [];
  const X = (t) => ((t - T0) / (T1 - T0)) * 100;

  function load(session) {
    S = session;
    if (!S) return;
    T0 = st.min;
    T1 = st.max;
    GE = S.timeline.gameplay_end_ms;
    an = S.analysis;
    $('#total').textContent = '/ ' + fmt(T1, 3);
    timeline();
  }
  function timeline() {
    if (!S) return;
    marks = S.markers.filter(shown);
    const c = $('#tl'),
      d = devicePixelRatio || 1,
      w = c.clientWidth,
      h = c.clientHeight;
    if (!w) return;
    c.width = w * d;
    c.height = h * d;
    const g = c.getContext('2d'),
      css = getComputedStyle(document.documentElement),
      v = (n) => css.getPropertyValue('--' + n).trim(),
      x = (t) => ((t - T0) / (T1 - T0)) * w;
    g.scale(d, d);
    g.fillStyle = v('surface');
    g.beginPath();
    g.roundRect(0, 0, w, 54, 4);
    g.fill();
    g.save();
    g.clip();
    const N = an.timeline || [];
    if (N.length) {
      const mx = N.reduce((v, p) => Math.max(v, p.nps), 1);
      g.beginPath();
      g.moveTo(x(N[0].t), 54);
      N.forEach((p) => g.lineTo(x(p.t), 54 - (p.nps / mx) * 28));
      g.lineTo(x(N.at(-1).t), 54);
      g.fillStyle = v('line2');
      g.fill();
    }
    g.fillStyle = v('raised');
    g.fillRect(x(GE), 0, w, 54);
    g.restore();
    g.font = '11px OMSans, sans-serif';
    g.fillStyle = v('ink2');
    g.textBaseline = 'middle';
    if (w - x(GE) > g.measureText(tr('results')).width + 12) g.fillText(tr('results'), x(GE) + 10, 27);
    for (const m of [...marks].sort((a, b) => TICK[a[1]] - TICK[b[1]])) {
      g.fillStyle = tickColor(m);
      const H = 54 * (m[2] ? 1 : TICK[m[1]]);
      g.fillRect(x(m[0]) - 1.25, 0, 2.5, H);
    }
    g.fillStyle = v('ink2');
    g.textBaseline = 'alphabetic';
    const step = [1, 2, 5, 10, 15, 30, 60].find((s) => w / ((T1 - T0) / 1000 / s) > 70) || 60;
    for (let s = Math.ceil(T0 / 1000 / step) * step; s * 1000 <= T1; s += step) {
      const q = x(s * 1000);
      if (q < w - 26) g.fillText(fmt(s * 1000).slice(0, -2), q + 3, 68);
      g.fillRect(q, 56, 1, 13);
    }
    drawClip();
  }
  function drawClip() {
    const k = st.clip || [T0, T1];
    $('#timeline').classList.toggle('clip', !!st.clip);
    $('#gripL').style.left = X(k[0]) + '%';
    $('#gripR').style.left = X(k[1]) + '%';
    [$('#gripL'), $('#gripR')].forEach((grip, i) => {
      grip.ariaValueText = fmt(k[i], 3);
      grip.ariaValueNow = k[i];
      grip.ariaValueMin = i ? k[0] + 1 : T0;
      grip.ariaValueMax = i ? T1 : k[1] - 1;
    });
    $('#shadeL').style.cssText = `left:0;width:${X(k[0])}%`;
    $('#shadeR').style.cssText = `left:${X(k[1])}%;right:0`;
  }
  function setClip(i, t) {
    if (st.locked || !S) return;
    const c = [...(st.clip || [T0, T1])];
    c[i] = Math.round(i ? clamp(t, c[0] + 1, T1) : clamp(t, T0, c[1] - 1));
    st.clip = c;
    drawClip();
    changed();
  }
  const tlT = (e) => {
    const r = $('#timeline').getBoundingClientRect();
    return T0 + clamp((e.clientX - r.left) / r.width, 0, 1) * (T1 - T0);
  };
  $('#timeline').onpointerdown = (e) => {
    const grip = e.target.closest('.grip');
    if (!S || st.locked) return;
    e.preventDefault();
    const tl = $('#timeline');
    document.activeElement?.blur();
    tl.setPointerCapture(e.pointerId);
    $('#tip').hidden = true;
    const go = (ev) => {
      const t = tlT(ev);
      if (grip) {
        const index = grip.id === 'gripR' ? 1 : 0;
        setClip(index, t);
        seek(st.clip[index]);
      } else seek(ev === e ? (nearby(t, tl.clientWidth)?.[0] ?? t) : t);
    };
    const was = st.playing;
    if (was) player.pause();
    if (!grip) go(e);
    const mv = (ev) => go(ev);
    tl.addEventListener('pointermove', mv);
    tl.addEventListener(
      'lostpointercapture',
      () => {
        tl.removeEventListener('pointermove', mv);
        if (was && st.t < st.max) player.play();
      },
      { once: true },
    );
  };
  $('#timeline').addEventListener('pointermove', (e) => {
    if (!S || e.buttons) return;
    const r = $('#timeline').getBoundingClientRect(),
      t = tlT(e),
      tip = $('#tip'),
      near = nearby(t, r.width);
    tip.hidden = false;
    tip.textContent = near
      ? `${fmt(near[0], 3)}  ${label(near)} · ${tr('column', { n: near[3] })}`
      : t >= GE
        ? `${fmt(t)}  ${tr('results')}`
        : fmt(t);
    tip.style.left = clamp(e.clientX - r.left, tip.offsetWidth / 2, r.width - tip.offsetWidth / 2) + 'px';
  });
  $('#timeline').onpointerleave = () => ($('#tip').hidden = true);
  const jump = (d) => {
    const m = marks;
    if (!m.length) return toast(tr('noMarkers'));
    const n = d > 0 ? m.find((e) => e[0] > st.t) || m[0] : m.findLast((e) => e[0] < st.t) || m.at(-1);
    seek(n[0]);
  };

  function nearby(t, w) {
    let closest,
      distance = (5 * (T1 - T0)) / w;
    for (const mark of marks) {
      const delta = Math.abs(mark[0] - t);
      if (delta < distance) {
        closest = mark;
        distance = delta;
      }
      if (mark[0] > t + distance) break;
    }
    return closest;
  }
  new ResizeObserver(timeline).observe($('#timeline'));
  document.fonts.ready.then(timeline);
  return { load, setClip, jump, draw: timeline };
}
