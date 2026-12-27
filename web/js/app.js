import { t as tr, pluginName, backendMessage, setLanguage, translateShell } from './i18n.js';
import { api } from './api.js';
import { $, $$, fill, clamp, fmt, parseTime, toast } from './ui.js';
import { applyMd3Theme } from './theme.js';
import { createPlayer } from './player.js';
import { createTimeline, on, color, saveMarkers } from './markers.js';
import { analyse } from './reports.js';
import { createViews } from './views.js';
import { PreviewController } from './preview.js';

const cfg = { name: '' };
const st = {
  cfg,
  tab: 'replays',
  session: null,
  sel: null,
  clip: null,
  filter: 'all',
  q: '',
  status: {},
  replays: [],
  plugins: [],
  summary: {},
  devices: {},
};
const ui = createViews(st);
const preview = new PreviewController({
  imgEl: $('#frame'),
  layerEl: $('#hits'),
  wrapEl: $('#stage'),
  onSelectPlugin: select,
  onPluginMoved: (id, geometry) => run(() => updatePlugin(id, geometry)),
});
const player = createPlayer(preview, st);
const timeline = createTimeline(st, player, () => {
  if (st.tab !== 'export') return;
  if (!$('#body [data-clip]')) return render();
  for (const input of $$('[data-clip]')) input.value = fmt(st.clip[input.dataset.clip], 3);
  $('#rangeSummary').textContent = ui.clipSummary();
  ui.foot();
});
const plugin = (id) => st.plugins.find((p) => 'plugin:' + p.id === id);
const close = () => $('#dlg').close();
const theme = () => {
  applyMd3Theme(cfg.seed, cfg.mode);
  timeline.draw();
};
const paths = {
  osu: 'osu_dir',
  skin: 'selected_skin',
  speed: 'scroll_speed',
  bpm: 'scale_scroll_with_bpm',
  bright: 'bg_dim',
  blur: 'bg_blur',
  hp: 'native.show_hp_bar',
  err: 'native.show_hit_error_bar',
  result: 'native.show_result_screen',
  resultSec: 'native.result_duration_sec',
  fadeIn: 'native.fade_in_sec',
  fadeOut: 'native.fade_out_sec',
  hits: 'audio.enable_hitsounds',
  music: 'audio.music_volume',
  sfx: 'audio.sfx_volume',
  w: 'video.width',
  h: 'video.height',
  fps: 'video.fps',
  fmt: 'video.format',
  dev: 'video.render_device',
  codec: 'video.codec',
  preset: 'video.preset',
  qmode: 'video.quality_mode',
  crf: 'video.crf',
  rate: 'video.bitrate',
  dir: 'output_dir',
  ffmpeg: 'ffmpeg_path',
  browser: 'browser_path',
  seed: 'theme.seed_color',
  mode: 'theme.mode',
};
function hydrate(config) {
  for (const [key, path] of Object.entries(paths))
    cfg[key] = path.split('.').reduce((obj, k) => obj[k], config);
  cfg.bright = 100 - cfg.bright;
  st.path = config.selected_replay;
  theme();
}

