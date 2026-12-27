/* Main Console Application Controller */

import { api } from './api.js';
import { applyMd3Theme } from './theme.js';
import { displayReports } from './reports.js';
import { createMarkers } from './markers.js';
import { createPlayer } from './player.js';
import { PreviewController } from './preview.js';
import { PluginsUI } from './plugins_ui.js';

const $ = (id) => document.getElementById(id);

let appConfig = null;
let currentSession = null;
let allPlugins = [];
let replaysCache = [];
let replayFilter = 'all';
let renderDevices = { gpu_available: false, gpu_name: '', vendor: 'none', encoders: {} };
let isRendering = false;
let isScanning = false;
let renderPollTimer = null;
let scanPollTimer = null;

function showToast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.remove('show'), 2600);
}

function fmtTime(ms) {
  const neg = ms < 0;
  const s = Math.abs(ms) / 1000;
  const m = Math.floor(s / 60);
  const rem = (s % 60).toFixed(1).padStart(4, '0');
  return `${neg ? '-' : ''}${m}:${rem}`;
}

function switchTab(tab) {
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.toggle('active', p.id === `tab-${tab}`));
}

const POPOVER_IDS = ['replayPopover', 'themePopover', 'toolsPopover', 'hotkeysPopover', 'markerPopover', 'mapFieldsPopover', 'replayFieldsPopover', 'consistencyInfoPopover'];
function closePopovers(except = null) {
  for (const id of POPOVER_IDS) {
    if (id !== except) $(id).hidden = true;
  }
}

function bindPopover(btnId, popId) {
  $(btnId).onclick = (e) => {
    e.stopPropagation();
    const pop = $(popId);
    const shouldOpen = pop.hidden;
    closePopovers(popId);
    pop.hidden = !shouldOpen;
  };
}

const preview = new PreviewController({
  imgEl: $('previewImg'),
  emptyEl: $('previewEmpty'),
  layerEl: $('previewPluginLayer'),
  wrapEl: $('previewWrap'),
  hudEl: $('dragCoordHud'),
  onSelectPlugin: (pid) => {
    pluginsUI.select(pid);
    preview.setSelectedPlugin(pid);
  },
  onPluginMoved: async (pid, geom) => {
    try {
      await api.updatePlugin(pid, geom);
      const res = await api.listPlugins();
      allPlugins = res.plugins;
      pluginsUI.setPlugins(allPlugins, true);
    } catch (e) {
      showToast(e.message);
    }
  },
});

const pluginsUI = new PluginsUI({
  listEl: $('pluginList'),
  editorEl: $('pluginEditor'),
  showToast,
  onSelect: (pid) => preview.setSelectedPlugin(pid),
  onChanged: (plugins, refreshNative) => {
    allPlugins = plugins;
    pluginsUI.setPlugins(allPlugins, true);
    preview.syncPlugins(allPlugins);
    if (refreshNative && currentSession?.loaded) {
      preview.scheduleRefresh(Number($('previewScrubber').value), true);
    }
  },
});

const player = createPlayer(preview, fmtTime);
const markers = createMarkers(player, fmtTime);

// ------------------------------------------------------------------
// Top Bar & Export Badge Sync
// ------------------------------------------------------------------

function updateExportBadge() {
  const dev = (appConfig?.video?.render_device || 'gpu') === 'gpu' && renderDevices?.gpu_available ? 'GPU' : 'CPU';
  const h = Number($('vidH').value || appConfig?.video?.height || 1080);
  const fps = Number($('vidFps').value || appConfig?.video?.fps || 60);
  const fmt = ($('vidFormat').value || appConfig?.video?.format || 'mp4').toUpperCase();
  const resTag = h === 2160 ? '4K' : `${h}p`;
  const clip = $('useClip').checked;
  const clipPrefix = clip && currentSession?.loaded
    ? `片段 ${fmtTime($('clipStart').valueAsNumber || 0)}–${fmtTime($('clipEnd').valueAsNumber || 0)} · `
    : '';
  $('exportBadgeText').textContent = `${clipPrefix}${dev} · ${resTag}${fps} · ${fmt}`;

  const reviewChoice = currentSession?.input_review?.choice;
  $('btnStartRenderLabel').textContent = reviewChoice != null
    ? '渲染推测输入'
    : clip ? '渲染片段' : '开始渲染';
}

function updateTopSessionPill(session) {
  const dot = $('topSessionDot');
  const title = $('topSessionTitle');
  const grade = $('topSessionGrade');
  if (!session?.loaded) {
    dot.classList.remove('loaded');
    title.textContent = '未加载回放';
    grade.hidden = true;
    return;
  }
  const bm = session.beatmap;
  const rep = session.replay;
  dot.classList.add('loaded');
  title.textContent = `${bm.artist_unicode || bm.artist} - ${bm.title_unicode || bm.title} [${bm.version}]`;
  grade.textContent = rep.grade.replace('XH', 'SS').replace('X', 'SS').replace('SH', 'S');
  grade.hidden = false;
}

// ------------------------------------------------------------------
// Render Lock & Progress Polling
// ------------------------------------------------------------------

function setRenderLocked(locked) {
  if (locked) player.pause();
  isRendering = locked;
  document.body.classList.toggle('is-rendering', locked);
  document.querySelectorAll('.editable-input').forEach(el => {
    el.disabled = locked;
  });
  updateDeviceButtons();
  $('btnStartRender').style.display = locked ? 'none' : 'inline-flex';
  $('btnCancelRender').style.display = locked ? 'inline-flex' : 'none';
  preview.setLocked(locked);
  pluginsUI.setLocked(locked);
  renderReplaysList(replaysCache);
}

function updateRenderBanner(st) {
  const banner = $('renderBanner');
  if (!st || st.phase === 'idle') {
    banner.classList.remove('visible', 'done', 'error');
    return;
  }
  banner.classList.add('visible');
  banner.classList.toggle('done', st.phase === 'done');
  banner.classList.toggle('error', st.phase === 'error');

  $('renderBannerMsg').textContent = st.message || '';
  const metaParts = [];
  if (st.total_frames > 0) metaParts.push(`${st.current_frame}/${st.total_frames}`);
  if (st.render_fps > 0 && st.rendering) metaParts.push(`${st.render_fps} fps`);
  if (st.eta_sec > 0 && st.rendering) metaParts.push(`ETA ${st.eta_sec}s`);
  if (st.output_path && st.phase === 'done') metaParts.push(st.output_path);
  $('renderBannerMeta').textContent = metaParts.join(' · ');
  $('renderProgressFill').style.width = `${Math.min(100, Math.max(0, st.progress || 0))}%`;
}

