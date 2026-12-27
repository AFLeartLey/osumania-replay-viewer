import { patternRows } from './pattern-rows.js';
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
    return esc(an.pattern_clusters?.map((c) => c.name + ' ' + c.share + '%').join('，') || '暂无键型数据');
  const { modeTag, category, clusters, extra } = patterns;
  const rows = patternRows(clusters)
    .map(
      (row) => `
    <div class="pattern"><div><strong>${esc(row.name)}</strong><span><i style="width:${row.width}%"></i></span></div>
    <p class="hint">${esc(row.types)}</p></div>`,
    )
    .join('');
  return `<div class="badges"><span>模式 · ${esc(modeTag)}</span><span>分类 · ${esc(category)}</span></div>
    ${rows}${extra.lnChordjackRepeats > 0 ? `<p class="hint">LN Chordjack（本工具额外统计）· ${extra.lnChordjackRepeats} 组</p>` : ''}`;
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
  let note = report?.truncated ? '已检查前 64 种情况。' : '';
  if (!report) note += '可检查输入空档内是否可能漏记一次短按。';
  else if (!candidates.length) note += '未找到能同时复现判定、连击和总分的短按。';
  else if (report.sample_ms != null) {
    note += '根据血量和按键帧推测，未使用录制成绩。';
    if (candidates.length > 1) note += '多种补按的计分相同，无法确定实际按键列。';
  } else if (report.prediction?.score === replay.score && report.prediction.max_combo === replay.max_combo) {
    note += '根据判定数和按键间隔推算的分数与最大连击与记录吻合。';
    if (report.prediction.alternatives > 1)
      note += report.prediction.alternatives + ' 种补按的逐事件计分相同，无法确定实际按键。';
  } else note += '候选已用录制总分和连击筛选。';
  if (choice != null) note += '原始模拟为 ' + nf(review.raw_score) + ' 分。';
  const options = candidates.map((h) => '第 ' + h.column + ' 列，' + fmt(h.resume_ms, 3));
  options.push('不补按，使用原始输入');
  return `<section class="s warnbox"><h2>${candidates.length ? '有一次按键可能漏录' : '输入空档'}</h2><p>${esc(note)}</p>
    ${report ? '' : '<button class="btn" data-act="probe">检查输入空档</button>'}
    ${
      !candidates.length
        ? ''
        : options
            .map((text, i) => {
              const value = i === candidates.length ? null : i;
              return `<label class="opt"><input type="radio" name="tap" value="${value}" ${choice === value ? 'checked' : ''}>${esc(text)}</label>`;
            })
            .join('') + '<p class="hint">预览和导出都会使用所选项，回放文件不会改动。</p>'
    }</section>`;
}

