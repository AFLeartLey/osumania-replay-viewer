const $ = id => document.getElementById(id);

function isTextInput(el) {
  if (!el || el.nodeType !== 1) return false;
  if (el.isContentEditable) return true;
  const tag = el.tagName;
  if (tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (tag === 'INPUT') {
    const t = (el.type || 'text').toLowerCase();
    return !['range', 'checkbox', 'radio', 'button', 'submit', 'reset', 'color', 'file'].includes(t);
  }
  return false;
}

export function createPlayer(preview, fmtTime) {
  const bar = $('previewScrubber');
  let timeline, context, gain, buffer, source, pending, playing;
  let origin, start, rate, animation, busy, generation = 0;
  const speed = () => Number($('watchSpeed').value) * (timeline?.clock_rate || 1);

  function display(t) {
    const clamped = Math.max(+bar.min, Math.min(t, +bar.max));
    bar.value = Math.round(clamped);
    $('previewTimeLabel').textContent = fmtTime(clamped) + ' / ' + fmtTime(+bar.max);
  }

  function pause() {
    generation++;
    playing = false;
    cancelAnimationFrame(animation);
    source?.stop();
    source = null;
    $('play').textContent = '播放';
    preview.setPlaying?.(false);
  }

  function tick() {
    const t = start + (context.currentTime - origin) * rate * 1000;
    if (t >= +bar.max) {
      pause();
      seek(+bar.max);
      return;
    }
    display(t);
    // Only one frame in flight. Drop late frames without slowing the audio clock.
    if (!busy) {
      busy = true;
      preview.refresh(t, true).finally(() => { busy = false; });
    }
    animation = requestAnimationFrame(tick);
  }

  async function play() {
    if (!timeline || document.body.classList.contains('is-rendering')) return;
    if (!context) {
      context = new AudioContext();
      gain = context.createGain();
      gain.connect(context.destination);
      $('watchVolume').oninput();
    }
    const token = ++generation;
    playing = true;
    preview.setPlaying?.(true);
    $('play').textContent = '暂停';
    await context.resume();
    if (!pending) {
      $('watchStatus').textContent = '正在载入音乐…';
      pending = fetch('/api/preview/music?t=' + Date.now())
        .then(r => r.ok ? r.arrayBuffer() : Promise.reject())
        .then(bytes => context.decodeAudioData(bytes)).catch(() => null);
    }
    const decoded = await pending;
    if (token !== generation) return;
    buffer = decoded;
    start = +bar.value >= +bar.max ? +bar.min : +bar.value;
    rate = speed();
    origin = context.currentTime;
    if (buffer && start < buffer.duration * 1000) {
      source = context.createBufferSource();
      source.buffer = buffer;
      source.playbackRate.value = rate;
      source.connect(gain);
      source.start(origin + Math.max(0, -start / 1000 / rate), Math.max(0, start / 1000));
    }
    $('watchStatus').textContent = buffer ? '含 Mod ' + rate.toFixed(2) + '×' : '静音查看';
    tick();
  }

  function seek(t) {
    if (!timeline) return;
    const resume = playing;
    pause();
    display(t);
    if (resume) play();
    else preview.scheduleRefresh(+bar.value);
  }

  $('play').onclick = () => playing ? pause() : play();
  $('stop').onclick = () => { pause(); seek(+bar.min); };
  $('rewind').onclick = () => seek(+bar.value - 5000);
  $('forward').onclick = () => seek(+bar.value + 5000);
  $('watchSpeed').onchange = () => { if (playing) seek(+bar.value); };
  $('watchVolume').oninput = () => { if (gain) gain.gain.value = +$('watchVolume').value / 100; };

  document.addEventListener('keydown', e => {
    if (!timeline || document.body.classList.contains('is-rendering')) return;
    if (document.querySelector('.modal-backdrop.open')) return;
    if (e.ctrlKey || e.altKey || e.metaKey || isTextInput(e.target)) return;
    if (e.code === 'Space') {
      if (e.repeat) return;
      e.preventDefault();
      playing ? pause() : play();
      return;
    }
    if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') {
      if (e.target.matches('input[type="range"]') && e.target.id !== 'previewScrubber') return;
      e.preventDefault();
      seek(+bar.value + (e.code === 'ArrowRight' ? 5000 : -5000));
    }
  });

  return {
    seek, pause,
    load(session) {
      pause();
      pending = buffer = null;
      timeline = session?.timeline;
      $('watchStatus').textContent = timeline ? '就绪 · 预览变速随音频变调' : '请先选择回放';
      if (timeline) display(+bar.value);
      else $('previewTimeLabel').textContent = '0:00.0 / 0:00.0';
    },
    sync(t = +bar.value) {
      if (timeline) display(t);
    },
  };
}