function startRenderPolling() {
  if (renderPollTimer) clearInterval(renderPollTimer);
  renderPollTimer = setInterval(async () => {
    try {
      const st = await api.getRenderStatus();
      updateRenderBanner(st);
      if (!st.rendering) {
        clearInterval(renderPollTimer);
        renderPollTimer = null;
        setRenderLocked(false);
        if (st.phase === 'done') showToast('渲染完成');
      }
    } catch (e) {}
  }, 450);
}

// ------------------------------------------------------------------
// Directory Scan Progress Polling
// ------------------------------------------------------------------

const SCAN_PHASE_LABELS = {
  beatmaps: '扫描谱面',
  skins: '扫描皮肤',
  replays: '扫描回放',
  saving_cache: '写入缓存',
  done: '扫描完成',
  error: '扫描失败',
};

function updateScanUI(st) {
  const box = $('scanProgressBox');
  if (!st || (!st.scanning && st.phase !== 'error')) {
    box.classList.remove('visible');
    isScanning = false;
    $('btnScanOsu').disabled = isRendering;
    return;
  }
  isScanning = Boolean(st.scanning);
  $('btnScanOsu').disabled = true;
  box.classList.add('visible');
  const label = SCAN_PHASE_LABELS[st.phase] || '扫描中';
  const countTxt = st.total > 0 ? ` (${st.current}/${st.total})` : '';
  $('scanProgressLabel').textContent = st.error ? `失败: ${st.error}` : `${label}${countTxt}`;
  $('scanProgressPct').textContent = `${Math.round(st.progress || 0)}%`;
  $('scanProgressFill').style.width = `${Math.min(100, Math.max(0, st.progress || 0))}%`;
}

function formatOsuSummary(summary) {
  if (!summary || !summary.valid) return '未配置';
  const sec = summary.scan_sec ? ` · ${summary.scan_sec}s` : '';
  const dbTag = summary.used_osu_db ? ' · osu!.db' : '';
  return `${summary.mania_beatmap_count} 谱面 · ${summary.replay_count} 回放 · ${summary.skin_count} 皮肤${dbTag}${sec}`;
}

function startScanPolling() {
  if (scanPollTimer) clearInterval(scanPollTimer);
  scanPollTimer = setInterval(async () => {
    try {
      const res = await api.getScanStatus();
      updateScanUI(res.scan_status);
      if (!res.scan_status.scanning) {
        clearInterval(scanPollTimer);
        scanPollTimer = null;
        if (res.summary) {
          populateSkins(res.summary.skins, appConfig?.selected_skin || '__default__');
          $('osuScanSummary').textContent = formatOsuSummary(res.summary);
        }
        if (res.replays) {
          renderReplaysList(res.replays);
        }
        if (res.session && res.session.loaded && !currentSession?.loaded) {
          renderSessionInfo(res.session);
        }
        if (res.scan_status.phase === 'done') {
          showToast('目录扫描完成');
        }
      }
    } catch (e) {}
  }, 150);
}

// ------------------------------------------------------------------
// GPU / CPU Device UI
// ------------------------------------------------------------------

function updateDeviceButtons() {
  const activeDev = appConfig?.video?.render_device || 'gpu';
  const gpuOk = Boolean(renderDevices?.gpu_available);
  const btnGpu = $('btnDeviceGpu');
  const btnCpu = $('btnDeviceCpu');

  btnGpu.disabled = isRendering || !gpuOk;
  btnCpu.disabled = isRendering;

  const effective = (activeDev === 'gpu' && gpuOk) ? 'gpu' : 'cpu';
  btnGpu.classList.toggle('active', effective === 'gpu');
  btnCpu.classList.toggle('active', effective === 'cpu');

  const vendor = (renderDevices?.vendor || '').toUpperCase();
  $('gpuDeviceMeta').textContent = gpuOk ? `${vendor}` : '不可用';
  $('gpuNameBadge').textContent = gpuOk ? `${renderDevices.gpu_name || 'GPU'} (${vendor})` : '仅 CPU';
  updateExportBadge();
}

// ------------------------------------------------------------------
// UI Binding Helpers
// ------------------------------------------------------------------

function populateSkins(skins, selectedId) {
  const sel = $('skinSelect');
  sel.innerHTML = '';
  for (const s of skins || []) {
    const opt = document.createElement('option');
    opt.value = s.id;
    opt.textContent = s.name;
    if (s.id === selectedId) opt.selected = true;
    sel.appendChild(opt);
  }
}

function updateClip() {
  const tl = currentSession?.timeline;
  const enabled = $('useClip').checked;
  $('btnScopeFull').classList.toggle('active', !enabled);
  $('btnScopeClip').classList.toggle('active', enabled);
  $('clipFields').style.opacity = enabled ? '1' : '0.45';

  if (!tl) {
    $('clipSummary').textContent = '请先加载回放';
    $('btnClipClear').hidden = true;
    markers.setClip(null);
    updateExportBadge();
    return null;
  }

  const a = $('clipStart').valueAsNumber;
  const b = $('clipEnd').valueAsNumber;
  const valid = Number.isInteger(a) && Number.isInteger(b) && a >= Math.round(tl.start_ms)
    && b <= Math.round(tl.total_end_ms) && a < b;

  $('clipSummary').textContent = !enabled
    ? '整曲导出 · 拖动时间轴后可按 I / O 或点击设起点/终点'
    : valid
      ? fmtTime(a) + ' – ' + fmtTime(b) + ' · 输出 ' + ((b - a) / tl.clock_rate / 1000).toFixed(3) + ' 秒'
      : '请输入时间轴内的整数毫秒，终点须晚于起点';

  const clr = $('btnClipClear');
  if (enabled && valid) {
    clr.hidden = false;
    clr.textContent = `清除 ${fmtTime(a)}–${fmtTime(b)}`;
  } else {
    clr.hidden = true;
  }

  const clip = enabled && valid ? [a, b] : null;
  markers.setClip(clip);
  updateExportBadge();
  return clip;
}

