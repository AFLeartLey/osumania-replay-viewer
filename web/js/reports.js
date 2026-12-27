const $ = id => document.getElementById(id);
const choices = JSON.parse(localStorage.getItem('reportFields') || '{}');
let worker;

function fields(target, rows, reportBox) {
  const container = $(target);
  container.replaceChildren();
  const refreshBox = () => {
    if (!reportBox) return;
    const anyVisible = Array.from(reportBox.children).some(el => el.style.display !== 'none');
    reportBox.hidden = !anyVisible;
  };
  for (const [name, el, initial = true] of rows) {
    if (!el) continue;
    const id = target + name;
    const btn = document.createElement('button');
    btn.type = 'button';
    let on = choices[id] ?? initial;
    const apply = () => {
      el.style.display = on ? '' : 'none';
      btn.classList.toggle('active', on);
      refreshBox();
    };
    btn.className = 'field-toggle-btn';
    btn.textContent = name;
    btn.onclick = () => {
      on = !on;
      choices[id] = on;
      localStorage.setItem('reportFields', JSON.stringify(choices));
      apply();
    };
    apply();
    container.append(btn);
  }
}

function line(parent, value) {
  const el = document.createElement('div');
  el.textContent = value;
  $(parent).append(el);
  return el;
}

function renderSkillBars(an) {
  const meta = $('skillOverallMeta');
  const box = $('skillBars');
  if (!meta || !box) return;
  box.replaceChildren();
  if (!an) {
    meta.textContent = '—';
    return;
  }
  meta.textContent = `综合 ${an.overall ?? '—'} · SV ${an.sv_count ?? 0} · BPM ${an.bpm_min ?? '—'}–${an.bpm_max ?? '—'}`;
  const entries = Object.entries(an.skills || {});
  if (!entries.length) {
    box.innerHTML = '<div class="card-sub">暂无技能分布数据</div>';
    return;
  }
  const maxSkill = Math.max(8, ...entries.map(([, v]) => Number(v) || 0));
  for (const [name, val] of entries) {
    const num = Number(val) || 0;
    const row = document.createElement('div');
    row.className = 'skill-bar-row';
    const pct = Math.min(100, (num / maxSkill) * 100).toFixed(1);
    row.innerHTML = `
      <div class="skill-bar-head">
        <span style="color:var(--md-on-surface-var);">${name}</span>
        <span class="mono" style="font-weight:600;">${num.toFixed(1)}</span>
      </div>
      <div class="skill-bar-track"><div class="skill-bar-fill" style="width:${pct}%"></div></div>
    `;
    box.append(row);
  }
}

function renderPatternClusters(rawText, fallbackClusters) {
  const modeEl = $('patternModeTag');
  const box = $('patternClusters');
  if (!modeEl || !box) return;
  box.replaceChildren();

  if (rawText) {
    const parts = rawText.split('  /  ').map(s => s.trim()).filter(Boolean);
    const hasMode = parts.length > 1 && /^\d+K/i.test(parts[0]);
    modeEl.textContent = hasMode ? parts[0] : '—';
    const items = hasMode ? parts.slice(1) : parts;
    if (items.length) {
      for (const item of items) {
        const chip = document.createElement('span');
        chip.className = 'chip';
        chip.textContent = item;
        box.append(chip);
      }
      return;
    }
  }

  modeEl.textContent = '—';
  const list = fallbackClusters || [];
  if (!list.length) {
    const empty = document.createElement('span');
    empty.className = 'card-sub';
    empty.textContent = '暂无键型数据';
    box.append(empty);
    return;
  }
  for (const c of list) {
    const chip = document.createElement('span');
    chip.className = 'chip';
    chip.textContent = `${c.name} ${c.share}%`;
    box.append(chip);
  }
}