function combo(rep) {
  const max = rep.combo_score_max;
  const value = rep.recorded_combo_score ?? rep.combo_score;
  if (!max) return 'ScoreV1 没有固定的连击总分，因此不显示获取率。';
  return `连击分 ${nf(value)} / ${nf(max)}（${rep.recorded_combo_score != null ? '回放反推' : '模拟'}），获取率 ${((value * 100) / max).toFixed(2)}%`;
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
    : `<section class="s warnbox"><h2>模拟结果与回放记录不同</h2><p>时间轴上的判定来自模拟，可能与实际有出入。</p>
        <table><tr><th></th><th>记录</th><th>模拟</th></tr><tr><th>分数</th><td>${nf(rep.score)}</td><td>${nf(rep.simulated_score)}</td></tr><tr><th>准度</th><td>${rep.accuracy.toFixed(2)}%</td><td>${rep.simulated_accuracy.toFixed(2)}%</td></tr><tr><th>最大连击</th><td>${rep.max_combo}</td><td>${simCombo}</td></tr></table></section>`;
  return `<section class="s"><div class="hero"><div class="grade">${esc(rep.grade.replace(/^XH?$/, 'SS').replace('SH', 'S'))}</div><div><div class="big">${nf(rep.score)}</div><div class="dim">${esc(rep.username)}，${esc(rep.mods_text)}</div></div></div>
      <dl class="trio"><div><dt>准度</dt><dd>${rep.accuracy.toFixed(2)}%</dd></div><div><dt>最大连击</dt><dd>${rep.max_combo}x</dd></div><div><dt>PP</dt><dd>${rep.simulated_pp.toFixed(1)}</dd></div><div><dt>UR</dt><dd>${rep.simulated_ur.toFixed(2)}</dd></div></dl></section>
      ${notice}${inputReview(S)}
      <section class="s"><h2>判定 <small>点选后标在时间轴上</small></h2>
        ${same ? '' : '<div class="jrow jhead"><span></span><span></span><span></span><span class="n">模拟</span><span class="n">记录</span></div>'}
        ${KINDS.map(([k, l]) => `<div class="jrow ${on.has(k) ? 'on' : ''}"><input type="color" data-color="${k}" value="${color[k]}" title="更改${l}的颜色"><button data-kind="${k}" aria-pressed="${on.has(k)}"><span class="lab">${l}</span><span><span class="bar" style="display:${cnt(k) ? 'block' : 'none'};width:${(cnt(k) / max) * 100}%;background:${color[k]}"></span></span><span class="n">${cnt(k)}</span><span class="n dim">${same || k === 'break' ? '' : rep.hits[HIT[k]]}</span></button></div>`).join('')}</section>
      <section class="s"><h2>已标出 ${marks.length} 处 <small>点击从前 1 秒开始看</small></h2>${
        marks
          .slice(0, 40)
          .map(
            (m) =>
              `<button class="mark" data-seek="${m[0] - 1000}"><i style="background:${tickColor(m)}"></i><time>${fmt(m[0], 2)}</time><span>${label(m)}</span><span class="dim">第 ${m[3]} 列</span></button>`,
          )
          .join('') || '<p class="dim">在上面选择要查看的判定。</p>'
      }${marks.length > 40 ? `<p class="hint">还有 ${marks.length - 40} 处，用 [ 和 ] 逐个查看。</p>` : ''}</section>
      <section class="s"><h2>连击</h2><p>${rep.combo_segments.map((n) => n + 'x').join('，')}</p><p class="hint">${combo(rep)}</p></section>
      <details class="s" id="mapd" ${st.mapOpen ? 'open' : ''}><summary>谱面分析</summary>
        <dl class="kv"><div><dt>段位</dt><dd>${esc(an.dan?.label || an.dan?.rc_label || '—')}</dd></div><div><dt>Sunny</dt><dd>★ ${an.sunny_sr}</dd></div><div><dt>官方 SR</dt><dd>★ ${an.star_rating}</dd></div><div><dt>OD</dt><dd>${bm.od}</dd></div><div><dt>单点 / 长条</dt><dd>${bm.normal_count} / ${bm.hold_count}</dd></div><div><dt>每秒物件</dt><dd>${an.avg_nps}，峰值 ${an.peak_nps}</dd></div><div><dt>BPM</dt><dd>${an.bpm_min} – ${an.bpm_max}</dd></div><div><dt>变速点</dt><dd>${an.sv_count}</dd></div><div><dt>长条比例</dt><dd>${an.ln_ratio}%</dd></div><div><dt>综合</dt><dd>${an.overall}</dd></div></dl>
        <p style="margin:14px 0 4px;font-weight:600">键型</p><div id="patterns">${patternMarkup(an)}</div>
        <p style="margin:14px 0 4px;font-weight:600">技能</p>${Object.entries(an.skills)
          .map(
            ([k, v]) =>
              `<div class="sk"><span>${esc(k)}</span><span><i style="display:block;width:${(v / Math.max(1, ...Object.values(an.skills))) * 100}%"></i></span><b>${v.toFixed(1)}</b></div>`,
          )
          .join('')}
        <p style="margin-top:12px"><button class="btn lockable" data-act="beatmap">更换谱面</button></p></details>`;
}