function renderInputReview(session) {
  const review = session?.input_review;
  const card = $('inputReview');
  const badge = $('btnInputReviewBadge');
  const statusTag = $('inputReviewStatusTag');
  const note = $('inputReviewNote');
  const options = $('inputReviewOptions');
  options.replaceChildren();

  updateExportBadge();

  if (!session?.loaded) {
    card.classList.add('is-compact');
    badge.hidden = true;
    note.hidden = true;
    options.hidden = true;
    statusTag.textContent = '—';
    statusTag.className = 'badge';
    return;
  }

  if (!review?.available) {
    card.classList.add('is-compact');
    badge.hidden = true;
    note.hidden = true;
    options.hidden = true;
    statusTag.textContent = 'OK';
    statusTag.className = 'badge badge-ok';
    return;
  }

  card.classList.remove('is-compact');
  note.hidden = false;
  options.hidden = false;
  badge.hidden = false;
  const selected = review.choice !== null;
  statusTag.textContent = selected ? '使用推测输入' : '发现差异';
  statusTag.className = 'badge badge-warn';

  const candidates = review.report?.hypotheses || [];
  const button = (label, choice) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = `btn btn-sm ${review.choice === choice ? 'btn-filled' : 'btn-outlined'}`;
    btn.textContent = label;
    btn.disabled = review.choice === choice;
    btn.onclick = async () => {
      if (isRendering) return;
      const id = currentSession.session_id;
      options.querySelectorAll('button').forEach(el => { el.disabled = true; });
      note.textContent = '正在复核输入帧…';
      try {
        const result = await api.reviewInput(id, choice);
        if (currentSession?.session_id !== id) return;
        if (choice === 'probe') {
          currentSession.input_review = result.session.input_review;
          renderInputReview(currentSession);
          return;
        }
        const clip = [$('useClip').checked, $('clipStart').value, $('clipEnd').value];
        const target = candidates[choice ?? review.choice]?.resume_ms;
        renderSessionInfo(result.session);
        [$('useClip').checked, $('clipStart').value, $('clipEnd').value] = clip;
        updateClip();
        if (target != null) player.seek(target - 1000);
      } catch (err) {
        renderInputReview(currentSession);
        showToast(err.message);
      }
    };
    options.appendChild(btn);
  };

  if (!review.report) {
    note.textContent = '模拟判定与回放记录有差异。可检查输入空档内是否可能漏记一次短按。';
    button('检查输入空档', 'probe');
    return;
  }
  const prefix = review.report.truncated ? '已检查前 64 种情况。' : '';
  if (!candidates.length) {
    note.textContent = prefix + '未找到能同时复现判定、连击和总分的短按。';
    return;
  }
  const prediction = review.report.prediction;
  const verified = prediction && prediction.score === session.replay.score
    && prediction.max_combo === session.replay.max_combo;
  let summary = '';
  const lifeBased = review.report.sample_ms != null;
  if (lifeBased) {
    summary = '根据回放血量和按键帧推测漏按，未使用录制成绩。';
    if (candidates.length > 1) {
      summary += '多个候选的逐事件计分相同，无法确定实际按键列。';
    }
  } else if (verified) {
    summary = `根据判定数和按键间隔推算出 ${prediction.score.toLocaleString()} 分、${prediction.max_combo} 连击，与记录吻合。`;
    if (prediction.alternatives > 1) {
      summary += `${prediction.alternatives} 种补按的逐事件计分相同，无法确定实际按键。`;
    }
  } else if (!review.report.truncated) {
    summary = '仅凭判定数和按键间隔未能复现计分。下列候选已用录制总分和连击筛选。';
  }
  note.textContent = prefix + summary + (selected
    ? `预览和导出均包含第 ${candidates[review.choice].column} 列的推测补按。原始模拟为 ${review.raw_score.toLocaleString()} 分，可切回原始输入。`
    : '补按仅为推测，当前使用原始输入。');
  button('原始输入', null);
  candidates.forEach((h, i) => button(`第 ${h.column} 列 · ${h.resume_ms} ms`, i));
}

