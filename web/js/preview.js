/* Interactive Live Frame Preview with Scaled, Draggable & Resizable tosu Plugin Overlays */

import { api } from './api.js';

export class PreviewController {
  constructor({ imgEl, emptyEl, layerEl, wrapEl, hudEl, onPluginMoved, onSelectPlugin }) {
    this.imgEl = imgEl;
    this.emptyEl = emptyEl;
    this.layerEl = layerEl;
    this.wrapEl = wrapEl;
    this.hudEl = hudEl || null;
    this.onPluginMoved = onPluginMoved;
    this.onSelectPlugin = onSelectPlugin;

    this.plugins = [];
    this.selectedPluginId = null;
    this.editLayout = true;
    this.locked = false;
    this.playing = false;
    this.currentTimeMs = 5000;
    this.lastBundle = null;
    this.frames = new Map(); // pid -> { box, iframe, plugin }
    this._refreshTimer = null;

    new ResizeObserver(() => this._repositionAll()).observe(this.wrapEl);
  }

  _setHud(text) {
    if (!this.hudEl) return;
    if (!text) {
      this.hudEl.hidden = true;
      return;
    }
    this.hudEl.textContent = text;
    this.hudEl.hidden = false;
  }

  setLocked(locked) {
    this.locked = locked;
    this._repositionAll();
  }

  setPlaying(playing) {
    this.playing = Boolean(playing);
    this._repositionAll();
  }

  setEditLayout(edit) {
    this.editLayout = edit;
    this._repositionAll();
  }

  setSelectedPlugin(pid) {
    this.selectedPluginId = pid;
    for (const [id, entry] of this.frames.entries()) {
      entry.box.classList.toggle('selected', id === pid);
    }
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

    const badge = document.getElementById('activePluginCount');
    if (badge) badge.textContent = String(activeWindowIds.size);

    this._repositionAll();
    if (this.lastBundle) {
      this._pushBundleToIframes(this.lastBundle);
    }
  }

  _createPluginBox(plugin) {
    const box = document.createElement('div');
    box.className = 'preview-plugin-box';

    const tag = document.createElement('div');
    tag.className = 'preview-plugin-tag';
    tag.textContent = plugin.name;
    box.appendChild(tag);

    const iframe = document.createElement('iframe');
    iframe.src = `/plugins/${encodeURIComponent(plugin.id)}/index.html?om_managed=1&om_plugin_id=${encodeURIComponent(plugin.id)}`;
    iframe.onload = () => {
      try {
        iframe.contentWindow.postMessage({ type: 'om:settings', settings: entry.plugin.config.settings || {} }, '*');
        if (this.lastBundle) {
          iframe.contentWindow.postMessage({
            type: 'om:frame',
            bundle: this.lastBundle,
            settings: entry.plugin.config.settings || {},
          }, '*');
        }
      } catch (e) {}
    };
    box.appendChild(iframe);

    const handle = document.createElement('div');
    handle.className = 'preview-resize-handle';
    box.appendChild(handle);

    const entry = { box, iframe, plugin };

    // Drag to move plugin window in virtual 1920x1080 coordinates
    box.addEventListener('pointerdown', (e) => {
      if (this.locked || this.playing || !this.editLayout) return;
      if (e.target === handle) return;
      e.preventDefault();
      if (this.onSelectPlugin) this.onSelectPlugin(entry.plugin.id);

      const rect = this.wrapEl.getBoundingClientRect();
      const sx = 1920.0 / Math.max(1, rect.width);
      const sy = 1080.0 / Math.max(1, rect.height);
      const startX = e.clientX;
      const startY = e.clientY;
      const origX = entry.plugin.config.x;
      const origY = entry.plugin.config.y;
      this._setHud(`${entry.plugin.name} · X ${origX}, Y ${origY}`);

      const onMove = (ev) => {
        const nx = Math.max(0, Math.min(1920 - 40, Math.round(origX + (ev.clientX - startX) * sx)));
        const ny = Math.max(0, Math.min(1080 - 30, Math.round(origY + (ev.clientY - startY) * sy)));
        entry.plugin.config.x = nx;
        entry.plugin.config.y = ny;
        this._positionBox(entry);
        this._setHud(`${entry.plugin.name} · X ${nx}, Y ${ny}`);
      };
      const onUp = () => {
        this._setHud('');
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        if (this.onPluginMoved) {
          this.onPluginMoved(entry.plugin.id, {
            x: entry.plugin.config.x,
            y: entry.plugin.config.y,
            width: entry.plugin.config.width,
            height: entry.plugin.config.height,
          });
        }
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });

    // Drag corner handle to resize plugin window
    handle.addEventListener('pointerdown', (e) => {
      if (this.locked || this.playing || !this.editLayout) return;
      e.preventDefault();
      e.stopPropagation();
      if (this.onSelectPlugin) this.onSelectPlugin(entry.plugin.id);

      const rect = this.wrapEl.getBoundingClientRect();
      const sx = 1920.0 / Math.max(1, rect.width);
      const sy = 1080.0 / Math.max(1, rect.height);
      const startX = e.clientX;
      const startY = e.clientY;
      const origW = entry.plugin.config.width;
      const origH = entry.plugin.config.height;
      this._setHud(`${entry.plugin.name} · ${origW}×${origH}`);

      const onMove = (ev) => {
        const nw = Math.max(100, Math.min(1920, Math.round(origW + (ev.clientX - startX) * sx)));
        const nh = Math.max(48, Math.min(1080, Math.round(origH + (ev.clientY - startY) * sy)));
        entry.plugin.config.width = nw;
        entry.plugin.config.height = nh;
        this._positionBox(entry);
        this._setHud(`${entry.plugin.name} · ${nw}×${nh}`);
      };
      const onUp = () => {
        this._setHud('');
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        if (this.onPluginMoved) {
          this.onPluginMoved(entry.plugin.id, {
            x: entry.plugin.config.x,
            y: entry.plugin.config.y,
            width: entry.plugin.config.width,
            height: entry.plugin.config.height,
          });
        }
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });

    return entry;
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
    entry.box.style.opacity = String(cfg.opacity);
    entry.box.classList.toggle('edit-mode', this.editLayout && !this.locked && !this.playing);
    entry.box.classList.toggle('selected', entry.plugin.id === this.selectedPluginId);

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
          entry.iframe.contentWindow.postMessage({
            type: 'om:frame',
            bundle: bundle,
            settings: entry.plugin.config.settings || {},
          }, '*');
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
    const ticket = this.ticket = (this.ticket || 0) + 1;
    this.currentTimeMs = timeMs;
    try {
      const url = `/api/preview/frame?time_ms=${encodeURIComponent(timeMs)}&w=960&h=540`;
      const [bundle, image] = await Promise.all([
        this.frames.size ? api.getPreviewState(timeMs) : null,
        fetch(url).then(r => {
          if (!r.ok) throw new Error('Frame unavailable');
          return r.blob();
        }),
      ]);
      if (ticket !== this.ticket) return;
      if (bundle?.v2?.om && this.analysis) bundle.v2.om.analysis = this.analysis;
      this.lastBundle = bundle;
      this.emptyEl.style.display = 'none';
      this.imgEl.style.display = 'block';
      if (this.frameUrl) URL.revokeObjectURL(this.frameUrl);
      this.imgEl.src = this.frameUrl = URL.createObjectURL(image);
      if (bundle) this._pushBundleToIframes(bundle);
    } catch (e) {
      if (ticket !== this.ticket || playing) return;
      this.emptyEl.style.display = 'flex';
      this.imgEl.style.display = 'none';
    }
  }
}