// Keep changes in order, including the blur immediately before clicking Export.
let writes = Promise.resolve();
function enqueue(task) {
  const next = writes.then(task);
  writes = next.catch(() => {});
  return next;
}
async function run(action) {
  try {
    await action();
  } catch (err) {
    toast(backendMessage(err.message));
  }
}
function save(values) {
  Object.assign(cfg, values);
  const patch = {};
  for (const [key, value] of Object.entries(values)) {
    const [root, sub] = paths[key].split('.');
    if (sub) (patch[root] ??= {})[sub] = value;
    else patch[root] = key === 'bright' ? 100 - value : value;
  }
  if (st.status.phase && !st.locked) st.status = {};
  ui.foot();
  return enqueue(async () => {
    const result = await api.updateConfig(patch);
    if ('ffmpeg' in values) {
      st.devices = await api.getRenderDevices(true);
      if (st.tab === 'export') render();
    }
    if (result.session?.loaded && result.session.session_id === st.session?.session_id) {
      st.session = result.session;
      const oldEnd = st.max;
      bounds();
      if (st.max !== oldEnd) {
        if (st.clip) {
          if (st.clip[1] === oldEnd || st.clip[1] > st.max) st.clip[1] = st.max;
          if (st.clip[0] >= st.clip[1]) st.clip = null;
        }
        timeline.load(st.session);
        if (st.t > st.max) player.seek(st.max);
        if (st.tab === 'export') render();
      }
      if (!patch.video && !patch.audio) refresh();
    }
  });
}
function refresh() {
  preview.hp = cfg.hp;
  preview.err = cfg.err;
  if (st.session) preview.scheduleRefresh(st.t, true);
}
function render(keep = true) {
  const body = $('#body'),
    y = body.scrollTop;
  $('#app').classList.toggle('locked', !!st.locked);
  for (const tab of $$('[role=tab]')) {
    tab.setAttribute('aria-selected', tab.dataset.tab === st.tab);
    tab.disabled = !st.session && tab.dataset.tab !== 'replays';
  }
  $('#openSettings').disabled = !!st.locked;
  $('#deck').inert = !st.session || !!st.locked;
  body.innerHTML = (st.locked ? `<p class="lockmsg">${tr('locked')}</p>` : '') + ui.views[st.tab]();
  body.scrollTop = keep ? y : 0;
  body.querySelectorAll('input[type=range]').forEach(fill);
  if (!st.devices.gpu_available && $('[data-dev=gpu]')) $('[data-dev=gpu]').disabled = true;
  ui.header();
  ui.foot();
  if (st.locked)
    $$('#body :is(input,select,button),#deck :is(input,select,button)').forEach((el) => (el.disabled = true));
  preview.setSelectedPlugin(st.sel);
}
function select(id) {
  st.sel = id;
  st.tab = 'look';
  render(false);
}
function bounds() {
  st.min = Math.round(st.session.timeline.start_ms);
  st.max = Math.round(st.session.timeline.total_end_ms);
}
function load(session, keep = false) {
  st.session = session?.loaded ? session : null;
  st.sel = null;
  st.tab = st.session ? 'score' : 'replays';
  if (!keep) {
    st.clip = null;
    st.status = {};
    st.mapOpen = false;
  }
  player.load(st.session);
  analyse(st.session);
  if (st.session) {
    cfg.skin = session.skin.id;
    const bm = session.beatmap;
    bounds();
    if (bm.has_background) $('#thumb').src = '/api/beatmap/background?t=' + Date.now();
    player.display(keep ? st.t : bm.first_object_time + (bm.last_object_time - bm.first_object_time) * 0.38);
    preview.analysis = session.analysis;
    preview.syncPlugins(st.plugins);
    refresh();
  }
  timeline.load(st.session);
  render(keep);
}

async function review(choice) {
  const { session_id, input_review } = st.session;
  const target = input_review.report?.hypotheses[choice ?? input_review.choice]?.resume_ms;
  $$('[name=tap],[data-act=probe]').forEach((el) => (el.disabled = true));
  try {
    const result = await api.reviewInput(session_id, choice);
    if (st.session?.session_id !== session_id) return;
    if (choice === 'probe') st.session.input_review = result.session.input_review;
    else {
      load(result.session, true);
      if (target != null) player.seek(target - 1000);
    }
  } finally {
    render();
  }
}

let replayRequest = 0,
  mapRequest = 0,
  pendingPath,
  maps = [];