function renderSessionInfo(session) {
  currentSession = session;
  updateTopSessionPill(session);
  renderInputReview(session);
  preview.analysis = session?.analysis;
  player.load(session);
  markers.load(session);

  if (!session || !session.loaded) {
    displayReports(null);
    $('bmTitle').textContent = '未选择谱面';
    $('bmMeta').textContent = '—';
    $('bmBgImg').style.display = 'none';
    $('bmChips').innerHTML = '';
    $('repPlayer').textContent = '未选择回放';
    $('repSub').textContent = '—';
    $('repGrade').textContent = '—';
    $('repChips').innerHTML = '';
    $('repJudgements').innerHTML = '';
    $('btnStartRender').disabled = true;
    updateClip();
    return;
  }

  const bm = session.beatmap;
  const rep = session.replay;
  const an = session.analysis || {};
  const tl = session.timeline || { start_ms: 0, gameplay_end_ms: 10000, total_end_ms: 15000 };

  $('btnStartRender').disabled = false;
  $('bmTitle').textContent = `${bm.artist_unicode || bm.artist} - ${bm.title_unicode || bm.title}`;
  $('bmMeta').textContent = `[${bm.version}] · ${bm.creator} · ${bm.key_count}K`;
  if (bm.has_background) {
    $('bmBgImg').src = `/api/beatmap/background?_t=${Date.now()}`;
    $('bmBgImg').style.display = 'block';
  } else {
    $('bmBgImg').style.display = 'none';
  }

  const danLabel = an.dan?.rc_label || '—';
  $('bmChips').innerHTML = `
    <span class="chip"><b>${bm.key_count}K</b></span>
    <span class="chip">段位 <b>${danLabel}</b></span>
    <span class="chip">Sunny <b class="mono">★ ${Number(an.sunny_sr ?? 0).toFixed(2)}</b></span>
    <span class="chip">SR <b class="mono">★ ${Number(an.star_rating ?? rep.star_rating ?? 0).toFixed(2)}</b></span>
    <span class="chip">OD <b class="mono">${bm.od}</b></span>
    <span class="chip">BPM <b class="mono">${Math.round(an.bpm_effective || bm.base_bpm)}</b></span>
    <span class="chip">RC/LN <b class="mono">${bm.normal_count}/${bm.hold_count}</b></span>
  `;

  $('repPlayer').textContent = rep.username;
  $('repSub').textContent = `${rep.mods_text} · ${Number(rep.score || rep.simulated_score).toLocaleString()} · ${Number(rep.accuracy || rep.simulated_accuracy).toFixed(2)}%`;
  $('repGrade').textContent = rep.grade.replace('XH', 'SS').replace('X', 'SS').replace('SH', 'S');

  const h = rep.hits || {};
  $('repChips').innerHTML = `
    <span class="chip">Combo <b class="mono">${rep.max_combo}x</b></span>
    <span class="chip">PP <b class="mono">${Number(rep.simulated_pp ?? 0).toFixed(1)}</b></span>
    <span class="chip">UR <b class="mono">${Number(rep.simulated_ur ?? 0).toFixed(2)}</b></span>
  `;
  $('repJudgements').innerHTML = `
    <div class="judge-cell"><span style="color:#8BE9FD;font-weight:700;">MAX</span><b class="mono">${h.geki ?? 0}</b></div>
    <div class="judge-cell"><span style="color:#FFD866;font-weight:700;">300</span><b class="mono">${h['300'] ?? 0}</b></div>
    <div class="judge-cell"><span style="color:#69F0AE;font-weight:700;">200</span><b class="mono">${h.katu ?? 0}</b></div>
    <div class="judge-cell"><span style="color:#56B6FF;font-weight:700;">100</span><b class="mono">${h['100'] ?? 0}</b></div>
    <div class="judge-cell"><span style="color:#D09BFF;font-weight:700;">50</span><b class="mono">${h['50'] ?? 0}</b></div>
    <div class="judge-cell"><span style="color:#FF6E7A;font-weight:700;">MISS</span><b class="mono">${h.miss ?? 0}</b></div>
  `;

  displayReports(session);
  const scrub = $('previewScrubber');
  scrub.min = Math.round(tl.start_ms);
  scrub.max = Math.round(tl.total_end_ms);
  $('useClip').checked = false;
  $('clipStart').value = scrub.min;
  $('clipEnd').value = scrub.max;
  updateClip();
  const defaultT = Math.round(bm.first_object_time + (bm.last_object_time - bm.first_object_time) * 0.38);
  const clamped = Math.max(Number(scrub.min), Math.min(Number(scrub.max), defaultT));
  scrub.value = clamped;
  player.sync(clamped);
  preview.scheduleRefresh(clamped, true);
}

function renderReplaysList(replays) {
  replaysCache = replays || [];
  const box = $('replayList');
  box.innerHTML = '';

  const filtered = replaysCache.filter(r => {
    if (replayFilter === 'matched' && !r.matched_beatmap) return false;
    if (replayFilter === 'unmatched' && r.matched_beatmap) return false;
    return true;
  });

  if (!filtered.length) {
    box.innerHTML = '<div class="card-sub" style="padding:10px;text-align:center;">无匹配回放</div>';
    return;
  }
  const activePath = appConfig?.selected_replay || '';
  for (const r of filtered) {
    const bm = r.matched_beatmap;
    const item = document.createElement('div');
    item.className = `list-item${r.path === activePath ? ' active' : ''}${isRendering ? ' locked' : ''}`;
    const title = bm ? `${bm.artist_unicode || bm.artist} - ${bm.title_unicode || bm.title} [${bm.version}]` : r.filename;
    item.innerHTML = `
      <div class="list-item-main">
        <div class="list-item-title">${title}</div>
        <div class="list-item-sub">${r.username} · ${r.mods_text} · ${r.accuracy.toFixed(2)}% · ${r.score.toLocaleString()}</div>
      </div>
      <div style="display:flex;align-items:center;gap:5px;flex-shrink:0;">
        <span class="badge ${bm ? 'badge-ok' : 'badge-warn'}">${bm ? '已匹配' : '未匹配'}</span>
        <span class="badge mono">${r.grade.replace('XH', 'SS').replace('X', 'SS').replace('SH', 'S')}</span>
      </div>
    `;
    item.onclick = async () => {
      if (isRendering) return;
      if (!bm) {
        appConfig.selected_replay = r.path;
        closePopovers();
        openBeatmapModal(r.path);
        return;
      }
      try {
        const res = await api.loadSession(r.path, bm.path, $('skinSelect').value);
        appConfig.selected_replay = r.path;
        appConfig.selected_beatmap = bm.path;
        renderSessionInfo(res.session);
        renderReplaysList(replaysCache);
        closePopovers();
      } catch (err) {
        showToast(err.message);
      }
    };
    box.appendChild(item);
  }
}

