const $ = id => document.getElementById(id);

export function createPlayer(preview, fmtTime) {
  const bar = $('previewScrubber');
  let timeline, context, gain, buffer, source, pending, active, playing;
  let origin, start, rate, animation, busy, generation = 0;
  const speed = () => Number($('watchSpeed').value) * timeline.clock_rate;

  function display(t) {
    bar.value = Math.round(t);
    $('previewTimeLabel').textContent = fmtTime(t);
    $('watchTime').textContent = fmtTime(t) + ' / ' + fmtTime(+bar.max);
  }

  function pause() {
    generation++;
    playing = false;
    cancelAnimationFrame(animation);
    source?.stop();
    source = null;
    $('play').textContent = '播放';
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
    $('watchStatus').textContent = buffer ? '含 Mod 的实际速度 ' + rate.toFixed(2) + '×' : '音乐缺失或解码失败，正在静音查看';
    tick();
  }

  function seek(t) {
    if (!timeline) return;
    const resume = playing;
    pause();
    display(Math.max(+bar.min, Math.min(t, +bar.max)));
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
    if (!active || e.target.matches('input,select,textarea') || e.ctrlKey || e.altKey || e.metaKey) return;
    const action = {Space:'play', ArrowLeft:'rewind', ArrowRight:'forward'}[e.code];
    if (action) {
      e.preventDefault();
      $(action).click();
    }
  });

  return {
    seek, pause,
    load(session) {
      pause();
      pending = buffer = null;
      timeline = session?.timeline;
      $('watchStatus').textContent = timeline ? '音乐随播放速度变调' : '请先选择回放';
      $('watchTime').textContent = '';
    },
    activate(enabled) {
      active = enabled;
      if (!active) pause();
      preview.setEditLayout(!active && $('toggleDragLayout').checked);
      if (active && timeline) display(+bar.value);
    }
  };
}