async function searchReplays() {
  const request = ++replayRequest;
  const res = await api.searchReplays(st.q);
  if (request !== replayRequest) return;
  st.replays = res.replays;
  st.total = res.total;
  if ($('#library') && !st.locked) $('#library').innerHTML = ui.replayList();
}
async function searchMaps(q = '') {
  const request = ++mapRequest;
  const result = await api.searchBeatmaps(q);
  if (request !== mapRequest || !$('#mapList')) return;
  maps = result.beatmaps;
  $('#mapList').innerHTML = ui.mapList(maps);
}
async function pickMap(path) {
  pendingPath = path;
  ui.beatmaps();
  await searchMaps();
}
async function openSession(path, map) {
  close();
  await enqueue(async () => {
    const res = await api.loadSession(path, map, cfg.skin);
    st.path = path;
    load(res.session);
  });
}

let scanTimer;
async function scan(dir) {
  if (!dir) throw Error(tr('enterFolder'));
  st.scan = (await api.scanOsu(dir, !!st.ignore)).scan_status;
  cfg.osu = dir;
  close();
  st.tab = 'replays';
  st.sel = null;
  render(false);
  pollScan();
}
function pollScan() {
  clearTimeout(scanTimer);
  scanTimer = setTimeout(async () => {
    try {
      const res = await api.getScanStatus();
      st.scan = res.scan_status;
      if (st.scan.scanning) {
        if (!st.session) ui.header();
        if ($('#scanProgress')) $('#scanProgress').innerHTML = ui.scanProgress();
        pollScan();
        return;
      }
      if (res.summary) st.summary = res.summary;
      if (st.scan.phase === 'error') toast(backendMessage(st.scan.error) || tr('scanFailed'));
      else toast(tr('scanned'));
      await searchReplays();
      if (!st.session && res.session?.loaded) load(res.session);
      else render();
      if ($('#dlg').open && $('#osuDir')) ui.settings();
    } catch (err) {
      toast(backendMessage(err.message));
    }
  }, 250);
}
async function demo() {
  close();
  clearTimeout(scanTimer);
  await enqueue(async () => {
    const res = await api.createDemo();
    st.scan = null;
    st.summary = res.summary;
    cfg.osu = res.summary.osu_dir;
    st.q = '';
    st.filter = 'all';
    st.replays = res.replays;
    st.total = res.replays.length;
    st.path = (await api.getConfig()).config.selected_replay;
    load(res.session);
  });
}

function setRenderLocked(value) {
  st.locked = value;
  if (value) {
    close();
    player.pause();
  } else $$('#deck :is(input,select,button)').forEach((el) => (el.disabled = false));
  preview.setLocked(value);
  render();
}
function pollRender() {
  setTimeout(async () => {
    try {
      st.status = await api.getRenderStatus();
      if (!st.status.rendering) {
        setRenderLocked(false);
        if (st.status.phase === 'cancelled') toast(tr('cancelled'));
        else if (st.tab !== 'export')
          toast(
            st.status.phase === 'done' ? tr('doneToast') : tr('failedToast'),
          );
        return;
      }
      ui.foot();
    } catch (err) {
      toast(backendMessage(err.message));
    }
    pollRender();
  }, 400);
}
async function start() {
  st.status = {};
  st.starting = true;
  st.cancelRequested = false;
  setRenderLocked(true);
  try {
    await writes;
    st.status = (await api.startRender(cfg.name.trim(), st.clip)).status;
    st.starting = false;
    if (st.cancelRequested) run(() => api.cancelRender());
    pollRender();
  } catch (err) {
    st.status = { phase: 'error', error: err.message };
    setRenderLocked(false);
  }
}