export function displayReports(session) {
  worker?.terminate();
  for (const id of ['patternReport', 'comboReport', 'mapFields', 'replayFields']) $(id).replaceChildren();
  if (!session) {
    $('patternReport').hidden = true;
    $('comboReport').hidden = true;
    const modeEl = $('patternModeTag');
    const patBox = $('patternClusters');
    if (modeEl) modeEl.textContent = '—';
    if (patBox) patBox.innerHTML = '<span class="card-sub">请先加载回放</span>';
    renderSkillBars(null);
    return;
  }
  const { beatmap: bm, replay: rep, analysis: an, timeline } = session;
  const skills = Object.entries(an.skills || {}).map(([k, v]) => k + ' ' + v).join(' · ');
  const mapChips = $('bmChips').children;
  fields('mapFields', [
    ...['键数', '段位', 'Sunny', 'SR', 'OD', 'BPM', 'RC/LN'].map((name, i) => [name, mapChips[i]]),
    ['密度', line('patternReport', 'NPS 均值 ' + an.avg_nps + ' · 峰值 ' + an.peak_nps + ' · LN ' + an.ln_ratio + '%')],
    ['技能估算', line('patternReport', '综合 ' + an.overall + ' · ' + skills), false],
    ['变速点', line('patternReport', 'SV ' + an.sv_count + ' · BPM ' + an.bpm_min + ' – ' + an.bpm_max), false],
  ], $('patternReport'));
  renderSkillBars(an);

  const patBox = $('patternClusters');
  if (patBox) patBox.innerHTML = '<span class="card-sub">正在分析键型…</span>';
  const fallback = () => renderPatternClusters('', an.pattern_clusters || []);
  worker = new Worker(new URL('./pattern-worker.js', import.meta.url), { type: 'module' });
  worker.onmessage = e => {
    if (e.data) renderPatternClusters(e.data, an.pattern_clusters || []);
    else fallback();
  };
  worker.onerror = fallback;
  worker.postMessage({ digest: bm.md5, rate: timeline.clock_rate });

  const chips = $('repChips').children;
  const max = rep.combo_score_max;
  const value = rep.recorded_combo_score ?? rep.combo_score;
  const source = rep.recorded_combo_score != null ? '回放反推' : '模拟';
  const rateNum = max ? (100 * value) / max : 0;
  const mismatch = !rep.counts_match || !rep.combo_match || rep.score !== rep.simulated_score;

  const summary = line('comboReport', '连击段 · ' + (rep.combo_segments.map(n => n + 'x').join(', ') || '—'));
  summary.className = 'combo-segments mono';

  const scoreLine = line('comboReport', '连击分 ' + (max ? `${Number(value).toLocaleString()} / ${Number(max).toLocaleString()}（${source}）` : '--'));
  scoreLine.className = 'mono';

  const rateWrap = document.createElement('div');
  rateWrap.className = 'combo-rate-wrap';
  rateWrap.innerHTML = `
    <div class="combo-rate-top">
      <span>获取率</span>
      <span class="mono combo-rate-pct">${max ? rateNum.toFixed(2) : '--'}%</span>
    </div>
    <div class="combo-rate-track"><div class="combo-rate-fill" style="width:${Math.min(100, Math.max(0, rateNum)).toFixed(2)}%"></div></div>
  `;
  $('comboReport').append(rateWrap);

  const reconcileLine = document.createElement('div');
  reconcileLine.className = 'reconcile-line';
  const reconcileText = session.input_review?.choice != null
    ? (mismatch ? '推测补按后与录制成绩仍有差异。' : '推测补按后的判定、最大连击和分数与回放一致。')
    : mismatch ? '模拟与回放记录有差异，连击段为模拟值。' : '判定、最大连击和分数与回放一致。';
  reconcileLine.innerHTML = `<span><span class="status-dot ${mismatch ? 'warn' : 'ok'}"></span>${reconcileText}</span>`;
  if (session.input_review?.available) {
    const jump = document.createElement('button');
    jump.type = 'button';
    jump.className = 'text-link';
    jump.textContent = '前往复核';
    jump.onclick = () => document.querySelector('.tab-btn[data-tab="review"]')?.click();
    reconcileLine.append(jump);
  }
  $('comboReport').append(reconcileLine);

  fields('replayFields', [
    ['玩家', $('repPlayer')], ['Mod / 分数 / 准度', $('repSub')], ['评级', $('repGrade')],
    ['最大连击', chips[0]], ['PP', chips[1]], ['UR', chips[2]], ['判定', $('repJudgements')],
    ['连击段', summary],
    ['连击分', scoreLine],
    ['获取率', rateWrap],
    ['对账', reconcileLine, true],
  ], $('comboReport'));
}
