import { $, esc, fmt, nf, clamp } from './ui.js';
import { score, differs } from './reports.js';
import { pluginPage } from './plugins_ui.js';

export function createViews(st) {
  const { cfg } = st;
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
      ['all', '全部 ' + replays.length],
      ['ok', '有谱面 ' + (replays.length - missing)],
      ['miss', '缺谱面 ' + missing],
    ]);
    const rows = replays
      .map((r, i) => {
        const bm = r.matched_beatmap;
        if (filter !== 'all' && (filter === 'ok') !== !!bm) return '';
        const title = bm ? mapTitle(bm) : r.filename;
        return `<button class="rep" data-rep="${i}" aria-current="${st.path === r.path}" title="${esc(title)} · ${esc(r.username)} · ${nf(r.score)}">
      <strong>${esc(title)}</strong><strong class="r">${esc(r.grade.replace(/^XH?$/, 'SS').replace('SH', 'S'))}</strong>
      <span>${bm ? esc(bm.version + '，' + r.username) : '<span class="warn">缺谱面，点此指定</span>'}</span>
      <span class="r">${esc(r.mods_text)} ${r.accuracy.toFixed(2)}%</span></button>`;
      })
      .join('');
    return `<div style="margin-top:10px">${filters}</div>
    ${st.total > replays.length ? `<p class="hint">共 ${st.total} 个结果，仅显示前 ${replays.length} 个，请输入关键词缩小范围。</p>` : ''}
    <div class="list">${rows || '<p class="dim">没有符合的回放。换个关键词，或在设置里重新扫描。</p>'}</div>`;
  }
  function mapTitle(bm) {
    return (bm.artist_unicode || bm.artist) + ' - ' + (bm.title_unicode || bm.title);
  }
  function scanProgress() {
    const scan = st.scan;
    if (!scan?.scanning) return '';
    const phase = { beatmaps: '扫描谱面', skins: '扫描皮肤', replays: '扫描回放', saving_cache: '写入缓存' };
    const pct = clamp(Math.round(scan.progress || 0), 0, 100);
    return `<p>${phase[scan.phase] || '扫描中'} ${scan.total ? scan.current + '/' + scan.total : ''} · ${pct}%</p><div class="track"><b style="width:${pct}%"></b></div>`;
  }
  const views = {
    replays() {
      if (!st.summary.valid && !st.replays.length)
        return `<section class="s"><h2>还没有回放</h2><p class="dim">选择 osu! 文件夹后，回放会列在这里。</p><p style="margin-top:14px"><button class="btn" data-act="openosr">打开 .osr 文件</button></p></section>`;
      return `<div class="inrow"><input type="search" id="q" placeholder="搜索曲名、玩家、难度或 Mod" value="${esc(st.q)}"><button class="btn" data-act="openosr">打开文件</button></div><div id="library">${replayList()}</div>`;
    },
    score: () => score(st.session, st),
    look() {
      const P = st.plugins,
        S = st.session;
      if (st.sel) return detail(st.sel);
      const row = (id, name, sub, tog) =>
        `<div class="el ${tog === undefined ? 'notog' : ''} ${tog === false ? 'offd' : ''}" data-el="${esc(id)}"><button data-open="${esc(id)}">${esc(name)}<small>${esc(sub || '')}</small>${chev}</button>${tog === undefined ? '' : `<input class="sw" type="checkbox" data-tog="${esc(id)}" ${tog ? 'checked' : ''} aria-label="显示${esc(name)}">`}</div>`;
      return `<div class="lockable"><p class="hint" style="margin-bottom:14px">也可以直接点画面里的东西来调整它，插件窗口可拖动。</p>
      <section class="s"><h2>游戏画面</h2>${row('lane', '轨道与皮肤', `${S.skin.name}，流速 ${cfg.speed}`)}${row('bg', '背景', `亮度 ${cfg.bright}%`)}${row('hp', '血条', '', cfg.hp)}${row('err', '判定误差条', '', cfg.err)}${row('result', '结算页', cfg.result ? `${cfg.resultSec} 秒` : '', cfg.result)}</section>
      <section class="s"><h2>插件 <small>${P.filter((p) => p.config.enabled).length} / ${P.length} 个已开启</small></h2>${P.map((p) => row('plugin:' + p.id, p.name, p.builtin ? '' : '导入的插件', p.config.enabled)).join('')}
      <div class="g2" style="margin-top:12px;gap:8px"><button class="btn" data-act="allon">开启全部内置</button><button class="btn" data-act="alloff">全部关闭</button><button class="btn" data-act="importzip">导入 ZIP</button><button class="btn" data-act="importdir">导入文件夹</button></div><p class="hint" style="margin-top:8px">支持 tosu 插件。</p></section></div>`;
    },
    export() {
      const T0 = st.min,
        T1 = st.max;
      const c = st.clip || [T0, T1],
        res = `${cfg.w}x${cfg.h}`,
        known = ['1280x720', '1920x1080', '2560x1440', '3840x2160'];
      return `<div class="lockable"><section class="s"><h2>范围</h2>${seg(
        'scope',
        st.clip ? 'clip' : 'full',
        [
          ['full', '整首'],
          ['clip', '片段'],
        ],
      )}
      ${st.clip ? `<div class="g2"><label class="f"><span>起点<button class="link" data-act="in">用当前时间</button></span><input type="text" class="num" data-clip="0" value="${fmt(c[0], 3)}"></label><label class="f"><span>终点<button class="link" data-act="out">用当前时间</button></span><input type="text" class="num" data-clip="1" value="${fmt(c[1], 3)}"></label></div>` : ''}
      <p id="rangeSummary" class="hint" style="margin-top:8px">${st.clip ? clipSummary() : '拖动时间轴两端可以只导出一段。'}</p></section>
      <section class="s"><h2>视频</h2>${seg('res', known.includes(res) ? res : 'x', [
        ['1280x720', '720p'],
        ['1920x1080', '1080p'],
        ['2560x1440', '1440p'],
        ['3840x2160', '4K'],
      ])}
      <div class="g2">${numb('fps', '帧率', 'min="15" max="240"')}${pick('fmt', '格式', [
        ['mp4', 'MP4'],
        ['mkv', 'MKV'],
        ['webm', 'WebM'],
        ['mov', 'MOV'],
        ['avi', 'AVI'],
      ])}</div>
      ${cfg.qmode === 'crf' ? `<label class="f"><span>画质<b>CRF <output>${cfg.crf}</output></b></span><input type="range" data-k="crf" min="0" max="35" value="${cfg.crf}"><span class="hint" style="margin:0"><span>画质更高</span><span>文件更小</span></span></label>` : ''}</section>
      <section class="s"><h2>声音</h2>${range('music', '音乐', 0, 100, '%')}${sw('hits', '打击音效')}${cfg.hits ? range('sfx', '音效音量', 0, 100, '%') : ''}</section>
      <section class="s"><h2>保存到</h2><div class="inrow"><input type="text" data-k="dir" value="${esc(cfg.dir)}" aria-label="输出文件夹"><button class="btn" data-act="outdir">浏览</button></div><label class="f"><span>文件名</span><input type="text" data-k="name" value="${esc(cfg.name)}" placeholder="留空则自动命名"></label></section>
      <details class="s" id="adv" ${st.adv ? 'open' : ''}><summary>高级编码选项</summary><p style="margin:4px 0 6px">渲染设备</p>${seg(
        'dev',
        st.devices.gpu_available ? cfg.dev : 'cpu',
        [
          ['gpu', '显卡'],
          ['cpu', '处理器'],
        ],
      )}<p class="hint">${esc(st.devices.gpu_available ? st.devices.gpu_name || 'GPU' : '仅 CPU，显卡不可用')}</p>
      <div class="g2">${numb('w', '宽', 'min="320" max="7680" step="2"')}${numb('h', '高', 'min="240" max="4320" step="2"')}${pick(
        'codec',
        '编码器',
        [
          ['libx264', 'H.264'],
          ['libx265', 'H.265'],
          ['libvpx-vp9', 'VP9'],
          ['mpeg4', 'MPEG-4'],
        ],
      )}${pick(
        'preset',
        '编码速度',
        ['ultrafast', 'veryfast', 'fast', 'medium', 'slow'].map((x) => [x, x]),
      )}${pick('qmode', '画质控制', [
        ['crf', 'CRF'],
        ['bitrate', '固定码率'],
      ])}${cfg.qmode === 'bitrate' ? `<label class="f"><span>码率</span><input type="text" data-k="rate" value="${esc(cfg.rate)}"></label>` : ''}</div></details></div>`;
    },
  };

  function detail(id) {
    const back =
      '<button class="backb" data-act="back"><svg viewBox="0 0 24 24"><path d="M15 6l-6 6 6 6"/></svg>全部元素</button>';
    const head = (t) => `<div class="lockable">${back}<h2 class="dt">${t}</h2>`;
    const D = {
      lane: () =>
        head('轨道与皮肤') +
        `${pick(
          'skin',
          '皮肤',
          (st.summary.skins || []).map((s) => [s.id, s.name]),
        )}${range('speed', '流速', 1, 40)}${sw('bpm', '流速随 BPM 缩放')}<p style="margin-top:14px"><button class="btn" data-act="sync">使用 osu! 里的流速</button></p></div>`,
      bg: () => head('背景') + range('bright', '亮度', 0, 100, '%') + range('blur', '模糊', 0, 30) + '</div>',
      hp: () => head('血条') + sw('hp', '显示') + '</div>',
      err: () => head('判定误差条') + sw('err', '显示') + '</div>',
      result: () =>
        head('结算页') +
        sw('result', '显示') +
        `<div class="g3">${numb('resultSec', '停留（秒）', 'min="0" max="30" step=".5"')}${numb('fadeIn', '淡入（秒）', 'min="0" max="5" step=".1"')}${numb('fadeOut', '淡出（秒）', 'min="0" max="5" step=".1"')}</div></div>`,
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
    $('#title').textContent = S ? mapTitle(S.beatmap) : '还没有选择回放';
    $('#subtitle').textContent = '';
    if (!S) {
      $('#welcome').innerHTML = st.scan?.scanning
        ? '<h2>正在读取回放</h2><div style="width:300px">' + scanProgress() + '</div>'
        : `<h2>${st.summary.valid ? '在右侧选择回放' : '先选择 osu! 文件夹'}</h2><p>会读取其中的谱面、皮肤和回放，不会修改任何文件。</p><div class="acts"><button class="btn main" data-act="scan">选择 osu! 文件夹</button><button class="btn" data-act="demo">先用示范回放试试</button></div>`;
      return;
    }
    const { beatmap: bm, replay: rep, analysis: an } = S;
    $('#subtitle').textContent = `${bm.version}，谱师 ${bm.creator}，由 ${rep.username} 游玩`;
    $('#facts').innerHTML = [
      ['键数', bm.key_count + 'K'],
      ['难度', '★ ' + an.sunny_sr],
      ['段位', an.dan?.rc_label || '—'],
      ['BPM', Math.round(an.bpm_effective || bm.base_bpm)],
    ]
      .map(([a, b]) => `<div><dt>${a}</dt><dd>${esc(b)}</dd></div>`)
      .join('');
  }

  function clipSummary() {
    const [start, end] = st.clip;
    return (
      '输出 ' +
      ((end - start) / st.session.timeline.clock_rate / 1000).toFixed(3) +
      ' 秒，分数和连击从开头算起。'
    );
  }
  function foot() {
    const f = $('#foot'),
      tab = $('[data-tab=export]'),
      status = st.status;
    const pct = clamp(Math.round(status.progress || 0), 0, 100);
    tab.textContent = st.locked ? '导出 ' + pct + '%' : '导出';
    tab.classList.toggle('busy', st.locked);
    f.hidden = st.tab !== 'export';
    if (f.hidden) {
      f.replaceChildren();
      return;
    }
    if (st.locked) {
      const meta = [
        status.total_frames && nf(status.current_frame) + ' / ' + nf(status.total_frames) + ' 帧',
        status.render_fps && status.render_fps + ' fps',
        status.eta_sec > 0 && '剩余 ' + status.eta_sec + ' 秒',
      ].filter(Boolean);
      if (!f.querySelector('[data-act=cancel]')) {
        f.innerHTML =
          '<div class="row-b"><b></b><span class="hint"></span></div><p class="path"></p><div class="track"><b></b></div><button class="btn wide" data-act="cancel">取消导出</button>';
      }
      f.querySelector('.row-b b').textContent = '正在导出 ' + pct + '%';
      f.querySelector('.hint').textContent = meta.join(' · ');
      f.querySelector('.path').textContent = status.message || '';
      f.querySelector('.track b').style.width = pct + '%';
      return;
    }
    const clip = st.clip;
    const len = (st.max - st.min) / st.session.timeline.clock_rate;
    const range = clip ? `片段 ${fmt(clip[0])} – ${fmt(clip[1])}` : '整首 ' + fmt(len);
    const res = cfg.h === 2160 ? '4K' : cfg.h + 'p';
    const info = `${range}，${res} ${cfg.fps} 帧，${cfg.fmt.toUpperCase()}${st.session.input_review?.choice != null ? ' · 使用推测补按' : ''}`;
    let result = '';
    if (status.phase === 'done') result = `<b>已导出</b><p class="path">${esc(status.output_path)}</p>`;
    if (status.phase === 'error')
      result = `<b style="color:var(--warn)">导出失败</b><p class="path">${esc(status.error || status.message)} <button class="link" data-act="settings">打开设置</button></p>`;
    // Keep the button under the pointer when a text field commits on blur.
    if (!f.querySelector('[data-act=go]'))
      f.innerHTML =
        '<div class="result"></div><p class="sum"></p><button class="btn main wide" data-act="go"></button>';
    f.querySelector('.result').innerHTML = result;
    f.querySelector('.sum').textContent = info;
    f.querySelector('[data-act=go]').textContent =
      status.phase === 'error' ? '重试' : clip ? '导出片段' : '导出视频';
  }
  const dlg = (title, html, big) => {
    const d = $('#dlg');
    d.className = big ? 'big' : '';
    const y = d.querySelector('.db')?.scrollTop || 0;
    document.body.append($('#toast'));
    d.innerHTML = `<div class="dh"><h2>${title}</h2><button class="ib" data-act="close" aria-label="关闭"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div><div class="db">${html}</div>`;
    if (!d.open) d.showModal();
    else d.querySelector('.db').scrollTop = y;
  };
  $('#dlg').onclick = (e) => {
    if (e.target === $('#dlg')) $('#dlg').close();
  };
  const settings = () =>
    dlg(
      '设置',
      `<section class="s"><h2>osu! 文件夹 <small>${st.summary.replay_count || 0} 个回放</small></h2><div class="inrow"><input type="text" id="osuDir" value="${esc(cfg.osu)}" aria-label="osu! 文件夹"><button class="btn" data-act="osudir">浏览</button><button class="btn" data-act="rescan">重新扫描</button></div><label class="opt" style="margin-top:4px"><input id="ignore" type="checkbox" ${st.ignore ? 'checked' : ''}>忽略 osu!.db，直接扫描 Songs（较慢）</label><div id="scanProgress">${scanProgress()}</div><p class="hint">${st.summary.valid ? `${st.summary.mania_beatmap_count} 谱面 · ${st.summary.skin_count} 皮肤${st.summary.used_osu_db ? ' · osu!.db' : ''}` : ''}</p></section>
  <section class="s"><h2>外观</h2><div class="row-b"><div class="swatches">${['#6750A4', '#1976D2', '#D81B60', '#00897B', '#EF6C00'].map((c) => `<button data-seed="${c}" style="background:${c}" aria-label="主题色 ${c}" aria-pressed="${c === cfg.seed}"></button>`).join('')}<input type="color" data-seedpick value="${esc(cfg.seed)}" title="自定义主题色"></div><div style="width:150px">${seg(
    'mode',
    cfg.mode,
    [
      ['dark', '深色'],
      ['light', '浅色'],
    ],
  )}</div></div></section>
  <section class="s"><h2>程序位置</h2><label class="f"><span>FFmpeg</span><input type="text" data-k="ffmpeg" value="${esc(cfg.ffmpeg)}" placeholder="自动查找"></label><label class="f"><span>浏览器 <small class="hint">仅第三方插件需要</small></span><input type="text" data-k="browser" value="${esc(cfg.browser)}" placeholder="自动查找"></label></section>
  <section class="s"><h2>快捷键</h2><div class="hk">${[
    ['播放 / 暂停', '空格'],
    ['从当前时间前后跳 5 秒', '← →'],
    ['上 / 下一处标记（循环）', '[ ]'],
    ['调整滑杆数值', '↑ ↓'],
    ['片段手柄微调 0.1 秒', '← →'],
    ['片段起点 / 终点', 'I O'],
    ['回到开头', 'Home'],
    ['返回元素列表', 'Esc'],
  ]
    .map(([a, b]) => `<div><span>${a}</span><kbd>${b}</kbd></div>`)
    .join('')}</div><p class="hint">长按可连续跳转。到达开头或结尾时停在边界，播放到结尾会暂停。</p></section>
  <section class="s"><button class="btn" data-act="demo">载入示范回放</button></section>`,
    );
  const delPlugin = () =>
    dlg(
      `删除 ${esc(st.plugins.find((p) => 'plugin:' + p.id === st.sel).name)}？`,
      '<p>它的文件会从 plugins 文件夹中永久删除。以后要用需重新导入。</p><div class="inrow" style="margin-top:18px"><button class="btn main" data-act="del">删除插件</button><button class="btn" data-act="close">保留</button></div>',
    );

  function beatmaps() {
    dlg(
      '选择对应的谱面',
      '<div class="inrow"><input id="mapQuery" type="search" placeholder="搜索谱面" aria-label="搜索谱面"><button class="btn" data-act="openosu">浏览 .osu</button></div><div class="list" id="mapList"></div>',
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
        .join('') || '<p class="dim">无匹配谱面</p>'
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