function updatePlugin(id, patch) {
  const p = plugin(id);
  return enqueue(async () => {
    const result = await api.updatePlugin(p.id, patch);
    Object.assign(p, result.plugin);
    preview.syncPlugins(st.plugins);
    if (p.supports_on_lane || patch.enabled) refresh();
    if (st.tab === 'look' && (!st.sel || patch.settings?.renderMode || patch.settings?.barStyle)) render();
  });
}
function bulk(enable) {
  return enqueue(async () => {
    for (const p of st.plugins) if (!enable || p.builtin) await api.updatePlugin(p.id, { enabled: enable });
    st.plugins = (await api.listPlugins()).plugins;
    preview.syncPlugins(st.plugins);
    refresh();
    render();
  });
}
async function imported(request) {
  const res = await request;
  st.plugins = res.plugins;
  preview.syncPlugins(st.plugins);
  select('plugin:' + res.plugin.id);
  refresh();
  toast(tr('imported', { name: pluginName(res.plugin) }));
}
const actions = {
  back: () => {
    st.sel = null;
    render(false);
  },
  settings: ui.settings,
  close,
  demo,
  go: start,
  cancel: async () => {
    if (st.starting) {
      st.cancelRequested = true;
      return;
    }
    await api.cancelRender();
  },
  in: () => timeline.setClip(0, st.t),
  out: () => timeline.setClip(1, st.t),
  scan: async () => {
    const { path } = await api.pickPath('folder', cfg.osu);
    if (path) await scan(path);
  },
  osudir: async () => {
    const { path } = await api.pickPath('folder', $('#osuDir').value);
    if (path) $('#osuDir').value = path;
  },
  rescan: () => scan($('#osuDir').value.trim()),
  openosr: async () => {
    const { path } = await api.pickPath('osr', cfg.osu);
    if (path) await pickMap(path);
  },
  openosu: async () => {
    const { path } = await api.pickPath('osu', cfg.osu);
    if (path) await openSession(pendingPath, path);
  },
  outdir: async () => {
    const { path } = await api.pickPath('folder', cfg.dir);
    if (path) {
      await save({ dir: path });
      render();
    }
  },
  beatmap: () => pickMap(st.path),
  probe: () => enqueue(() => review('probe')),
  sync: async () => {
    const settings = await api.stableScroll();
    await save({ speed: settings.scroll_speed, bpm: settings.scale_scroll_with_bpm });
    render();
    toast(tr('synced', { n: cfg.speed }));
  },
  allon: () => bulk(true),
  alloff: () => bulk(false),
  importzip: () => $('#zip').click(),
  importdir: async () => {
    const { path } = await api.pickPath('folder');
    if (path) await imported(api.importPluginPath(path));
  },
  askdel: ui.delPlugin,
  del: async () => {
    const p = plugin(st.sel);
    if (!p || p.builtin) return;
    close();
    const res = await api.deletePlugin(p.id);
    st.plugins = res.plugins;
    preview.syncPlugins(st.plugins);
    actions.back();
    toast(tr('deleted', { name: pluginName(p) }));
  },
};
function setTheme(patch) {
  const dir = $('#osuDir').value;
  const result = save(patch);
  theme();
  ui.settings();
  $('#osuDir').value = dir;
  return result;
}
document.addEventListener('click', (e) =>
  run(async () => {
    const b = e.target.closest('button');
    if (!b || b.disabled) return;
    const d = b.dataset;
    if (d.tab) {
      st.tab = d.tab;
      st.sel = null;
      render(false);
      return;
    }
    if (st.locked && d.act !== 'cancel') return;
    if (d.act) {
      e.preventDefault();
      return actions[d.act]();
    }
    if (d.kind) {
      on.has(d.kind) ? on.delete(d.kind) : on.add(d.kind);
      saveMarkers();
      timeline.draw();
      render();
    }
    if (d.seek) player.seek(+d.seek);
    if (d.open) select(d.open);
    if (d.filter) {
      st.filter = d.filter;
      render();
    }
    if (d.rep) {
      const r = st.replays[d.rep];
      return r.matched_beatmap ? openSession(r.path, r.matched_beatmap.path) : pickMap(r.path);
    }
    if (d.map) return openSession(pendingPath, maps[d.map].path);
    if (d.scope) {
      st.clip = d.scope === 'clip' ? st.clip || [st.min, st.max] : null;
      render();
      timeline.draw();
    }
    if (d.res) {
      const [w, h] = d.res.split('x').map(Number);
      await save({ w, h });
      render();
    }
    if (d.dev) {
      await save({ dev: d.dev });
      render();
    }
    if (d.seed) return setTheme({ seed: d.seed });
    if (d.mode) return setTheme({ mode: d.mode });
  }),
);

