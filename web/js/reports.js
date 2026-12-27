import { t as tr } from './i18n.js';
import { patternName, patternRows } from './pattern-rows.js';
import { $, fmt, nf, esc } from './ui.js';
import { KINDS, HIT, on, color, shown, tickColor, label } from './markers.js';

let worker, patterns;
export function analyse(session) {
  worker?.terminate();
  patterns = null;
  if (!session) return;
  const current = (worker = new Worker(new URL('./pattern-worker.js', import.meta.url), { type: 'module' }));
  function finish(data) {
    if (current !== worker) return;
    patterns = data;
    if ($('#patterns')) $('#patterns').innerHTML = patternMarkup(session.analysis);
    current.terminate();
  }
  worker.onmessage = (e) => finish(e.data);
  worker.onerror = () => finish(null);
  worker.postMessage({ digest: session.beatmap.md5, rate: session.timeline.clock_rate });
}

function patternMarkup(an) {
  if (!patterns)
    return esc(an.pattern_clusters?.map((c) => patternName(c.name) + ' ' + c.share + '%').join(' · ') || tr('noPatterns'));
  const { modeTag, category, clusters, extra } = patterns;
  const rows = patternRows(clusters)
    .map(
      (row) => `
    <div class="pattern"><div><strong>${esc(row.name)}</strong><span><i style="width:${row.width}%"></i></span></div>
    <p class="hint">${esc(row.types)}</p></div>`,
    )
    .join('');
  return `<div class="badges"><span>${tr('mode')} · ${esc(patternName(modeTag))}</span><span>${tr('category')} · ${esc(patternName(category))}</span></div>
    ${rows}${extra.lnChordjackRepeats > 0 ? `<p class="hint">${tr('lnRepeat', { n: extra.lnChordjackRepeats })}</p>` : ''}`;
}

export function differs(rep) {
  return (
    !rep.counts_match ||
    !rep.combo_match ||
    rep.score !== rep.simulated_score ||
    Number(rep.accuracy.toFixed(2)) !== rep.simulated_accuracy
  );
}

function inputReview({ input_review: review, replay }) {
  if (!review?.available) return '';
  const { report, choice } = review;
  const candidates = report?.hypotheses || [];
  const notes = report?.truncated ? [tr('truncated')] : [];
  if (!report) notes.push(tr('probeHint'));
  else if (!candidates.length) notes.push(tr('probeNone'));
  else if (report.sample_ms != null) {
    notes.push(tr('probeHp'));
    if (candidates.length > 1) notes.push(tr('probeMany'));
  } else if (report.prediction?.score === replay.score && report.prediction.max_combo === replay.max_combo) {
    notes.push(tr('probeMatch'));
    if (report.prediction.alternatives > 1)
      notes.push(tr('alternatives', { n: report.prediction.alternatives }));
  } else notes.push(tr('filtered'));
  if (choice != null) notes.push(tr('raw', { n: nf(review.raw_score) }));
  const options = candidates.map((h) => tr('column', { n: h.column }) + ' · ' + fmt(h.resume_ms, 3));
  options.push(tr('original'));
  return `<section class="s warnbox"><h2>${candidates.length ? tr('missingTap') : tr('gap')}</h2><p>${esc(notes.join(' '))}</p>
    ${report ? '' : `<button class="btn" data-act="probe">${tr('probe')}</button>`}
    ${
      !candidates.length
        ? ''
        : options
            .map((text, i) => {
              const value = i === candidates.length ? null : i;
              return `<label class="opt"><input type="radio" name="tap" value="${value}" ${choice === value ? 'checked' : ''}>${esc(text)}</label>`;
            })
            .join('') + `<p class="hint">${tr('probeInfo')}</p>`
    }</section>`;
}

function combo(rep) {
  const max = rep.combo_score_max;
  const value = rep.recorded_combo_score ?? rep.combo_score;
  if (!max) return tr('v1');
  return tr('comboInfo', {
    value: nf(value), max: nf(max), source: rep.recorded_combo_score != null ? tr('derived') : tr('sim'),
    ratio: ((value * 100) / max).toFixed(2),
  });
}

