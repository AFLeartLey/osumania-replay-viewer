import { t as tr, pluginName } from './i18n.js';
import { api } from './api.js';
import { $, $$, clamp, toast } from './ui.js';

export class PreviewController {
  constructor({ imgEl, layerEl, wrapEl, onPluginMoved, onSelectPlugin }) {
    Object.assign(this, { imgEl, layerEl, wrapEl, onPluginMoved, onSelectPlugin });
    this.frames = new Map();
    new ResizeObserver(() => this._repositionAll()).observe(wrapEl);
  }
  localize() {
    this.nativeKey = null;
    if (this.lastBundle) this._native(this.lastBundle);
    for (const { box, plugin } of this.frames.values()) box.firstChild.textContent = pluginName(plugin);
  }
  setLocked(value) {
    this.locked = value;
  }
  setSelectedPlugin(id) {
    this.selectedPluginId = id;
    for (const hit of $$('.hit')) hit.classList.toggle('sel', hit.dataset.id === id);
  }
  _hit(id, name) {
    const box = document.createElement('div'),
      tag = document.createElement('span');
    box.className = 'hit';
    box.dataset.id = id;
    tag.textContent = name;
    box.append(tag);
    box.classList.toggle('sel', id === this.selectedPluginId);
    const hover = (active) => {
      for (const row of $$('.el')) if (row.dataset.el === id) row.classList.toggle('hot', active);
    };
    box.onpointerenter = () => hover(true);
    box.onpointerleave = () => hover(false);
    return box;
  }
  _native(bundle) {
    const [left, right] = bundle.lane_bounds || [];
    const { hp, err } = this;
    const key = [left, right, hp, err, bundle.is_results].join();
    if (key === this.nativeKey) return;
    this.nativeKey = key;
    const layer = $('#native');
    layer.replaceChildren();
    // HUD coordinates in NativeManiaRenderer use a 480-high logical display.
    const width = (480 * 16) / 9;
    const add = (id, name, x, y, w, h) => {
      const box = this._hit(id, name);
      Object.assign(box.style, {
        left: (100 * x) / width + '%',
        top: (100 * y) / 480 + '%',
        width: (100 * w) / width + '%',
        height: (100 * h) / 480 + '%',
      });
      box.classList.toggle('above', y > 20);
      box.onclick = () => this.onSelectPlugin(id);
      layer.append(box);
    };
    if (bundle.is_results) return add('result', tr('results'), 0, 0, width, 480);
    add('bg', tr('bg'), 0, 0, width, 480);
    if (left != null) {
      add('lane', tr('lane'), left * width, 0, (right - left) * width, 480);
      // Pad the 8-unit HP strip and narrow error bar for pointer targeting.
      if (hp) add('hp', tr('hp'), right * width + 5, 480 - 24 - 270 - 4, 18, 278);
    }
    if (err) add('err', tr('hitBar'), width / 2 - 120, 480 - 30, 240, 30);
  }

  syncPlugins(plugins) {
    this.plugins = plugins || [];
    const activeWindowIds = new Set();

    for (const p of this.plugins) {
      const cfg = p.config;
      const isOnLane = p.supports_on_lane && cfg.settings && cfg.settings.renderMode === 'on_lane';
      if (!cfg.enabled || isOnLane) continue;
      activeWindowIds.add(p.id);

      let entry = this.frames.get(p.id);
      if (!entry) {
        entry = this._createPluginBox(p);
        this.frames.set(p.id, entry);
        this.layerEl.appendChild(entry.box);
      } else {
        entry.plugin = p;
      }
      if (entry.iframe.contentWindow) {
        entry.iframe.contentWindow.postMessage({ type: 'om:settings', settings: cfg.settings || {} }, '*');
      }
    }

    for (const [id, entry] of Array.from(this.frames.entries())) {
      if (!activeWindowIds.has(id)) {
        entry.box.remove();
        this.frames.delete(id);
      }
    }

    this._repositionAll();
    if (this.lastBundle) {
      this._pushBundleToIframes(this.lastBundle);
    }
  }

