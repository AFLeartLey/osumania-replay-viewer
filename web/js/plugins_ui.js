/* Unified tosu-Compatible Plugin Manager & Dynamic settings.json Editor UI */

import { api } from './api.js';

export class PluginsUI {
  constructor({ listEl, editorEl, onChanged, onSelect, showToast }) {
    this.listEl = listEl;
    this.editorEl = editorEl;
    this.onChanged = onChanged;
    this.onSelect = onSelect;
    this.showToast = showToast;
    this.plugins = [];
    this.selectedId = null;
    this.locked = false;
  }

  setLocked(locked) {
    this.locked = locked;
    this.render();
  }

  setPlugins(plugins, keepSelection = true) {
    this.plugins = plugins || [];
    if (!keepSelection || !this.plugins.some(p => p.id === this.selectedId)) {
      this.selectedId = this.plugins[0] ? this.plugins[0].id : null;
    }
    this.render();
  }

  select(pid) {
    this.selectedId = pid;
    this.render();
    if (this.onSelect) this.onSelect(pid);
  }

  render() {
    this.listEl.innerHTML = '';
    for (const p of this.plugins) {
      const item = document.createElement('div');
      item.className = `plugin-item${p.id === this.selectedId ? ' active' : ''}`;
      item.onclick = (e) => {
        if (e.target.closest('.switch') || e.target.closest('.del-btn')) return;
        this.select(p.id);
      };

      const info = document.createElement('div');
      info.className = 'list-item-main';
      const isOnLane = p.supports_on_lane && p.config.settings?.renderMode === 'on_lane';
      const modeTag = isOnLane ? '<span class="badge">轨道</span>' : '';
      info.innerHTML = `
        <div class="list-item-title">${p.name} <span class="badge">${p.builtin ? '内置' : 'tosu'}</span> ${modeTag}</div>
      `;

      const right = document.createElement('div');
      right.style.display = 'flex';
      right.style.alignItems = 'center';
      right.style.gap = '8px';

      if (!p.builtin) {
        const del = document.createElement('button');
        del.className = 'btn btn-outlined btn-sm del-btn';
        del.textContent = '删除';
        del.disabled = this.locked;
        del.onclick = async () => {
          try {
            const res = await api.deletePlugin(p.id);
            this.showToast(`已移除 ${p.name}`);
            this.onChanged(res.plugins, true);
          } catch (err) {
            this.showToast(err.message);
          }
        };
        right.appendChild(del);
      }

      const sw = document.createElement('label');
      sw.className = 'switch';
      sw.innerHTML = `<input type="checkbox" ${p.config.enabled ? 'checked' : ''} ${this.locked ? 'disabled' : ''}><span class="switch-track"></span>`;
      sw.querySelector('input').onchange = async (e) => {
        try {
          await api.updatePlugin(p.id, { enabled: e.target.checked });
          const res = await api.listPlugins();
          this.onChanged(res.plugins, true);
        } catch (err) {
          this.showToast(err.message);
        }
      };
      right.appendChild(sw);

      item.appendChild(info);
      item.appendChild(right);
      this.listEl.appendChild(item);
    }

    this._renderEditor();
  }