let searchTimer, lineTimer;
document.addEventListener('input', (e) => {
  const t = e.target;
  if (t.type === 'range') {
    fill(t);
    const out = t.closest('label')?.querySelector('output');
    if (out) out.textContent = t.value;
    if (t.closest('.key-lines')) {
      const p = plugin(st.sel);
      const frame = preview.frames.get(p.id);
      if (frame && preview.lastBundle) {
        // Playback sends the same settings with every frame during the drag.
        const settings = p.config.settings;
        settings[t.dataset.ps] = +t.value;
        frame.iframe.contentWindow.postMessage({ type: 'om:frame', bundle: preview.lastBundle, settings }, '*');
      } else if (p.config.enabled && !lineTimer) {
        // Native preview rebuilds the renderer. Limit updates while dragging.
        lineTimer = setTimeout(() => {
          lineTimer = null;
          if (t.isConnected && !st.locked)
            run(() => updatePlugin(st.sel, { settings: { [t.dataset.ps]: +t.value } }));
        }, 120);
      }
    }
  }
  if (t.id === 'q' || t.id === 'mapQuery') {
    clearTimeout(searchTimer);
    if (t.id === 'q') st.q = t.value;
    searchTimer = setTimeout(() => run(t.id === 'q' ? searchReplays : () => searchMaps(t.value)), 150);
  }
  if (t.dataset.pc === 'opacity')
    preview.frames.get(plugin(st.sel).id)?.iframe.style.setProperty('opacity', t.value / 100);
});
document.addEventListener('change', (e) =>
  run(async () => {
    if (st.locked) return;
    const t = e.target,
      d = t.dataset;
    if (t.type === 'number' && (t.value === '' || !t.checkValidity())) {
      toast(tr('invalid'));
      render();
      return;
    }
    const v = t.type === 'checkbox' ? t.checked : ['range', 'number'].includes(t.type) ? +t.value : t.value;
    if (t.id === 'language') {
      const dir = $('#osuDir').value;
      setLanguage(v);
      player.localize();
      preview.localize();
      timeline.draw();
      render();
      ui.settings();
      $('#osuDir').value = dir;
      $('#language').focus({ preventScroll: true });
      return;
    }
    if (t.id === 'zip') {
      const file = t.files[0];
      t.value = '';
      if (file) await imported(api.importPluginZip(file));
    }
    if (t.id === 'ignore') st.ignore = v;
    if (d.k === 'name') {
      cfg.name = v;
      return;
    }
    if (d.k) {
      const result = save({ [d.k]: v });
      if (['hits', 'qmode'].includes(d.k)) render();
      if (d.k === 'w' || d.k === 'h')
        for (const el of $$('[data-res]'))
          el.setAttribute('aria-pressed', el.dataset.res === cfg.w + 'x' + cfg.h);
      return result;
    }
    if (d.tog) {
      if (plugin(d.tog)) return updatePlugin(d.tog, { enabled: v });
      const result = save({ [d.tog]: v });
      render();
      return result;
    }
    if (d.pc) return updatePlugin(st.sel, { [d.pc]: d.pc === 'opacity' ? v / 100 : v });
    if (d.ps) {
      clearTimeout(lineTimer);
      lineTimer = null;
      return updatePlugin(st.sel, { settings: { [d.ps]: v } });
    }
    if (d.color) {
      color[d.color] = v;
      saveMarkers();
      timeline.draw();
      render();
    }
    if (t.name === 'tap') return enqueue(() => review(JSON.parse(v)));
    if (d.clip) {
      const n = parseTime(v);
      if (n == null) {
        toast(tr('timeFormat'));
        t.value = fmt(st.clip[d.clip], 3);
      } else timeline.setClip(+d.clip, n);
    }
    if (d.seedpick !== undefined) return setTheme({ seed: v });
  }),
);
document.addEventListener(
  'toggle',
  (e) => {
    if (e.target.id === 'adv') st.adv = e.target.open;
    if (e.target.id === 'mapd') st.mapOpen = e.target.open;
  },
  true,
);
function hot(id, value) {
  for (const el of $$('.hit,.el'))
    if ((el.dataset.id || el.dataset.el) === id) el.classList.toggle('hot', !!value);
}
document.addEventListener('pointerover', (e) => {
  const r = e.target.closest('.el');
  $$('.hit.hot').forEach((h) => {
    if (!h.matches(':hover')) h.classList.remove('hot');
  });
  if (r) hot(r.dataset.el, 1);
});
document.addEventListener('pointerout', (e) => {
  const r = e.target.closest('.el');
  if (r && !r.contains(e.relatedTarget)) hot(r.dataset.el, 0);
});

