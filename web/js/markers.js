const $ = id => document.getElementById(id);
const categories = [
  ['break', '断连', '#ff6577'], ['miss', 'MISS', '#ff4359'], ['50', '50', '#c58fff'],
  ['100', '100', '#56b6ff'], ['200', '200', '#54d696'], ['300', '300', '#ffc744'], ['300g', 'MAX', '#62dae8']
];

export function createMarkers(player, fmtTime) {
  const canvas = $('marks'), bar = $('previewScrubber');
  const options = JSON.parse(localStorage.getItem('markerOptions') || '{}');
  let events = [], selected = [], lower, span;

  function draw() {
    const scale = window.devicePixelRatio;
    canvas.width = Math.round(canvas.clientWidth * scale);
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = getComputedStyle(canvas).color;
    ctx.fillRect(0, 8, canvas.width, 2);
    for (const [time, kind, broken] of selected) {
      ctx.fillStyle = (options[kind].enabled ? options[kind] : options.break).color;
      ctx.fillRect((time - lower) / span * (canvas.width - 2), broken ? 0 : 4, 2 * scale, broken ? 18 : 10);
    }
  }

  function update() {
    selected = events.filter(([, kind, broken]) => options[kind]?.enabled || (broken && options.break.enabled));
    $('markCount').textContent = selected.length + ' 处判定';
    $('prevMark').disabled = $('nextMark').disabled = !selected.length;
    draw();
  }

  for (const [kind, title, color] of categories) {
    const opt = options[kind] ??= {enabled:kind === 'break', color};
    const group = document.createElement('div');
    group.innerHTML = '<label><input type="checkbox"> ' + title + '</label><input type="color">';
    const [check, picker] = group.querySelectorAll('input');
    check.checked = opt.enabled;
    picker.value = opt.color;
    picker.title = title + ' 颜色';
    group.oninput = () => {
      opt.enabled = check.checked;
      opt.color = picker.value;
      localStorage.setItem('markerOptions', JSON.stringify(options));
      update();
    };
    $('markOptions').append(group);
  }

  function jump(event) {
    if (!event) return;
    const [time, kind, broken, column] = event;
    player.seek(time);
    const title = categories.find(row => row[0] === kind)[1];
    $('markCount').textContent = selected.length + ' 处 · ' + fmtTime(time) + ' · 第 ' + column + ' 轨 ' + title + (broken ? ' 断连' : '');
  }

  canvas.onclick = e => {
    if (!selected.length) return;
    const t = lower + span * e.offsetX / canvas.clientWidth;
    jump(selected.reduce((a,b) => Math.abs(a[0]-t) <= Math.abs(b[0]-t) ? a : b));
  };
  $('prevMark').onclick = () => jump(selected.findLast(e => e[0] < +bar.value) || selected.at(-1));
  $('nextMark').onclick = () => jump(selected.find(e => e[0] > +bar.value) || selected[0]);
  document.addEventListener('keydown', e => {
    if (e.target.matches('input,select,textarea') || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === '[') $('prevMark').click();
    if (e.key === ']') $('nextMark').click();
  });
  new ResizeObserver(draw).observe(canvas);
  return {load(session) {
    events = session?.markers || [];
    lower = session?.timeline?.start_ms || 0;
    span = (session?.timeline?.total_end_ms || 1) - lower;
    update();
  }};
}