export function score(S, st) {
  const { beatmap: bm, analysis: an, replay: rep } = S;
  const same = rep.counts_match;
  const cnt = (k) =>
    k === 'break' ? S.markers.filter((m) => m[2]).length : S.markers.filter((m) => m[1] === k).length;
  const max = Math.max(1, ...KINDS.map((k) => cnt(k[0])));
  const marks = S.markers.filter(shown);
  const simCombo = rep.combo_segments.reduce((max, n) => Math.max(max, n), 0);
  const notice = !differs(rep)
    ? ''
    : `<section class="s warnbox"><h2>${tr('mismatch')}</h2><p>${tr('mismatchHint')}</p>
        <table><tr><th></th><th>${tr('recorded')}</th><th>${tr('sim')}</th></tr><tr><th>${tr('points')}</th><td>${nf(rep.score)}</td><td>${nf(rep.simulated_score)}</td></tr><tr><th>${tr('accuracy')}</th><td>${rep.accuracy.toFixed(2)}%</td><td>${rep.simulated_accuracy.toFixed(2)}%</td></tr><tr><th>${tr('maxCombo')}</th><td>${rep.max_combo}</td><td>${simCombo}</td></tr></table></section>`;
  return `<section class="s"><div class="hero"><div class="grade">${esc(rep.grade.replace(/^XH?$/, 'SS').replace('SH', 'S'))}</div><div><div class="big">${nf(rep.score)}</div><div class="dim">${esc(rep.username)} · ${esc(rep.mods_text)}</div></div></div>
      <dl class="trio"><div><dt>${tr('accuracy')}</dt><dd>${rep.accuracy.toFixed(2)}%</dd></div><div><dt>${tr('maxCombo')}</dt><dd>${rep.max_combo}x</dd></div><div><dt>PP</dt><dd>${rep.simulated_pp.toFixed(1)}</dd></div><div><dt>UR</dt><dd>${rep.simulated_ur.toFixed(2)}</dd></div></dl></section>
      ${notice}${inputReview(S)}
      <section class="s"><h2>${tr('judgements')} <small>${tr('markHint')}</small></h2>
        ${same ? '' : `<div class="jrow jhead"><span></span><span></span><span></span><span class="n">${tr('sim')}</span><span class="n">${tr('recorded')}</span></div>`}
        ${KINDS.map(([k, l]) => `<div class="jrow ${on.has(k) ? 'on' : ''}"><input type="color" data-color="${k}" value="${color[k]}" title="${tr('color', { kind: k === 'break' ? tr('break') : l })}"><button data-kind="${k}" aria-pressed="${on.has(k)}"><span class="lab">${k === 'break' ? tr('break') : l}</span><span><span class="bar" style="display:${cnt(k) ? 'block' : 'none'};width:${(cnt(k) / max) * 100}%;background:${color[k]}"></span></span><span class="n">${cnt(k)}</span><span class="n dim">${same || k === 'break' ? '' : rep.hits[HIT[k]]}</span></button></div>`).join('')}</section>
      <section class="s"><h2>${tr('marked', { n: marks.length })} <small>${tr('seekHint')}</small></h2>${
        marks
          .slice(0, 40)
          .map(
            (m) =>
              `<button class="mark" data-seek="${m[0] - 1000}"><i style="background:${tickColor(m)}"></i><time>${fmt(m[0], 2)}</time><span>${label(m)}</span><span class="dim">${tr('column', { n: m[3] })}</span></button>`,
          )
          .join('') || `<p class="dim">${tr('selectKind')}</p>`
      }${marks.length > 40 ? `<p class="hint">${tr('more', { n: marks.length - 40 })}</p>` : ''}</section>
      <section class="s"><h2>${tr('combo')}</h2><p>${rep.combo_segments.map((n) => n + 'x').join(' · ')}</p><p class="hint">${combo(rep)}</p></section>
      <details class="s" id="mapd" ${st.mapOpen ? 'open' : ''}><summary>${tr('analysis')}</summary>
        <dl class="kv"><div><dt>${tr('dan')}</dt><dd>${esc(an.dan?.label || an.dan?.rc_label || '—')}</dd></div><div><dt>Sunny</dt><dd>★ ${an.sunny_sr}</dd></div><div><dt>${tr('official')}</dt><dd>★ ${an.star_rating}</dd></div><div><dt>OD</dt><dd>${bm.od}</dd></div><div><dt>${tr('notes')}</dt><dd>${bm.normal_count} / ${bm.hold_count}</dd></div><div><dt>${tr('nps')}</dt><dd>${an.avg_nps} · ${tr('peak')} ${an.peak_nps}</dd></div><div><dt>BPM</dt><dd>${an.bpm_min} – ${an.bpm_max}</dd></div><div><dt>${tr('sv')}</dt><dd>${an.sv_count}</dd></div><div><dt>${tr('lnRatio')}</dt><dd>${an.ln_ratio}%</dd></div><div><dt>${tr('overall')}</dt><dd>${an.overall}</dd></div></dl>
        <p style="margin:14px 0 4px;font-weight:600">${tr('patterns')}</p><div id="patterns">${patternMarkup(an)}</div>
        <p style="margin:14px 0 4px;font-weight:600">${tr('skills')}</p>${Object.entries(an.skills)
          .map(
            ([k, v]) =>
              `<div class="sk"><span>${esc(patternName(k === 'ln' ? 'LN' : k[0].toUpperCase() + k.slice(1)))}</span><span><i style="display:block;width:${(v / Math.max(1, ...Object.values(an.skills))) * 100}%"></i></span><b>${v.toFixed(1)}</b></div>`,
          )
          .join('')}
        <p style="margin-top:12px"><button class="btn lockable" data-act="beatmap">${tr('changeMap')}</button></p></details>`;
}