function hydrateControls(cfg) {
  appConfig = cfg;
  $('osuDirInput').value = cfg.osu_dir || '';
  $('scrollSpeedRange').value = cfg.scroll_speed ?? 26;
  $('scrollSpeedVal').textContent = cfg.scroll_speed ?? 26;
  $('scaleBpmToggle').checked = Boolean(cfg.scale_scroll_with_bpm);

  const brightness = Math.round(100 - Number(cfg.bg_dim ?? 70));
  $('bgBrightRange').value = brightness;
  $('bgBrightVal').textContent = `${brightness}%`;
  $('bgBlurRange').value = cfg.bg_blur ?? 0;
  $('bgBlurVal').textContent = `${cfg.bg_blur ?? 0}`;

  const n = cfg.native || {};
  $('showHpToggle').checked = n.show_hp_bar !== false;
  $('showErrBarToggle').checked = n.show_hit_error_bar !== false;
  $('showResultToggle').checked = n.show_result_screen !== false;
  $('resultDurInput').value = n.result_duration_sec ?? 5;
  $('fadeInInput').value = n.fade_in_sec ?? 0.6;
  $('fadeOutInput').value = n.fade_out_sec ?? 0.8;

  const a = cfg.audio || {};
  $('musicVolRange').value = a.music_volume ?? 80;
  $('musicVolVal').textContent = `${a.music_volume ?? 80}%`;
  $('sfxVolRange').value = a.sfx_volume ?? 75;
  $('sfxVolVal').textContent = `${a.sfx_volume ?? 75}%`;
  $('hitsoundToggle').checked = a.enable_hitsounds !== false;

  const v = cfg.video || {};
  $('outputDirInput').value = cfg.output_dir || '';
  $('vidW').value = v.width ?? 1920;
  $('vidH').value = v.height ?? 1080;
  $('vidFps').value = v.fps ?? 60;
  $('vidFormat').value = v.format || 'mp4';
  $('vidCodec').value = v.codec || 'libx264';
  $('vidQualityMode').value = v.quality_mode || 'crf';
  $('vidCrf').value = v.crf ?? 18;
  $('vidCrfVal').textContent = v.crf ?? 18;
  $('vidBitrate').value = v.bitrate || '12M';
  $('vidPreset').value = v.preset || 'medium';
  const presetVal = `${v.width ?? 1920}x${v.height ?? 1080}`;
  $('resPreset').value = ['1280x720', '1920x1080', '2560x1440', '3840x2160'].includes(presetVal) ? presetVal : '';
  $('ffmpegPathInput').value = cfg.ffmpeg_path || '';
  $('browserPathInput').value = cfg.browser_path || '';
  toggleQualityFields();
  updateDeviceButtons();

  const th = cfg.theme || { seed_color: '#6750A4', mode: 'dark' };
  const seed = th.seed_color || '#6750A4';
  $('themeColorPicker').value = seed;
  $('themeDot').style.background = seed;
  $('btnThemeMode').textContent = th.mode === 'light' ? '深色' : '浅色';
  applyMd3Theme(seed, th.mode || 'dark');
  document.querySelectorAll('.swatch').forEach(sw => {
    sw.classList.toggle('active', sw.dataset.color.toLowerCase() === seed.toLowerCase());
  });
}

function toggleQualityFields() {
  const mode = $('vidQualityMode').value;
  $('crfField').style.display = mode === 'crf' ? 'flex' : 'none';
  $('bitrateField').style.display = mode === 'bitrate' ? 'flex' : 'none';
}

// ------------------------------------------------------------------
// Manual Beatmap Selection Modal
// ------------------------------------------------------------------

let pendingReplayForBeatmap = null;

async function openBeatmapModal(replayPathOverride = null) {
  pendingReplayForBeatmap = replayPathOverride || appConfig?.selected_replay;
  $('beatmapModal').classList.add('open');
  await refreshBeatmapModalList('');
}

async function refreshBeatmapModalList(q) {
  const res = await api.searchBeatmaps(q, true);
  const box = $('beatmapModalList');
  box.innerHTML = '';
  for (const bm of res.beatmaps || []) {
    const item = document.createElement('div');
    item.className = 'list-item';
    item.innerHTML = `
      <div class="list-item-main">
        <div class="list-item-title">${bm.artist_unicode || bm.artist} - ${bm.title_unicode || bm.title} [${bm.version}]</div>
        <div class="list-item-sub">${bm.key_count}K · OD ${bm.od} · ${bm.creator}</div>
      </div>
      <span class="badge">${bm.key_count}K</span>
    `;
    item.onclick = async () => {
      $('beatmapModal').classList.remove('open');
      if (!pendingReplayForBeatmap) {
        showToast('请先选择回放');
        return;
      }
      try {
        const loaded = await api.loadSession(pendingReplayForBeatmap, bm.path, $('skinSelect').value);
        appConfig.selected_replay = pendingReplayForBeatmap;
        appConfig.selected_beatmap = bm.path;
        renderSessionInfo(loaded.session);
      } catch (e) {
        showToast(e.message);
      }
    };
    box.appendChild(item);
  }
  if (!res.beatmaps?.length) {
    box.innerHTML = '<div class="card-sub" style="padding:10px;">无匹配谱面</div>';
  }
}

// ------------------------------------------------------------------
// Event Wiring & Startup
// ------------------------------------------------------------------

async function savePatch(patch, refreshPreview = false) {
  try {
    const res = await api.updateConfig(patch);
    appConfig = res.config;
    if (res.session && res.session.loaded) {
      if (res.session.timeline.total_end_ms !== currentSession?.timeline?.total_end_ms) {
        const bar = $('previewScrubber');
        const followEnd = $('clipEnd').value === bar.max;
        bar.max = Math.round(res.session.timeline.total_end_ms);
        if (followEnd) $('clipEnd').value = bar.max;
        markers.load(res.session);
        player.sync(+bar.value);
      }
      currentSession = res.session;
      updateClip();
    }
    if (refreshPreview && currentSession?.loaded) {
      preview.scheduleRefresh(Number($('previewScrubber').value));
    }
  } catch (e) {
    showToast(e.message);
  }
}