const skip = (dir) => player.seek(st.t + dir * 5000);
$('#back').onclick = () => skip(-1);
$('#fwd').onclick = () => skip(1);
$('#play').onclick = player.toggle;
$('#prevMark').onclick = () => timeline.jump(-1);
$('#nextMark').onclick = () => timeline.jump(1);
$('#openSettings').onclick = ui.settings;
document.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && e.target.matches('input[type=number],input[type=text]')) e.target.blur();
  if (
    st.locked ||
    !st.session ||
    e.altKey ||
    e.metaKey ||
    e.ctrlKey ||
    $('#dlg').open ||
    e.target.matches('input:not([type=range],[type=checkbox]),select')
  )
    return;
  const dir = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (dir) {
    e.preventDefault();
    if (e.target.matches('.grip')) {
      const i = e.target.id === 'gripR' ? 1 : 0;
      return timeline.setClip(i, (st.clip || [st.min, st.max])[i] + dir * 100);
    }
    return skip(dir);
  }
  if (e.code === 'Space' && !e.target.matches('summary,.sw,button:focus-visible:not(#play)')) {
    e.preventDefault();
    if (!e.repeat) player.toggle();
  }
  if (e.key === 'Home') {
    e.preventDefault();
    player.seek(st.min);
  }
  if (e.key === '[') timeline.jump(-1);
  if (e.key === ']') timeline.jump(1);
  if (/^i$/i.test(e.key)) actions.in();
  if (/^o$/i.test(e.key)) actions.out();
  if (e.key === 'Escape' && st.sel) actions.back();
});

function setWidth(w) {
  document.documentElement.style.setProperty(
    '--panel',
    clamp(w, 320, Math.min(620, innerWidth - 480)) + 'px',
  );
}
const split = $('#split');
split.onpointerdown = (e) => {
  e.preventDefault();
  const width = $('.panel').offsetWidth;
  split.setPointerCapture(e.pointerId);
  split.onpointermove = (m) => setWidth(width + e.clientX - m.clientX);
  split.onlostpointercapture = () => {
    split.onpointermove = null;
    localStorage.setItem('om_sidebar_width', $('.panel').offsetWidth);
  };
};
split.ondblclick = () => {
  localStorage.removeItem('om_sidebar_width');
  document.documentElement.style.removeProperty('--panel');
};
if (+localStorage.om_sidebar_width) setWidth(+localStorage.om_sidebar_width);

translateShell();
applyMd3Theme('#6750A4');
fill($('#vol'));
$('#app').inert = true;
run(async () => {
  const data = await api.getConfig();
  st.devices = data.render_devices;
  st.plugins = data.plugins;
  st.summary = data.osu_summary;
  st.scan = data.scan_status;
  hydrate(data.config);
  load(data.session);
  if (data.render_status?.rendering) {
    st.status = data.render_status;
    setRenderLocked(true);
    pollRender();
  }
  $('#app').inert = false;
  if (st.scan?.scanning) pollScan();
  else if (st.summary.valid) await searchReplays();
});
