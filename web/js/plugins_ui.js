import { esc } from './ui.js';

function setting(s, curVal) {
  const title = esc(s.title || s.id),
    id = esc(s.id),
    value = esc(curVal ?? '');
  if (s.type === 'checkbox')
    return `<label class="f line"><span>${title}</span><input class="sw" type="checkbox" data-ps="${id}" ${curVal ? 'checked' : ''}></label>`;
  if (s.type === 'options') {
    const opts = (s.options || []).map((o) => {
      const v = o?.value ?? o;
      return `<option value="${esc(v)}" ${String(v) === String(curVal) ? 'selected' : ''}>${esc(o?.label ?? v)}</option>`;
    });
    return `<label class="f"><span>${title}</span><select data-ps="${id}">${opts.join('')}</select></label>`;
  }
  if (s.type === 'color')
    return `<label class="f line"><span>${title}</span><input type="color" data-ps="${id}" value="${value}"></label>`;
  if (s.type === 'number') {
    const bounds = s.min != null && s.max != null;
    return `<label class="f"><span>${title}${bounds ? '<b><output>' + value + '</output></b>' : ''}</span>
    <input type="${bounds ? 'range' : 'number'}" data-ps="${id}" value="${value}" step="${esc(s.step || 1)}"
      ${s.min != null ? 'min="' + esc(s.min) + '"' : ''} ${s.max != null ? 'max="' + esc(s.max) + '"' : ''}></label>`;
  }
  return `<label class="f"><span>${title}</span><input type="text" data-ps="${id}" value="${value}"></label>`;
}

const lines = [
  ['press', '按下'],
  ['release', '松开'],
  ['hit', '判定'],
];
const lineFields = new Set(['showHitMarkers', ...lines.flatMap(([id]) => [id + 'Thickness', id + 'Opacity'])]);

function lineSettings(schema, settings) {
  const control = (id, title) => {
    const s = schema.get(id);
    return setting(title ? { ...s, title } : s, settings[id] ?? s.value);
  };
  return `<section class="key-lines" aria-label="标线">
    <div class="row-b"><strong>标线</strong>${control('showHitMarkers')}</div>
    ${lines.map(([id, name]) => `<div class="key-line" role="group" aria-label="${name}标线">
      <span>${name}</span>
      ${control(id + 'Thickness', '粗细 (px)')}
      ${control(id + 'Opacity', '透明度')}
    </div>`).join('')}
    <p class="hint">粗细设为 0 关闭该线，透明度 1 为完全不透明。</p>
  </section>`;
}

export function pluginPage(p, head) {
  const cfg = p.config,
    isOnLane = p.supports_on_lane && cfg.settings?.renderMode === 'on_lane';
  const fields = [];
  const schema = p.settings_schema || [];
  const byId = new Map(schema.map((s) => [s.id, s]));
  const groupLines = p.id === 'key-visualizer' && [...lineFields].every((id) => byId.has(id));
  for (const s of schema) {
    if (p.id === 'key-visualizer') {
      if (groupLines && lineFields.has(s.id)) {
        if (s.id === 'pressThickness') fields.push(lineSettings(byId, cfg.settings || {}));
        continue;
      }
      if (!isOnLane && ['laneLayer', 'laneOpacity'].includes(s.id)) continue;
      if (isOnLane && s.id === 'scrollWindowMs') continue;
      if (s.id === 'borderWidth' && cfg.settings?.barStyle !== 'hollow') continue;
    }
    const curVal = cfg.settings && s.id in cfg.settings ? cfg.settings[s.id] : s.value;

    fields.push(setting(s, curVal));
  }
  const lane = isOnLane,
    c = cfg;
  return (
    head(esc(p.name)) +
    `<p class="dim">${esc(p.description || '')}</p><label class="f line"><span>显示</span><input class="sw" type="checkbox" data-tog="plugin:${esc(p.id)}" ${c.enabled ? 'checked' : ''}></label>
    ${lane ? '' : `<label class="f line"><span>结算页也显示</span><input class="sw" type="checkbox" data-pc="show_on_results" ${c.show_on_results ? 'checked' : ''}></label>`}

  ${fields.join('')}
      ${
        lane
          ? ''
          : `<label class="f"><span>不透明度<b><output>${Math.round(c.opacity * 100)}</output>%</b></span><input type="range" data-pc="opacity" min="10" max="100" value="${Math.round(c.opacity * 100)}"></label>
    <div class="g4">${[
      ['x', '左'],
      ['y', '上'],
      ['width', '宽'],
      ['height', '高'],
    ]
      .map(
        ([k, l]) =>
          `<label class="f"><span>${l}</span><input type="number" data-pc="${k}" value="${esc(c[k])}" min="${k === 'width' ? 60 : k === 'height' ? 40 : 0}" max="${k === 'width' || k === 'x' ? 1920 : 1080}"></label>`,
      )
      .join('')}</div>`
      }${p.builtin ? '' : '<p style="margin-top:22px"><button class="btn" data-act="askdel">删除插件</button></p>'}</div>`
  );
}