function wireEvents() {
  document.querySelectorAll('.tab-btn').forEach(btn => {
    btn.onclick = () => switchTab(btn.dataset.tab);
  });

  // Top bar quick jumps & popovers
  $('btnSessionPill').onclick = (e) => {
    e.stopPropagation();
    const pop = $('replayPopover');
    const shouldOpen = pop.hidden;
    closePopovers('replayPopover');
    pop.hidden = !shouldOpen;
    if (shouldOpen) $('replaySearchInput').focus();
  };
  $('btnExportBadge').onclick = () => switchTab('export');
  $('btnInputReviewBadge').onclick = () => switchTab('review');
  $('btnJumpToReview').onclick = () => { closePopovers(); switchTab('review'); };

  bindPopover('btnThemePopover', 'themePopover');
  bindPopover('btnToolsPopover', 'toolsPopover');
  bindPopover('btnHotkeys', 'hotkeysPopover');
  bindPopover('btnMarkerFilter', 'markerPopover');
  bindPopover('btnMapFields', 'mapFieldsPopover');
  bindPopover('btnReplayFields', 'replayFieldsPopover');
  bindPopover('btnConsistencyInfo', 'consistencyInfoPopover');
  document.addEventListener('click', (e) => {
    if (!e.target.closest('.popover') && !e.target.closest('.popover-anchor')) closePopovers();
  });

  $('btnShortcutOsuDir').onclick = () => {
    closePopovers('replayPopover');
    $('replayPopover').hidden = false;
    $('osuDirDetails').open = true;
    $('osuDirInput').focus();
  };
  $('btnShortcutEngine').onclick = () => {
    closePopovers();
    switchTab('export');
    $('enginePathsDetails').open = true;
    $('ffmpegPathInput').focus();
  };

  const setTheme = async (seedColor, mode) => {
    applyMd3Theme(seedColor, mode);
    $('themeColorPicker').value = seedColor;
    $('themeDot').style.background = seedColor;
    $('btnThemeMode').textContent = mode === 'light' ? '深色' : '浅色';
    document.querySelectorAll('.swatch').forEach(sw => {
      sw.classList.toggle('active', sw.dataset.color.toLowerCase() === seedColor.toLowerCase());
    });
    await savePatch({ theme: { seed_color: seedColor, mode } }, true);
  };

  document.querySelectorAll('.swatch').forEach(sw => {
    sw.onclick = () => setTheme(sw.dataset.color, appConfig?.theme?.mode || 'dark');
  });
  $('themeColorPicker').onchange = (e) => setTheme(e.target.value, appConfig?.theme?.mode || 'dark');
  $('btnThemeMode').onclick = () => {
    const next = (appConfig?.theme?.mode || 'dark') === 'dark' ? 'light' : 'dark';
    setTheme(appConfig?.theme?.seed_color || '#6750A4', next);
  };

  // Stage controls
  $('previewScrubber').oninput = (e) => player.seek(Number(e.target.value));
  let layoutEnabled = true;
  $('btnToggleLayout').onclick = () => {
    layoutEnabled = !layoutEnabled;
    $('btnToggleLayout').classList.toggle('active', layoutEnabled);
    preview.setEditLayout(layoutEnabled);
  };
  initLayoutResizers();

  // Replay filter pills
  document.querySelectorAll('.rep-filter').forEach(btn => {
    btn.onclick = () => {
      replayFilter = btn.dataset.filter;
      document.querySelectorAll('.rep-filter').forEach(b => b.classList.toggle('active', b === btn));
      renderReplaysList(replaysCache);
    };
  });

  // osu! directory scanning
  $('btnPickOsuDir').onclick = async () => {
    const res = await api.pickPath('folder', $('osuDirInput').value);
    if (res.path) {
      $('osuDirInput').value = res.path;
      $('btnScanOsu').click();
    }
  };
  $('btnScanOsu').onclick = async () => {
    const dir = $('osuDirInput').value.trim();
    if (!dir) { showToast('请输入 osu! 目录'); return; }
    try {
      const res = await api.scanOsu(dir, $('forceSongsScan').checked);
      updateScanUI(res.scan_status);
      startScanPolling();
    } catch (e) {
      showToast(e.message);
    }
  };

  const triggerCreateDemo = async () => {
    closePopovers();
    try {
      const res = await api.createDemo();
      $('osuDirInput').value = res.summary.osu_dir;
      populateSkins(res.summary.skins, res.session.skin.id);
      renderReplaysList(res.replays);
      renderSessionInfo(res.session);
      $('osuScanSummary').textContent = formatOsuSummary(res.summary);
      showToast('已加载测试环境');
    } catch (e) {
      showToast(e.message);
    }
  };
  $('btnCreateDemo').onclick = triggerCreateDemo;
  $('btnEmptyDemo').onclick = triggerCreateDemo;

  let searchTimer = null;
  $('replaySearchInput').oninput = (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      const res = await api.searchReplays(e.target.value);
      renderReplaysList(res.replays);
    }, 150);
  };

  $('btnManualReplay').onclick = async () => {
    closePopovers();
    const r = await api.pickPath('osr', $('osuDirInput').value);
    if (r.path) {
      appConfig.selected_replay = r.path;
      openBeatmapModal(r.path);
    }
  };
  $('btnChangeBeatmap').onclick = () => openBeatmapModal();
  $('btnCloseBeatmapModal').onclick = () => $('beatmapModal').classList.remove('open');
  $('beatmapModalSearch').oninput = (e) => refreshBeatmapModalList(e.target.value);
  $('btnPickOsuFile').onclick = async () => {
    const r = await api.pickPath('osu', $('osuDirInput').value);
    if (r.path && pendingReplayForBeatmap) {
      $('beatmapModal').classList.remove('open');
      try {
        const loaded = await api.loadSession(pendingReplayForBeatmap, r.path, $('skinSelect').value);
        renderSessionInfo(loaded.session);
      } catch (e) {
        showToast(e.message);
      }
    }
  };

  // Visual, HUD & Audio controls
  $('skinSelect').onchange = (e) => savePatch({ selected_skin: e.target.value }, true);
  $('syncSpeed').onclick = async () => {
    try {
      const response = await fetch('/api/osu/scroll');
      const settings = await response.json();
      if (!response.ok) throw new Error(settings.error);
      const result = await api.updateConfig(settings);
      appConfig = result.config;
      $('scrollSpeedRange').value = $('scrollSpeedVal').textContent = appConfig.scroll_speed;
      $('scaleBpmToggle').checked = appConfig.scale_scroll_with_bpm;
      if (currentSession?.loaded) preview.scheduleRefresh(Number($('previewScrubber').value), true);
      showToast('已应用 stable 流速 ' + appConfig.scroll_speed);
    } catch (e) { showToast(e.message); }
  };
  $('scrollSpeedRange').oninput = (e) => { $('scrollSpeedVal').textContent = e.target.value; };
  $('scrollSpeedRange').onchange = (e) => savePatch({ scroll_speed: Number(e.target.value) }, true);
  $('scaleBpmToggle').onchange = (e) => savePatch({ scale_scroll_with_bpm: e.target.checked }, true);
  $('bgBrightRange').oninput = (e) => { $('bgBrightVal').textContent = `${e.target.value}%`; };
  $('bgBrightRange').onchange = (e) => savePatch({ bg_dim: 100 - Number(e.target.value) }, true);
  $('bgBlurRange').oninput = (e) => { $('bgBlurVal').textContent = e.target.value; };
  $('bgBlurRange').onchange = (e) => savePatch({ bg_blur: Number(e.target.value) }, true);

  $('showHpToggle').onchange = (e) => savePatch({ native: { show_hp_bar: e.target.checked } }, true);
  $('showErrBarToggle').onchange = (e) => savePatch({ native: { show_hit_error_bar: e.target.checked } }, true);
  $('showResultToggle').onchange = (e) => savePatch({ native: { show_result_screen: e.target.checked } }, true);
  $('resultDurInput').onchange = (e) => savePatch({ native: { result_duration_sec: Number(e.target.value) } }, false);
  $('fadeInInput').onchange = (e) => savePatch({ native: { fade_in_sec: Number(e.target.value) } }, false);
  $('fadeOutInput').onchange = (e) => savePatch({ native: { fade_out_sec: Number(e.target.value) } }, false);

  $('musicVolRange').oninput = (e) => { $('musicVolVal').textContent = `${e.target.value}%`; };
  $('musicVolRange').onchange = (e) => savePatch({ audio: { music_volume: Number(e.target.value) } }, false);
  $('sfxVolRange').oninput = (e) => { $('sfxVolVal').textContent = `${e.target.value}%`; };
  $('sfxVolRange').onchange = (e) => savePatch({ audio: { sfx_volume: Number(e.target.value) } }, false);
  $('hitsoundToggle').onchange = (e) => savePatch({ audio: { enable_hitsounds: e.target.checked } }, false);

  // Plugin actions
  $('btnDisableAllPlugins').onclick = async () => {
    for (const p of allPlugins) {
      await api.updatePlugin(p.id, { enabled: false });
    }
    const res = await api.listPlugins();
    allPlugins = res.plugins;
    pluginsUI.setPlugins(allPlugins, true);
    preview.syncPlugins(allPlugins);
    preview.scheduleRefresh(Number($('previewScrubber').value), true);
  };
  $('btnEnableDefaultPlugins').onclick = async () => {
    for (const p of allPlugins) {
      if (p.builtin) await api.updatePlugin(p.id, { enabled: true });
    }
    const res = await api.listPlugins();
    allPlugins = res.plugins;
    pluginsUI.setPlugins(allPlugins, true);
    preview.syncPlugins(allPlugins);
    preview.scheduleRefresh(Number($('previewScrubber').value), true);
  };
  $('btnImportPluginZip').onclick = () => $('pluginZipInput').click();
  $('pluginZipInput').onchange = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const res = await api.importPluginZip(file);
      allPlugins = res.plugins;
      pluginsUI.setPlugins(allPlugins, false);
      pluginsUI.select(res.plugin.id);
      preview.syncPlugins(allPlugins);
      showToast(`已导入 ${res.plugin.name}`);
    } catch (err) {
      showToast(err.message);
    } finally {
      e.target.value = '';
    }
  };
  $('btnImportPluginFolder').onclick = async () => {
    const picked = await api.pickPath('folder');
    if (!picked.path) return;
    try {
      const res = await api.importPluginPath(picked.path);
      allPlugins = res.plugins;
      pluginsUI.setPlugins(allPlugins, false);
      pluginsUI.select(res.plugin.id);
      preview.syncPlugins(allPlugins);
      showToast(`已导入 ${res.plugin.name}`);
    } catch (err) {
      showToast(err.message);
    }
  };

  // GPU / CPU Device selection
  const setRenderDevice = async (dev) => {
    await savePatch({ video: { render_device: dev } });
    updateDeviceButtons();
  };
  $('btnDeviceGpu').onclick = () => setRenderDevice('gpu');
  $('btnDeviceCpu').onclick = () => setRenderDevice('cpu');

  $('btnPickOutputDir').onclick = async () => {
    const r = await api.pickPath('folder', $('outputDirInput').value);
    if (r.path) {
      $('outputDirInput').value = r.path;
      savePatch({ output_dir: r.path });
    }
  };
  $('outputDirInput').onchange = (e) => savePatch({ output_dir: e.target.value });
  $('resPreset').onchange = (e) => {
    if (!e.target.value) return;
    const [w, h] = e.target.value.split('x').map(Number);
    $('vidW').value = w;
    $('vidH').value = h;
    updateExportBadge();
    savePatch({ video: { width: w, height: h } });
  };
  $('vidW').onchange = (e) => { updateExportBadge(); savePatch({ video: { width: Number(e.target.value) } }); };
  $('vidH').onchange = (e) => { updateExportBadge(); savePatch({ video: { height: Number(e.target.value) } }); };
  $('vidFps').onchange = (e) => { updateExportBadge(); savePatch({ video: { fps: Number(e.target.value) } }); };
  $('vidFormat').onchange = (e) => { updateExportBadge(); savePatch({ video: { format: e.target.value } }); };
  $('vidCodec').onchange = (e) => savePatch({ video: { codec: e.target.value } });
  $('vidQualityMode').onchange = (e) => {
    toggleQualityFields();
    savePatch({ video: { quality_mode: e.target.value } });
  };
  $('vidCrf').oninput = (e) => { $('vidCrfVal').textContent = e.target.value; };
  $('vidCrf').onchange = (e) => savePatch({ video: { crf: Number(e.target.value) } });
  $('vidBitrate').onchange = (e) => savePatch({ video: { bitrate: e.target.value } });
  $('vidPreset').onchange = (e) => savePatch({ video: { preset: e.target.value } });
  $('ffmpegPathInput').onchange = async (e) => {
    await savePatch({ ffmpeg_path: e.target.value });
    renderDevices = await api.getRenderDevices(true);
    updateDeviceButtons();
  };
  $('browserPathInput').onchange = (e) => savePatch({ browser_path: e.target.value });

  // Unified clip controls (shared between timeline and export tab)
  $('useClip').onchange = updateClip;
  $('btnScopeFull').onclick = () => { $('useClip').checked = false; updateClip(); };
  $('btnScopeClip').onclick = () => { $('useClip').checked = true; updateClip(); };
  $('btnClipClear').onclick = () => { $('useClip').checked = false; updateClip(); showToast('已恢复整曲导出'); };
  for (const side of ['Start', 'End']) {
    const field = $('clip' + side);
    field.oninput = () => { $('useClip').checked = true; updateClip(); };
    $('set' + side).onclick = () => {
      if (!currentSession?.loaded) return;
      field.value = $('previewScrubber').value;
      field.oninput();
    };
  }
  $('btnClipIn').onclick = () => {
    if (!currentSession?.loaded) return;
    $('clipStart').value = $('previewScrubber').value;
    $('useClip').checked = true;
    updateClip();
    showToast('已设起点 ' + fmtTime(Number($('clipStart').value)));
  };
  $('btnClipOut').onclick = () => {
    if (!currentSession?.loaded) return;
    $('clipEnd').value = $('previewScrubber').value;
    $('useClip').checked = true;
    updateClip();
    showToast('已设终点 ' + fmtTime(Number($('clipEnd').value)));
  };

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closePopovers();
      $('beatmapModal').classList.remove('open');
      return;
    }
    if (!currentSession?.loaded || isRendering || document.querySelector('.modal-backdrop.open')) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && t.nodeType === 1) {
      if (t.isContentEditable || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT') return;
      if (t.tagName === 'INPUT' && !['range', 'checkbox', 'radio', 'button', 'submit', 'reset', 'color', 'file'].includes((t.type || 'text').toLowerCase())) return;
    }
    if (e.key === 'i' || e.key === 'I') $('btnClipIn').click();
    if (e.key === 'o' || e.key === 'O') $('btnClipOut').click();
  });

  $('btnStartRender').onclick = async () => {
    try {
      const outName = $('outputFilenameInput').value.trim();
      const clip = updateClip();
      if ($('useClip').checked && !clip) throw new Error($('clipSummary').textContent);
      const res = await api.startRender(outName, clip);
      setRenderLocked(true);
      updateRenderBanner(res.status);
      startRenderPolling();
    } catch (e) {
      showToast(e.message);
    }
  };
  $('btnCancelRender').onclick = async () => {
    await api.cancelRender();
  };
}