  _renderEditor() {
    const p = this.plugins.find(x => x.id === this.selectedId);
    if (!p) {
      this.editorEl.innerHTML = '';
      return;
    }

    const cfg = p.config;
    const isOnLane = p.supports_on_lane && cfg.settings?.renderMode === 'on_lane';

    this.editorEl.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
        <div style="font-weight:700;font-size:15px;">${p.name}</div>
        <span class="badge">${isOnLane ? '轨道模式' : '窗口模式'}</span>
      </div>

      ${!isOnLane ? `
      <div class="field-grid-4">
        <div class="field">
          <label class="field-label">X</label>
          <input type="number" id="plgX" value="${cfg.x}" min="0" max="1920" ${this.locked ? 'disabled' : ''}>
        </div>
        <div class="field">
          <label class="field-label">Y</label>
          <input type="number" id="plgY" value="${cfg.y}" min="0" max="1080" ${this.locked ? 'disabled' : ''}>
        </div>
        <div class="field">
          <label class="field-label">W</label>
          <input type="number" id="plgW" value="${cfg.width}" min="60" max="1920" ${this.locked ? 'disabled' : ''}>
        </div>
        <div class="field">
          <label class="field-label">H</label>
          <input type="number" id="plgH" value="${cfg.height}" min="40" max="1080" ${this.locked ? 'disabled' : ''}>
        </div>
      </div>

      <div class="field">
        <label class="field-label">
          <span>透明度</span>
          <span class="mono" id="plgOpVal">${Math.round(cfg.opacity * 100)}%</span>
        </label>
        <input type="range" id="plgOp" min="0.1" max="1.0" step="0.02" value="${cfg.opacity}" ${this.locked ? 'disabled' : ''}>
      </div>

      <div class="switch-row">
        <span style="font-weight:600;font-size:13px;">结果页显示</span>
        <label class="switch">
          <input type="checkbox" id="plgShowRes" ${cfg.show_on_results ? 'checked' : ''} ${this.locked ? 'disabled' : ''}>
          <span class="switch-track"></span>
        </label>
      </div>
      ` : ''}

      <div id="plgCustomSettings" style="display:flex;flex-direction:column;gap:10px;"></div>
    `;

    const commitWindow = async (patch) => {
      try {
        await api.updatePlugin(p.id, patch);
        const res = await api.listPlugins();
        this.onChanged(res.plugins, false);
      } catch (err) {
        this.showToast(err.message);
      }
    };

    if (!isOnLane) {
      this.editorEl.querySelector('#plgX').onchange = (e) => commitWindow({ x: Number(e.target.value) });
      this.editorEl.querySelector('#plgY').onchange = (e) => commitWindow({ y: Number(e.target.value) });
      this.editorEl.querySelector('#plgW').onchange = (e) => commitWindow({ width: Number(e.target.value) });
      this.editorEl.querySelector('#plgH').onchange = (e) => commitWindow({ height: Number(e.target.value) });
      const opEl = this.editorEl.querySelector('#plgOp');
      const opVal = this.editorEl.querySelector('#plgOpVal');
      opEl.oninput = (e) => { opVal.textContent = `${Math.round(Number(e.target.value) * 100)}%`; };
      opEl.onchange = (e) => commitWindow({ opacity: Number(e.target.value) });
      this.editorEl.querySelector('#plgShowRes').onchange = (e) => commitWindow({ show_on_results: e.target.checked });
    }

    const customBox = this.editorEl.querySelector('#plgCustomSettings');
    const schema = p.settings_schema || [];
    for (const s of schema) {
      if (p.id === 'key-visualizer') {
        if (!isOnLane && ['laneLayer', 'laneOpacity'].includes(s.id)) continue;
        if (isOnLane && s.id === 'scrollWindowMs') continue;
        if (s.id === 'borderWidth' && cfg.settings?.barStyle !== 'hollow') continue;
      }
      const curVal = cfg.settings && s.id in cfg.settings ? cfg.settings[s.id] : s.value;
      const commitSetting = async (val) => {
        try {
          await api.updatePlugin(p.id, { settings: { [s.id]: val } });
          const res = await api.listPlugins();
          this.onChanged(res.plugins, p.supports_on_lane);
        } catch (err) {
          this.showToast(err.message);
        }
      };

      if (s.type === 'checkbox') {
        const row = document.createElement('div');
        row.className = 'switch-row';
        row.innerHTML = `
          <span style="font-size:13px;font-weight:600;">${s.title}</span>
          <label class="switch">
            <input type="checkbox" ${curVal ? 'checked' : ''} ${this.locked ? 'disabled' : ''}>
            <span class="switch-track"></span>
          </label>
        `;
        row.querySelector('input').onchange = (e) => commitSetting(e.target.checked);
        customBox.appendChild(row);
      } else if (s.type === 'options') {
        const f = document.createElement('div');
        f.className = 'field';
        const optsHtml = (s.options || []).map(o => {
          const ov = typeof o === 'object' ? o.value : o;
          const ol = typeof o === 'object' ? (o.label || o.value) : o;
          return `<option value="${ov}" ${String(ov) === String(curVal) ? 'selected' : ''}>${ol}</option>`;
        }).join('');
        f.innerHTML = `
          <label class="field-label"><span>${s.title}</span></label>
          <select ${this.locked ? 'disabled' : ''}>${optsHtml}</select>
        `;
        f.querySelector('select').onchange = (e) => commitSetting(e.target.value);
        customBox.appendChild(f);
      } else if (s.type === 'color') {
        const f = document.createElement('div');
        f.className = 'switch-row';
        f.innerHTML = `
          <span style="font-size:13px;font-weight:600;">${s.title}</span>
          <div style="display:flex;align-items:center;gap:8px;">
            <span class="mono" style="font-size:12px;">${curVal}</span>
            <input type="color" value="${curVal || '#00E5FF'}" ${this.locked ? 'disabled' : ''}>
          </div>
        `;
        f.querySelector('input').onchange = (e) => {
          f.querySelector('.mono').textContent = e.target.value;
          commitSetting(e.target.value);
        };
        customBox.appendChild(f);
      } else if (s.type === 'number') {
        const f = document.createElement('div');
        f.className = 'field';
        const hasBounds = s.min !== null && s.min !== undefined && s.max !== null && s.max !== undefined;
        if (hasBounds) {
          f.innerHTML = `
            <label class="field-label"><span>${s.title}</span><span class="mono val-txt">${curVal}</span></label>
            <input type="range" min="${s.min}" max="${s.max}" step="${s.step || 1}" value="${curVal}" ${this.locked ? 'disabled' : ''}>
          `;
          const inp = f.querySelector('input');
          inp.oninput = (e) => { f.querySelector('.val-txt').textContent = e.target.value; };
          inp.onchange = (e) => commitSetting(Number(e.target.value));
        } else {
          f.innerHTML = `
            <label class="field-label"><span>${s.title}</span></label>
            <input type="number" value="${curVal}" step="${s.step || 1}" ${this.locked ? 'disabled' : ''}>
          `;
          f.querySelector('input').onchange = (e) => commitSetting(Number(e.target.value));
        }
        customBox.appendChild(f);
      } else {
        const f = document.createElement('div');
        f.className = 'field';
        f.innerHTML = `
          <label class="field-label"><span>${s.title}</span></label>
          <input type="text" value="${curVal ?? ''}" ${this.locked ? 'disabled' : ''}>
        `;
        f.querySelector('input').onchange = (e) => commitSetting(e.target.value);
        customBox.appendChild(f);
      }
    }
  }
}
