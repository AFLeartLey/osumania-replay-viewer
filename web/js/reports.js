const $ = id => document.getElementById(id);
const choices = JSON.parse(localStorage.getItem('reportFields') || '{}');
let worker;

function fields(target, rows) {
  const container = $(target);
  container.replaceChildren();
  for (const [name, el, initial = true] of rows) {
    const id = target + name;
    const label = document.createElement('label');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = choices[id] ?? initial;
    const apply = () => { el.style.display = check.checked ? '' : 'none'; };
    check.onchange = () => {
      choices[id] = check.checked;
      localStorage.setItem('reportFields', JSON.stringify(choices));
      apply();
    };
    apply();
    label.append(check, name);
    container.append(label);
  }
}

function line(parent, value) {
  const el = document.createElement('div');
  el.textContent = value;
  $(parent).append(el);
  return el;
}

export function displayReports(session) {
  worker?.terminate();
  for (const id of ['patternReport','comboReport','mapFields','replayFields']) $(id).replaceChildren();
  if (!session) return;
  const {beatmap: bm, replay: rep, analysis: an, timeline} = session;
  const skills = Object.entries(an.skills || {}).map(([k,v]) => k + ' ' + v).join(' · ');
  const patterns = line('patternReport', '正在分析键型…');
  const mapChips = $('bmChips').children;
  fields('mapFields', [
    ...['键数','段位','Sunny','SR','OD','BPM','RC/LN'].map((name,i) => [name,mapChips[i]]),
    ['细分键型',patterns],
    ['密度',line('patternReport','NPS 均值 ' + an.avg_nps + ' · 峰值 ' + an.peak_nps + ' · LN ' + an.ln_ratio + '%')],
    ['技能估算',line('patternReport','综合 ' + an.overall + ' · ' + skills),false],
    ['变速点',line('patternReport','SV ' + an.sv_count + ' · BPM ' + an.bpm_min + ' – ' + an.bpm_max),false]
  ]);
  const fallback = () => {
    patterns.textContent = (an.pattern_clusters || []).map(c => c.name + ' ' + c.share + '%').join(' · ') || '暂无键型数据';
  };
  worker = new Worker(new URL('./pattern-worker.js', import.meta.url), {type:'module'});
  worker.onmessage = e => {
    if (e.data) patterns.textContent = e.data;
    else fallback();
  };
  worker.onerror = fallback;
  worker.postMessage({digest:bm.md5, rate:timeline.clock_rate});

  const chips = $('repChips').children;
  const max = rep.combo_score_max;
  const value = rep.recorded_combo_score ?? rep.combo_score;
  const source = rep.recorded_combo_score != null ? '回放反推' : '模拟';
  const mismatch = !rep.counts_match || !rep.combo_match || rep.score !== rep.simulated_score;
  const summary = line('comboReport','连击段 · ' + (rep.combo_segments.map(n => n + 'x').join(', ') || '—'));
  summary.className = 'combo-segments';
  fields('replayFields', [
    ['玩家',$('repPlayer')], ['Mod / 分数 / 准度',$('repSub')], ['评级',$('repGrade')],
    ['最大连击',chips[0]], ['PP',chips[1]], ['UR',chips[2]], ['判定',$('repJudgements')],
    ['连击段',summary],
    ['连击分',line('comboReport','连击分 ' + (max ? value + ' / ' + max + '（' + source + '）' : '--'))],
    ['获取率',line('comboReport','获取率 ' + (max ? (100 * value / max).toFixed(2) : '--') + '%')],
    ['对账',line('comboReport', session.input_review?.choice != null
      ? (mismatch ? '推测补按后与录制成绩仍有差异。' : '推测补按后的判定、最大连击和分数与回放一致。')
      : mismatch ? '模拟与回放记录有差异，连击段为模拟值。' : '判定、最大连击和分数与回放一致。'),mismatch]
  ]);
}
