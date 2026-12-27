const $ = id => document.getElementById(id);
const categories = [
  ['break', '断连', '#ff6577'], ['miss', 'MISS', '#ff4359'], ['50', '50', '#c58fff'],
  ['100', '100', '#56b6ff'], ['200', '200', '#54d696'], ['300', '300', '#ffc744'], ['300g', 'MAX', '#62dae8'],
];

function labelForKind(kind) {
  if (kind === 'break') return '长条断连';
  return categories.find(c => c[0] === kind)?.[1] || kind;
}

export function createMarkers(player, fmtTime) {
  const canvas = $('marks'), bar = $('previewScrubber');
  const options = JSON.parse(localStorage.getItem('markerOptions') || '{}');
  let events = [], selected = [], lower = 0, span = 1, gameplayEnd = null, clipRange = null;

  function draw() {
    const scale = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(canvas.clientWidth * scale));
    const height = Math.round((canvas.clientHeight || 22) * scale);
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, width, height);

    // Base track rail
    ctx.fillStyle = getComputedStyle(canvas).color;
    ctx.globalAlpha = 0.45;
    ctx.fillRect(0, Math.round(height * 0.42), width, Math.max(2, Math.round(3 * scale)));
    ctx.globalAlpha = 1;

    // Results screen region shading
    if (gameplayEnd != null && gameplayEnd > lower && gameplayEnd < lower + span) {
      const rx = ((gameplayEnd - lower) / span) * width;
      ctx.fillStyle = 'rgba(139, 233, 253, 0.16)';
      ctx.fillRect(rx, 0, width - rx, height);
    }

    // Clip range highlight
    if (clipRange && clipRange.length === 2 && clipRange[1] > clipRange[0]) {
      const x1 = Math.max(0, ((clipRange[0] - lower) / span) * width);
      const x2 = Math.min(width, ((clipRange[1] - lower) / span) * width);
      ctx.fillStyle = 'rgba(208, 188, 255, 0.24)';
      ctx.fillRect(x1, 0, Math.max(2 * scale, x2 - x1), height);
      const primary = getComputedStyle(document.documentElement).getPropertyValue('--md-primary').trim() || '#D0BCFF';
      ctx.fillStyle = primary;
      ctx.fillRect(x1, 0, Math.max(2, 2.5 * scale), height);
      ctx.fillRect(Math.max(0, x2 - 2.5 * scale), 0, Math.max(2, 2.5 * scale), height);
    }

    // Judgement ticks
    for (const [time, kind, broken] of selected) {
      const color = (options[kind]?.enabled ? options[kind] : options.break).color;
      ctx.fillStyle = color;
      const x = ((time - lower) / span) * Math.max(1, width - 2 * scale);
      ctx.fillRect(x, broken ? 0 : 4 * scale, Math.max(2, 2 * scale), broken ? height : height - 8 * scale);
    }
  }

  let page = 0;
  const perPage = 8;
  function showPage(next) {
    page = next;
    const pages = Math.ceil(selected.length / perPage);
    $('markPage').textContent = pages ? (next + 1) + ' / ' + pages + '（' + selected.length + ' 处）' : '没有符合筛选条件的判定';
    $('earlierMarks').disabled = page === 0;
    $('laterMarks').disabled = page + 1 >= pages;
    const list = $('reviewMarks');
    list.replaceChildren();
    for (const [time, kind, broken, lane] of selected.slice(page * perPage, (page + 1) * perPage)) {
      const row = document.createElement('button');
      row.type = 'button';
      const color = (options[kind]?.enabled ? options[kind] : options.break).color;
      const label = labelForKind(kind);
      const suffix = broken && kind !== 'break' && kind !== 'miss' ? ' · 断连' : '';
      row.style.borderLeftColor = color;
      row.textContent = fmtTime(time) + '　 第 ' + lane + ' 轨　 ' + label + suffix;
      row.onclick = () => player.seek(time - 1000);
      list.append(row);
    }
  }
  $('earlierMarks').onclick = () => showPage(page - 1);
  $('laterMarks').onclick = () => showPage(page + 1);

  const chipRefs = new Map();
  const checkRefs = new Map();

  function syncControls() {
    for (const [kind, ,] of categories) {
      const opt = options[kind];
      const chk = checkRefs.get(kind);
      if (chk) chk.checked = opt.enabled;
      const chip = chipRefs.get(kind);
      if (chip) {
        chip.style.borderColor = opt.enabled ? opt.color : 'var(--md-outline-var)';
        chip.style.background = opt.enabled ? 'var(--md-surface-high)' : 'transparent';
        chip.style.color = opt.enabled ? 'var(--md-on-surface)' : 'var(--md-on-surface-var)';
        const dot = chip.querySelector('span');
        if (dot) {
          dot.style.background = opt.color;
          dot.style.opacity = opt.enabled ? '1' : '0.4';
        }
      }
    }
  }

  function update() {
    selected = events.filter(([, kind, broken]) => options[kind]?.enabled || (broken && options.break.enabled));
    $('markCount').textContent = String(selected.length);
    $('prevMark').disabled = $('nextMark').disabled = !selected.length;
    syncControls();
    showPage(0);
    draw();
  }

  const chipContainer = $('reviewFilterChips');
  for (const [kind, title, color] of categories) {
    const opt = options[kind] ??= { enabled: kind === 'break', color };
    const group = document.createElement('label');
    group.innerHTML = '<span class="mark-opt-left"><input type="checkbox"> <span>' + title + '</span></span><input type="color">';
    const [check, picker] = group.querySelectorAll('input');
    check.checked = opt.enabled;
    picker.value = opt.color;
    picker.title = title + ' 颜色';
    checkRefs.set(kind, check);
    group.oninput = () => {
      opt.enabled = check.checked;
      opt.color = picker.value;
      localStorage.setItem('markerOptions', JSON.stringify(options));
      update();
    };
    $('markOptions').append(group);

    if (chipContainer) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'pill-btn';
      chip.innerHTML = '<span style="width:8px;height:8px;border-radius:50%;display:inline-block;"></span>' + title;
      chip.onclick = () => {
        opt.enabled = !opt.enabled;
        localStorage.setItem('markerOptions', JSON.stringify(options));
        update();
      };
      chipRefs.set(kind, chip);
      chipContainer.append(chip);
    }
  }

  function jump(event) {
    if (!event) return;
    const [time, kind, broken, column] = event;
    player.seek(time);
    showPage(Math.floor(selected.indexOf(event) / perPage));
    const label = labelForKind(kind);
    const suffix = broken && kind !== 'break' && kind !== 'miss' ? ' · 断连' : '';
    $('markCount').textContent = selected.length + ' · ' + fmtTime(time) + ' · 第' + column + '轨 ' + label + suffix;
  }

  canvas.onclick = e => {
    if (!selected.length) return;
    const t = lower + (span * e.offsetX) / Math.max(1, canvas.clientWidth);
    jump(selected.reduce((a, b) => Math.abs(a[0] - t) <= Math.abs(b[0] - t) ? a : b));
  };
  $('prevMark').onclick = () => jump(selected.findLast(e => e[0] < +bar.value - 20) || selected.at(-1));
  $('nextMark').onclick = () => jump(selected.find(e => e[0] > +bar.value + 20) || selected[0]);
  document.addEventListener('keydown', e => {
    if (document.querySelector('.modal-backdrop.open')) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const t = e.target;
    if (t && t.nodeType === 1) {
      if (t.isContentEditable || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT') return;
      if (t.tagName === 'INPUT' && !['range', 'checkbox', 'radio', 'button', 'submit', 'reset', 'color', 'file'].includes((t.type || 'text').toLowerCase())) return;
    }
    if (e.key === '[') $('prevMark').click();
    if (e.key === ']') $('nextMark').click();
  });
  new ResizeObserver(draw).observe(canvas);

  return {
    load(session) {
      events = session?.markers || [];
      lower = session?.timeline?.start_ms || 0;
      span = Math.max(1, (session?.timeline?.total_end_ms || 1) - lower);
      gameplayEnd = session?.timeline?.gameplay_end_ms ?? null;
      update();
    },
    setClip(clip) {
      clipRange = clip;
      draw();
    },
  };
}