  _createPluginBox(plugin) {
    const id = 'plugin:' + plugin.id;
    const box = this._hit(id, pluginName(plugin));
    box.classList.add('win');
    const iframe = document.createElement('iframe');
    iframe.src = `/plugins/${encodeURIComponent(plugin.id)}/index.html?om_managed=1&om_plugin_id=${encodeURIComponent(plugin.id)}`;
    iframe.onload = () => {
      try {
        iframe.contentWindow.postMessage(
          { type: 'om:settings', settings: entry.plugin.config.settings || {} },
          '*',
        );
        if (this.lastBundle) {
          iframe.contentWindow.postMessage(
            {
              type: 'om:frame',
              bundle: this.lastBundle,
              settings: entry.plugin.config.settings || {},
            },
            '*',
          );
        }
      } catch (e) {}
    };
    box.appendChild(iframe);

    const handle = document.createElement('div');
    handle.className = 'rs';
    box.appendChild(handle);

    const entry = { box, iframe, plugin };

    box.onpointerdown = (event) => {
      if (this.locked || event.button !== 0) return;
      event.preventDefault();
      box.setPointerCapture(event.pointerId);
      this.onSelectPlugin(id);
      const rect = this.wrapEl.getBoundingClientRect();
      const resize = event.target === handle;
      const initial = { ...entry.plugin.config };
      let moved = false;
      const guides = $('#guides');
      box.onpointermove = (e) => {
        const dx = ((e.clientX - event.clientX) * 1920) / rect.width;
        const dy = ((e.clientY - event.clientY) * 1080) / rect.height;
        if (!moved && Math.hypot(dx, dy) < 6) return;
        moved = true;
        guides.replaceChildren();
        const c = entry.plugin.config;
        if (resize) {
          c.width = Math.round(clamp(initial.width + dx, 60, 1920 - c.x));
          c.height = Math.round(clamp(initial.height + dy, 40, 1080 - c.y));
        } else {
          c.x = this._snap(entry, 'x', initial.x + dx, c.width, 1920);
          c.y = this._snap(entry, 'y', initial.y + dy, c.height, 1080);
        }
        this._positionBox(entry);
        for (const el of $$('[data-pc]'))
          if (el.dataset.pc in c && ['x', 'y', 'width', 'height'].includes(el.dataset.pc))
            el.value = c[el.dataset.pc];
      };
      box.onlostpointercapture = () => {
        box.onpointermove = box.onlostpointercapture = null;
        guides.replaceChildren();
        if (moved) {
          const { x, y, width, height } = entry.plugin.config;
          this.onPluginMoved(id, { x, y, width, height });
        }
      };
    };
    return entry;
  }
  _snap(entry, axis, value, len, full) {
    const lines = [28, full / 2, full - 28];
    for (const other of this.frames.values()) {
      if (entry === other || other.box.style.display === 'none') continue;
      const c = other.plugin.config;
      lines.push(c[axis], c[axis] + (axis === 'x' ? c.width : c.height));
    }
    for (const line of lines)
      for (const offset of [0, len / 2, len]) {
        const pos = line - offset;
        if (pos < 0 || pos + len > full || Math.abs(value - pos) >= 9) continue;
        const guide = document.createElement('div');
        guide.className = 'guide ' + (axis === 'x' ? 'v' : 'h');
        guide.style[axis === 'x' ? 'left' : 'top'] = (100 * line) / full + '%';
        $('#guides').append(guide);
        return Math.round(pos);
      }
    return Math.round(clamp(value, 0, full - len));
  }

  _positionBox(entry) {
    const rect = this.wrapEl.getBoundingClientRect();
    const scaleX = rect.width / 1920.0;
    const scaleY = rect.height / 1080.0;
    const cfg = entry.plugin.config;

    const isResults = Boolean(this.lastBundle && this.lastBundle.is_results);
    const visible = !isResults || Boolean(cfg.show_on_results);

    entry.box.style.display = visible ? 'block' : 'none';
    entry.box.style.left = `${cfg.x * scaleX}px`;
    entry.box.style.top = `${cfg.y * scaleY}px`;
    entry.box.style.width = `${cfg.width * scaleX}px`;
    entry.box.style.height = `${cfg.height * scaleY}px`;

    entry.iframe.style.opacity = String(cfg.opacity);
    entry.box.classList.toggle('above', cfg.y * scaleY > 22);
    entry.box.classList.toggle('sel', entry.box.dataset.id === this.selectedPluginId);
    // Scale inner iframe cleanly so plugin renders at native 1920x1080 pixel density!
    entry.iframe.style.width = `${cfg.width}px`;
    entry.iframe.style.height = `${cfg.height}px`;
    entry.iframe.style.transformOrigin = '0 0';
    entry.iframe.style.transform = `scale(${scaleX}, ${scaleY})`;
  }

  _repositionAll() {
    for (const entry of this.frames.values()) {
      this._positionBox(entry);
    }
  }

  _pushBundleToIframes(bundle) {
    for (const entry of this.frames.values()) {
      this._positionBox(entry);
      if (entry.iframe.contentWindow) {
        try {
          entry.iframe.contentWindow.postMessage(
            {
              type: 'om:frame',
              bundle: bundle,
              settings: entry.plugin.config.settings || {},
            },
            '*',
          );
        } catch (e) {}
      }
    }
  }

  scheduleRefresh(timeMs, immediate = false) {
    this.currentTimeMs = timeMs;
    if (this._refreshTimer) clearTimeout(this._refreshTimer);
    if (immediate) {
      this.refresh(timeMs);
    } else {
      this._refreshTimer = setTimeout(() => this.refresh(timeMs), 65);
    }
  }

  async refresh(timeMs = this.currentTimeMs, playing = false) {
    clearTimeout(this._refreshTimer);
    const ticket = (this.ticket = (this.ticket || 0) + 1);
    this.currentTimeMs = timeMs;
    try {
      const url = `/api/preview/frame?time_ms=${encodeURIComponent(timeMs)}&w=960&h=540`;
      const [bundle, image] = await Promise.all([
        api.getPreviewState(timeMs),
        fetch(url).then((r) => {
          if (!r.ok) throw new Error('Frame unavailable');
          return r.blob();
        }),
      ]);
      if (ticket !== this.ticket) return;
      if (bundle?.v2?.om && this.analysis) bundle.v2.om.analysis = this.analysis;
      this.lastBundle = bundle;
      this._native(bundle);
      this.imgEl.style.display = 'block';
      if (this.frameUrl) URL.revokeObjectURL(this.frameUrl);
      this.imgEl.src = this.frameUrl = URL.createObjectURL(image);
      if (bundle) this._pushBundleToIframes(bundle);
    } catch (e) {
      if (ticket !== this.ticket || playing) return;
      toast(tr('previewError'));
      this.imgEl.style.display = 'none';
    }
  }
}
