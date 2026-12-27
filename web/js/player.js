import { t as tr } from './i18n.js';
import { $, fmt, clamp, toast } from './ui.js';
export function createPlayer(preview, st) {
  let timeline, context, gain, buffer, source, pending, playing;
  let origin,
    start,
    rate,
    animation,
    busy,
    generation = 0;
  const speed = () => Number($('#speed').value) * (timeline?.clock_rate || 1);
  function display(t) {
    st.t = clamp(Math.round(t), st.min, st.max);
    $('#now').textContent = fmt(st.t, 3);
    $('#playhead').style.left = (100 * (st.t - st.min)) / (st.max - st.min) + '%';
  }
  function icon(v) {
    st.playing = v;
    $('#play').innerHTML = v
      ? '<svg viewBox="0 0 24 24"><path d="M6 5h4v14H6zM14 5h4v14h-4z"/></svg>'
      : '<svg viewBox="0 0 24 24"><path d="M7 4.5v15l13-7.500z"/></svg>';
    $('#play').setAttribute('aria-label', v ? tr('pause') : tr('play'));
  }
  function pause() {
    generation++;
    playing = false;
    cancelAnimationFrame(animation);
    source?.stop();
    source = null;
    icon(false);
  }

  function tick() {
    const t = start + (context.currentTime - origin) * rate * 1000;
    if (t >= st.max) {
      pause();
      seek(st.max);
      return;
    }
    display(t);
    // Only one frame in flight. Drop late frames without slowing the audio clock.
    if (!busy) {
      busy = true;
      preview.refresh(t, true).finally(() => {
        busy = false;
      });
    }
    animation = requestAnimationFrame(tick);
  }

  async function play() {
    if (!timeline || st.locked) return;
    if (!context) {
      context = new AudioContext();
      gain = context.createGain();
      gain.connect(context.destination);
      $('#vol').oninput();
    }
    const token = ++generation;
    playing = true;
    icon(true);
    try {
      await context.resume();
    } catch (err) {
      pause();
      toast(tr('audioError') + ' · ' + err.message);
      return;
    }
    if (!pending) {
      $('#speed').title = tr('loadingMusic');
      pending = fetch('/api/preview/music?t=' + Date.now())
        .then((r) => (r.ok ? r.arrayBuffer() : Promise.reject()))
        .then((bytes) => context.decodeAudioData(bytes))
        .catch(() => null);
    }
    const decoded = await pending;
    if (token !== generation) return;
    buffer = decoded;
    start = st.t >= st.max ? st.min : st.t;
    rate = speed();
    origin = context.currentTime;
    if (buffer && start < buffer.duration * 1000) {
      source = context.createBufferSource();
      source.buffer = buffer;
      source.playbackRate.value = rate;
      source.connect(gain);
      source.start(origin + Math.max(0, -start / 1000 / rate), Math.max(0, start / 1000));
    }
    $('#speed').title = buffer ? tr('withMods', { rate: rate.toFixed(2) }) : tr('muted');
    tick();
  }

  function seek(t) {
    if (!timeline || st.locked) return;
    const resume = playing;
    pause();
    display(t);
    // Only an explicit Play at the end should restart from the beginning.
    if (resume && st.t < st.max) play();
    else preview.scheduleRefresh(st.t);
  }

  $('#speed').onchange = () => {
    if (playing) seek(st.t);
  };
  $('#vol').oninput = () => {
    if (gain) gain.gain.value = +$('#vol').value / 100;
  };
  return {
    localize() {
      icon(playing);
      if (pending) $('#speed').title = buffer ? tr('withMods', { rate: rate.toFixed(2) }) : tr('muted');
    },
    pause,
    seek,
    play,
    display,
    toggle() {
      playing ? pause() : play();
    },
    load(session) {
      pause();
      pending = buffer = null;
      timeline = session?.timeline;
      $('#speed').title = tr('speed');
    },
  };
}
