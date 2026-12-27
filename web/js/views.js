import { t as tr, language, languageNames, pluginName, backendMessage } from './i18n.js';
import { $, esc, fmt, nf, clamp } from './ui.js';
import { score, differs } from './reports.js';
import { pluginPage } from './plugins_ui.js';

export function createViews(st) {
  const { cfg } = st;
  const skinName = (skin) => skin.id === '__default__' ? tr('defaultSkin') : skin.name;
  const range = (k, label, min, max, unit = '', step = 1) =>
    `<label class="f"><span>${label}<b><output>${esc(cfg[k])}</output>${unit}</b></span><input type="range" data-k="${k}" min="${min}" max="${max}" step="${step}" value="${esc(cfg[k])}"></label>`;
  const sw = (k, label) =>
    `<label class="f line"><span>${label}</span><input class="sw" type="checkbox" data-k="${k}" ${cfg[k] ? 'checked' : ''}></label>`;
  const numb = (k, label, a = '') =>
    `<label class="f"><span>${label}</span><input type="number" data-k="${k}" value="${esc(cfg[k])}" ${a}></label>`;
  const pick = (k, label, opts) =>
    `<label class="f"><span>${label}</span><select data-k="${k}">${opts.map(([v, t]) => `<option value="${esc(v)}" ${String(cfg[k]) === String(v) ? 'selected' : ''}>${esc(t)}</option>`).join('')}</select></label>`;
  const seg = (name, val, opts) =>
    `<div class="seg" role="group">${opts.map(([v, t]) => `<button data-${name}="${v}" aria-pressed="${String(v) === String(val)}">${t}</button>`).join('')}</div>`;
  const chev = '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>';

  function replayList() {
    const { replays, filter } = st;
    const missing = replays.filter((r) => !r.matched_beatmap).length;
    const filters = seg('filter', filter, [
      ['all', tr('all') + ' ' + replays.length],
      ['ok', tr('matched') + ' ' + (replays.length - missing)],
      ['miss', tr('missing') + ' ' + missing],
    ]);
    const rows = replays
      .map((r, i) => {
        const bm = r.matched_beatmap;
        if (filter !== 'all' && (filter === 'ok') !== !!bm) return '';
        const title = bm ? mapTitle(bm) : r.filename;
        return `<button class="rep" data-rep="${i}" aria-current="${st.path === r.path}" title="${esc(title)} · ${esc(r.username)} · ${nf(r.score)}">
      <strong>${esc(title)}</strong><strong class="r">${esc(r.grade.replace(/^XH?$/, 'SS').replace('SH', 'S'))}</strong>
      <span>${bm ? esc(bm.version + ' · ' + r.username) : `<span class="warn">${tr('chooseMap')}</span>`}</span>
      <span class="r">${esc(r.mods_text)} ${r.accuracy.toFixed(2)}%</span></button>`;
      })
      .join('');
    return `<div style="margin-top:10px">${filters}</div>
    ${st.total > replays.length ? `<p class="hint">${tr('limit', { total: st.total, count: replays.length })}</p>` : ''}
    <div class="list">${rows || `<p class="dim">${tr('noMatches')}</p>`}</div>`;
  }
  function mapTitle(bm) {
    return (bm.artist_unicode || bm.artist) + ' - ' + (bm.title_unicode || bm.title);
  }
  function scanProgress() {
    const scan = st.scan;
    if (!scan?.scanning) return '';
    const phase = { beatmaps: tr('scanMaps'), skins: tr('scanSkins'), replays: tr('scanReplays'), saving_cache: tr('cache') };
    const pct = clamp(Math.round(scan.progress || 0), 0, 100);
    return `<p>${phase[scan.phase] || tr('scanning')} ${scan.total ? scan.current + '/' + scan.total : ''} · ${pct}%</p><div class="track"><b style="width:${pct}%"></b></div>`;
  }
  const views = {
    replays() {
      if (!st.summary.valid && !st.replays.length)
        return `<section class="s"><h2>${tr('empty')}</h2><p class="dim">${tr('emptyHint')}</p><p style="margin-top:14px"><button class="btn" data-act="openosr">${tr('openOsr')}</button></p></section>`;
      return `<div class="inrow"><input type="search" id="q" placeholder="${tr('search')}" value="${esc(st.q)}"><button class="btn" data-act="openosr">${tr('open')}</button></div><div id="library">${replayList()}</div>`;
    },
    score: () => score(st.session, st),
    look() {
      const P = st.plugins,
        S = st.session;
      if (st.sel) return detail(st.sel);
      const row = (id, name, sub, tog) =>
        `<div class="el ${tog === undefined ? 'notog' : ''} ${tog === false ? 'offd' : ''}" data-el="${esc(id)}"><button data-open="${esc(id)}">${esc(name)}<small>${esc(sub || '')}</small>${chev}</button>${tog === undefined ? '' : `<input class="sw" type="checkbox" data-tog="${esc(id)}" ${tog ? 'checked' : ''} aria-label="${tr('showName', { name: esc(name) })}">`}</div>`;
      return `<div class="lockable"><p class="hint" style="margin-bottom:14px">${tr('lookHint')}</p>
      <section class="s"><h2>${tr('game')}</h2>${row('lane', tr('lane'), `${skinName(S.skin)} · ${tr('scroll')} ${cfg.speed}`)}${row('bg', tr('bg'), `${tr('brightness')} ${cfg.bright}%`)}${row('hp', tr('hp'), '', cfg.hp)}${row('err', tr('hitBar'), '', cfg.err)}${row('result', tr('results'), cfg.result ? tr('seconds', { n: cfg.resultSec }) : '', cfg.result)}</section>
      <section class="s"><h2>${tr('plugins')} <small>${tr('enabled', { n: P.filter((p) => p.config.enabled).length, total: P.length })}</small></h2>${P.map((p) => row('plugin:' + p.id, pluginName(p), p.builtin ? '' : tr('importedPlugin'), p.config.enabled)).join('')}
      <div class="g2" style="margin-top:12px;gap:8px"><button class="btn" data-act="allon">${tr('enableBuiltins')}</button><button class="btn" data-act="alloff">${tr('disableAll')}</button><button class="btn" data-act="importzip">${tr('importZip')}</button><button class="btn" data-act="importdir">${tr('importFolder')}</button></div><p class="hint" style="margin-top:8px">${tr('tosu')}</p></section></div>`;
    },
    export() {
      const T0 = st.min,
        T1 = st.max;
      const c = st.clip || [T0, T1],
        res = `${cfg.w}x${cfg.h}`,
        known = ['1280x720', '1920x1080', '2560x1440', '3840x2160'];
      return `<div class="lockable"><section class="s"><h2>${tr('range')}</h2>${seg(
        'scope',
        st.clip ? 'clip' : 'full',
        [
          ['full', tr('full')],
          ['clip', tr('clip')],
        ],
      )}
      ${st.clip ? `<div class="g2"><label class="f"><span>${tr('start')}<button class="link" data-act="in">${tr('useTime')}</button></span><input type="text" class="num" data-clip="0" value="${fmt(c[0], 3)}"></label><label class="f"><span>${tr('end')}<button class="link" data-act="out">${tr('useTime')}</button></span><input type="text" class="num" data-clip="1" value="${fmt(c[1], 3)}"></label></div>` : ''}
      <p id="rangeSummary" class="hint" style="margin-top:8px">${st.clip ? clipSummary() : tr('rangeHint')}</p></section>
      <section class="s"><h2>${tr('video')}</h2>${seg('res', known.includes(res) ? res : 'x', [
        ['1280x720', '720p'],
        ['1920x1080', '1080p'],
        ['2560x1440', '1440p'],
        ['3840x2160', '4K'],
      ])}
      <div class="g2">${numb('fps', tr('fps'), 'min="15" max="240"')}${pick('fmt', tr('format'), [
        ['mp4', 'MP4'],
        ['mkv', 'MKV'],
        ['webm', 'WebM'],
        ['mov', 'MOV'],
        ['avi', 'AVI'],
      ])}</div>
      ${cfg.qmode === 'crf' ? `<label class="f"><span>${tr('quality')}<b>CRF <output>${cfg.crf}</output></b></span><input type="range" data-k="crf" min="0" max="35" value="${cfg.crf}"><span class="hint" style="margin:0"><span>${tr('higher')}</span><span>${tr('smaller')}</span></span></label>` : ''}</section>
      <section class="s"><h2>${tr('audio')}</h2>${range('music', tr('music'), 0, 100, '%')}${sw('hits', tr('hits'))}${cfg.hits ? range('sfx', tr('sfx'), 0, 100, '%') : ''}</section>
      <section class="s"><h2>${tr('saveTo')}</h2><div class="inrow"><input type="text" data-k="dir" value="${esc(cfg.dir)}" aria-label="${tr('outDir')}"><button class="btn" data-act="outdir">${tr('browse')}</button></div><label class="f"><span>${tr('filename')}</span><input type="text" data-k="name" value="${esc(cfg.name)}" placeholder="${tr('autoName')}"></label></section>
      <details class="s" id="adv" ${st.adv ? 'open' : ''}><summary>${tr('advanced')}</summary><p style="margin:4px 0 6px">${tr('device')}</p>${seg(
        'dev',
        st.devices.gpu_available ? cfg.dev : 'cpu',
        [
          ['gpu', tr('gpu')],
          ['cpu', tr('cpu')],
        ],
      )}<p class="hint">${esc(st.devices.gpu_available ? st.devices.gpu_name || 'GPU' : tr('cpuOnly'))}</p>
      <div class="g2">${numb('w', tr('width'), 'min="320" max="7680" step="2"')}${numb('h', tr('height'), 'min="240" max="4320" step="2"')}${pick(
        'codec',
        tr('encoder'),
        [
          ['libx264', 'H.264'],
          ['libx265', 'H.265'],
          ['libvpx-vp9', 'VP9'],
          ['mpeg4', 'MPEG-4'],
        ],
      )}${pick(
        'preset',
        tr('preset'),
        ['ultrafast', 'veryfast', 'fast', 'medium', 'slow'].map((x) => [x, tr('preset.' + x)]),
      )}${pick('qmode', tr('qmode'), [
        ['crf', 'CRF'],
        ['bitrate', tr('cbr')],
      ])}${cfg.qmode === 'bitrate' ? `<label class="f"><span>${tr('bitrate')}</span><input type="text" data-k="rate" value="${esc(cfg.rate)}"></label>` : ''}</div></details></div>`;
    },
  };

  function detail(id) {
    const back =
      `<button class="backb" data-act="back"><svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>${tr('elements')}</button>`;
    const head = (t) => `<div class="lockable">${back}<h2 class="dt">${t}</h2>`;
    const D = {
      lane: () =>
        head(tr('lane')) +
        `${pick(
          'skin',
          tr('skin'),
          (st.summary.skins || []).map((s) => [s.id, skinName(s)]),
        )}${range('speed', tr('scroll'), 1, 40)}${sw('bpm', tr('bpmScroll'))}<p style="margin-top:14px"><button class="btn" data-act="sync">${tr('sync')}</button></p></div>`,
      bg: () => head(tr('bg')) + range('bright', tr('brightness'), 0, 100, '%') + range('blur', tr('blur'), 0, 30) + '</div>',
      hp: () => head(tr('hp')) + sw('hp', tr('show')) + '</div>',
      err: () => head(tr('hitBar')) + sw('err', tr('show')) + '</div>',
      result: () =>
        head(tr('results')) +
        sw('result', tr('show')) +
        `<div class="g3">${numb('resultSec', tr('duration'), 'min="0" max="30" step=".5"')}${numb('fadeIn', tr('fadeIn'), 'min="0" max="5" step=".1"')}${numb('fadeOut', tr('fadeOut'), 'min="0" max="5" step=".1"')}</div></div>`,
    };
    if (D[id]) return D[id]();

    return pluginPage(
      st.plugins.find((p) => 'plugin:' + p.id === id),
      head,
    );
  }

  function header() {
    const S = st.session;
    $('#thumb').hidden = !S?.beatmap.has_background;
    $('#facts').hidden = !S;
    $('#stage').classList.toggle('empty', !S);
    $('#deck').classList.toggle('off', !S);
    $('#welcome').hidden = !!S;
    $('#scoreDot').hidden = !S || !(differs(S.replay) || S.input_review?.available);
    $('#title').textContent = S ? mapTitle(S.beatmap) : tr('none');
    $('#subtitle').textContent = '';
    if (!S) {
      $('#welcome').innerHTML = st.scan?.scanning
        ? `<h2>${tr('loading')}</h2><div style="width:300px">` + scanProgress() + '</div>'
        : `<h2>${st.summary.valid ? tr('selectReplay') : tr('first')}</h2><p>${tr('readOnly')}</p><div class="acts"><button class="btn main" data-act="scan">${tr('selectFolder')}</button><button class="btn" data-act="demo">${tr('tryDemo')}</button></div>`;
      return;
    }
    const { beatmap: bm, replay: rep, analysis: an } = S;
    $('#subtitle').textContent = tr('subtitle', { map: bm.version, mapper: bm.creator, player: rep.username });
    $('#facts').innerHTML = [
      [tr('keys'), bm.key_count + 'K'],
      [tr('difficulty'), '★ ' + an.sunny_sr],
      [tr('dan'), an.dan?.rc_label || '—'],
      ['BPM', Math.round(an.bpm_effective || bm.base_bpm)],
    ]
      .map(([a, b]) => `<div><dt>${a}</dt><dd>${esc(b)}</dd></div>`)
      .join('');
  }

  function clipSummary() {
    const [start, end] = st.clip;
    const n = ((end - start) / st.session.timeline.clock_rate / 1000).toFixed(3);
    return tr('clipInfo', { n });
  }
  function foot() {
    const f = $('#foot'),
      tab = $('[data-tab=export]'),
      status = st.status;
    const pct = clamp(Math.round(status.progress || 0), 0, 100);
    tab.textContent = st.locked ? tr('export') + ' ' + pct + '%' : tr('export');
    tab.classList.toggle('busy', !!st.locked);
    f.hidden = st.tab !== 'export';
    if (f.hidden) {
      f.replaceChildren();
      return;
    }
    if (st.locked) {
      const meta = [
        status.total_frames && nf(status.current_frame) + ' / ' + nf(status.total_frames) + ' ' + tr('frames'),
        status.render_fps && status.render_fps + ' fps',
        status.eta_sec > 0 && tr('eta', { n: status.eta_sec }),
      ].filter(Boolean);
      if (!f.querySelector('[data-act=cancel]')) {
        f.innerHTML =
          `<div class="row-b"><b></b><span class="hint"></span></div><p class="path"></p><div class="track"><b></b></div><button class="btn wide" data-act="cancel">${tr('cancel')}</button>`;
      }
      f.querySelector('.row-b b').textContent = tr('exporting') + ' ' + pct + '%';
      f.querySelector('.hint').textContent = meta.join(' · ');
      f.querySelector('.path').textContent = backendMessage(status.message);
      f.querySelector('.track b').style.width = pct + '%';
      return;
    }
    const clip = st.clip;
    const len = (st.max - st.min) / st.session.timeline.clock_rate;
    const range = clip ? `${tr('clip')} ${fmt(clip[0])} – ${fmt(clip[1])}` : tr('full') + ' ' + fmt(len);
    const res = cfg.h === 2160 ? '4K' : cfg.h + 'p';
    const info = `${range} · ${res} ${cfg.fps} fps · ${cfg.fmt.toUpperCase()}${st.session.input_review?.choice != null ? ' · ' + tr('inferred') : ''}`;
    let result = '';
    if (status.phase === 'done') result = `<b>${tr('exported')}</b><p class="path">${esc(status.output_path)}</p>`;
    if (status.phase === 'error')
      result = `<b style="color:var(--warn)">${tr('failed')}</b><p class="path">${esc(backendMessage(status.error || status.message))} <button class="link" data-act="settings">${tr('openSettings')}</button></p>`;
    // Keep the button under the pointer when a text field commits on blur.
    if (!f.querySelector('[data-act=go]'))
      f.innerHTML =
        '<div class="result"></div><p class="sum"></p><button class="btn main wide" data-act="go"></button>';
    f.querySelector('.result').innerHTML = result;
    f.querySelector('.sum').textContent = info;
    f.querySelector('[data-act=go]').textContent =
      status.phase === 'error' ? tr('retry') : clip ? tr('exportClip') : tr('exportVideo');
  }
  const dlg = (title, html, big) => {
    const d = $('#dlg');
    d.className = big ? 'big' : '';
    const y = d.querySelector('.db')?.scrollTop || 0;
    document.body.append($('#toast'));
    d.innerHTML = `<div class="dh"><h2>${title}</h2><button class="ib" data-act="close" aria-label="${tr('close')}"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div><div class="db">${html}</div>`;
    if (!d.open) d.showModal();
    else d.querySelector('.db').scrollTop = y;
  };
  $('#dlg').onclick = (e) => {
    if (e.target === $('#dlg')) $('#dlg').close();
  };
  const settings = () =>
    dlg(
      tr('settings'),
      `<section class="s"><label class="f line"><span>${tr('language')}</span>
        <select id="language">${Object.entries(languageNames).map(([code, name]) =>
          `<option lang="${code}" value="${code}" ${code === language ? 'selected' : ''}>${name}</option>`
        ).join('')}</select></label></section>
      <section class="s"><h2>${tr('osuFolder')} <small>${tr('replayCount', { n: st.summary.replay_count || 0 })}</small></h2><div class="inrow"><input type="text" id="osuDir" value="${esc(cfg.osu)}" aria-label="${tr('osuFolder')}"><button class="btn" data-act="osudir">${tr('browse')}</button><button class="btn" data-act="rescan">${tr('rescan')}</button></div><label class="opt" style="margin-top:4px"><input id="ignore" type="checkbox" ${st.ignore ? 'checked' : ''}>${tr('ignoreDb')}</label><div id="scanProgress">${scanProgress()}</div><p class="hint">${st.summary.valid ? `${tr('libraryCounts', { maps: st.summary.mania_beatmap_count, skins: st.summary.skin_count })}${st.summary.used_osu_db ? ' · osu!.db' : ''}` : ''}</p></section>
  <section class="s"><h2>${tr('appearance')}</h2><div class="row-b"><div class="swatches">${['#6750A4', '#1976D2', '#D81B60', '#00897B', '#EF6C00'].map((c) => `<button data-seed="${c}" style="background:${c}" aria-label="${tr('theme')} ${c}" aria-pressed="${c === cfg.seed}"></button>`).join('')}<input type="color" data-seedpick value="${esc(cfg.seed)}" title="${tr('customTheme')}"></div><div style="width:150px">${seg(
    'mode',
    cfg.mode,
    [
      ['dark', tr('dark')],
      ['light', tr('light')],
    ],
  )}</div></div></section>
  <section class="s"><h2>${tr('paths')}</h2><label class="f"><span>FFmpeg</span><input type="text" data-k="ffmpeg" value="${esc(cfg.ffmpeg)}" placeholder="${tr('auto')}"></label><label class="f"><span>${tr('browser')} <small class="hint">${tr('external')}</small></span><input type="text" data-k="browser" value="${esc(cfg.browser)}" placeholder="${tr('auto')}"></label></section>
  <section class="s"><h2>${tr('shortcuts')}</h2><div class="hk">${[
    [tr('toggle'), tr('space')],
    [tr('jump'), '← →'],
    [tr('cycle'), '[ ]'],
    [tr('slider'), '↑ ↓'],
    [tr('nudge'), '← →'],
    [tr('bounds'), 'I O'],
    [tr('home'), 'Home'],
    [tr('back'), 'Esc'],
  ]
    .map(([a, b]) => `<div><span>${a}</span><kbd>${b}</kbd></div>`)
    .join('')}</div><p class="hint">${tr('hold')}</p></section>
  <section class="s"><button class="btn" data-act="demo">${tr('demo')}</button></section>`,
    );
  const delPlugin = () =>
    dlg(
      tr('deleteQuestion', { name: esc(pluginName(st.plugins.find((p) => 'plugin:' + p.id === st.sel))) }),
      `<p>${tr('deleteWarning')}</p><div class="inrow" style="margin-top:18px"><button class="btn main" data-act="del">${tr('delete')}</button><button class="btn" data-act="close">${tr('keep')}</button></div>`,
    );

  function beatmaps() {
    dlg(
      tr('chooseBeatmap'),
      `<div class="inrow"><input id="mapQuery" type="search" placeholder="${tr('searchBeatmaps')}" aria-label="${tr('searchBeatmaps')}"><button class="btn" data-act="openosu">${tr('browseOsu')}</button></div><div class="list" id="mapList"></div>`,
    );
    $('#mapQuery').focus();
  }
  function mapList(maps) {
    return (
      maps
        .map(
          (bm, i) =>
            `<button class="rep" data-map="${i}"><strong>${esc(mapTitle(bm))}</strong><strong class="r">${bm.key_count}K</strong><span>${esc(bm.version)} · OD ${bm.od} · ${esc(bm.creator)}</span></button>`,
        )
        .join('') || `<p class="dim">${tr('noBeatmaps')}</p>`
    );
  }
  return {
    views,
    clipSummary,
    header,
    foot,
    settings,
    delPlugin,
    beatmaps,
    mapList,
    replayList,
    scanProgress,
  };
}
