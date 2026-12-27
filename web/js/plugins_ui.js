import { t as tr, language, pluginName } from './i18n.js';
import { esc } from './ui.js';

function setting(s, curVal) {
  const title = esc(s.labels?.[language] || s.title || s.id),
    id = esc(s.id),
    value = esc(curVal ?? '');
  if (s.type === 'checkbox')
    return `<label class="f line"><span>${title}</span><input class="sw" type="checkbox" data-ps="${id}" ${curVal ? 'checked' : ''}></label>`;
  if (s.type === 'options') {
    const opts = (s.options || []).map((o) => {
      const v = o?.value ?? o;
      return `<option value="${esc(v)}" ${String(v) === String(curVal) ? 'selected' : ''}>${esc(o?.labels?.[language] || o?.label || v)}</option>`;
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
  ['press', 'press'],
  ['release', 'release'],
  ['hit', 'judgements'],
];
const lineFields = new Set(['showHitMarkers', ...lines.flatMap(([id]) => [id + 'Thickness', id + 'Opacity'])]);

function lineSettings(schema, settings) {
  const control = (id, title) => {
    const s = schema.get(id);
    return setting(title ? { ...s, labels: null, title } : s, settings[id] ?? s.value);
  };
  return `<section class="key-lines" aria-label="${tr('lines')}">
    <div class="row-b"><strong>${tr('lines')}</strong>${control('showHitMarkers')}</div>
    ${lines.map(([id, name]) => `<div class="key-line" role="group" aria-label="${tr(name)} · ${tr('lines')}">
      <span>${tr(name)}</span>
      ${control(id + 'Thickness', tr('thickness'))}
      ${control(id + 'Opacity', tr('opacity'))}
    </div>`).join('')}
    <p class="hint">${tr('linesHint')}</p>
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
    const hint = s.descriptions?.[language] || s.description;
    if (hint) fields.push(`<p class="hint">${esc(hint)}</p>`);
  }
  const lane = isOnLane,
    c = cfg;
  return (
    head(esc(pluginName(p))) +
    `<p class="dim">${esc(p.descriptions?.[language] || p.description || '')}</p><label class="f line"><span>${tr('show')}</span><input class="sw" type="checkbox" data-tog="plugin:${esc(p.id)}" ${c.enabled ? 'checked' : ''}></label>
    ${lane ? '' : `<label class="f line"><span>${tr('onResults')}</span><input class="sw" type="checkbox" data-pc="show_on_results" ${c.show_on_results ? 'checked' : ''}></label>`}

  ${fields.join('')}
      ${
        lane
          ? ''
          : `<label class="f"><span>${tr('windowOpacity')}<b><output>${Math.round(c.opacity * 100)}</output>%</b></span><input type="range" data-pc="opacity" min="10" max="100" value="${Math.round(c.opacity * 100)}"></label>
    <div class="g4">${[
      ['x', tr('left')],
      ['y', tr('top')],
      ['width', tr('width')],
      ['height', tr('height')],
    ]
      .map(
        ([k, l]) =>
          `<label class="f"><span>${l}</span><input type="number" data-pc="${k}" value="${esc(c[k])}" min="${k === 'width' ? 60 : k === 'height' ? 40 : 0}" max="${k === 'width' || k === 'x' ? 1920 : 1080}"></label>`,
      )
      .join('')}</div>`
      }${p.builtin ? '' : `<p style="margin-top:22px"><button class="btn" data-act="askdel">${tr('delete')}</button></p>`}</div>`
  );
}