function initLayoutResizers() {
  // Right sidebar width resizer
  const sbResizer = $('sidebarResizer');
  const applySidebarWidth = (w) => {
    const maxW = Math.max(360, Math.min(720, window.innerWidth - 420));
    const clamped = Math.max(320, Math.min(maxW, Math.round(w)));
    document.documentElement.style.setProperty('--sidebar-w', `${clamped}px`);
    return clamped;
  };
  const savedSb = Number(localStorage.getItem('om_sidebar_width'));
  if (Number.isFinite(savedSb) && savedSb >= 320) {
    applySidebarWidth(savedSb);
  }
  sbResizer.addEventListener('pointerdown', (e) => {
    if (window.innerWidth < 1080) return;
    e.preventDefault();
    const sidebar = document.querySelector('.col-right');
    const startX = e.clientX;
    const startW = sidebar.getBoundingClientRect().width;
    sbResizer.classList.add('dragging');
    document.body.classList.add('is-resizing-col');
    let latestW = startW;
    const onMove = (ev) => {
      latestW = applySidebarWidth(startW + (startX - ev.clientX));
    };
    const onUp = () => {
      sbResizer.classList.remove('dragging');
      document.body.classList.remove('is-resizing-col');
      localStorage.setItem('om_sidebar_width', String(latestW));
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
  sbResizer.addEventListener('dblclick', () => {
    localStorage.removeItem('om_sidebar_width');
    document.documentElement.style.removeProperty('--sidebar-w');
    showToast('已重置右侧栏宽度');
  });

  // Left preview stage height resizer (keeps exact 16:9 inside shell)
  const shell = $('previewStageShell');
  const wrap = $('previewWrap');
  const stResizer = $('stageResizer');
  let customStageH = Number(localStorage.getItem('om_stage_height'));
  if (!Number.isFinite(customStageH) || customStageH < 180) customStageH = null;

  const applyStageGeometry = () => {
    const shellW = Math.max(1, shell.clientWidth);
    if (customStageH == null) {
      shell.style.height = '';
      wrap.style.width = '100%';
      wrap.style.height = '';
      return;
    }
    const maxH = Math.max(240, Math.round((shellW * 9) / 16));
    const h = Math.max(180, Math.min(maxH, Math.round(customStageH)));
    const w = Math.round((h * 16) / 9);
    shell.style.height = `${h}px`;
    wrap.style.width = `${Math.min(shellW, w)}px`;
    wrap.style.height = `${h}px`;
  };

  applyStageGeometry();
  new ResizeObserver(applyStageGeometry).observe(shell);

  stResizer.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    const startY = e.clientY;
    const startH = shell.getBoundingClientRect().height;
    stResizer.classList.add('dragging');
    document.body.classList.add('is-resizing-row');
    const onMove = (ev) => {
      const shellW = Math.max(1, shell.clientWidth);
      const maxH = Math.max(240, Math.round((shellW * 9) / 16));
      customStageH = Math.max(180, Math.min(maxH, Math.round(startH + (ev.clientY - startY))));
      applyStageGeometry();
    };
    const onUp = () => {
      stResizer.classList.remove('dragging');
      document.body.classList.remove('is-resizing-row');
      if (customStageH != null) localStorage.setItem('om_stage_height', String(customStageH));
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
  stResizer.addEventListener('dblclick', () => {
    customStageH = null;
    localStorage.removeItem('om_stage_height');
    applyStageGeometry();
    showToast('已重置播放器高度');
  });
}

async function init() {
  wireEvents();
  try {
    const data = await api.getConfig();
    renderDevices = data.render_devices || renderDevices;
    hydrateControls(data.config);
    populateSkins(data.osu_summary.skins, data.config.selected_skin);
    allPlugins = data.plugins || [];
    pluginsUI.setPlugins(allPlugins, false);
    preview.syncPlugins(allPlugins);

    if (data.scan_status && data.scan_status.scanning) {
      updateScanUI(data.scan_status);
      startScanPolling();
    } else if (data.osu_summary.valid) {
      $('osuScanSummary').textContent = formatOsuSummary(data.osu_summary);
      const repRes = await api.searchReplays('');
      renderReplaysList(repRes.replays);
    } else {
      $('osuDirDetails').open = true;
    }
    renderSessionInfo(data.session);

    if (data.render_status && data.render_status.rendering) {
      setRenderLocked(true);
      updateRenderBanner(data.render_status);
      startRenderPolling();
    }
  } catch (e) {
    showToast(e.message);
  }
}

init();
