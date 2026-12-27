import { t as tr, language } from './i18n.js';
/* Backend REST API client for OM Replay Renderer Console */

async function request(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || tr('request', { code: res.status }));
  }
  return data;
}

export const api = {
  stableScroll: () => request('/api/osu/scroll'),
  getConfig: () => request('/api/config'),
  updateConfig: (patch) => request('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  }),
  scanOsu: (osuDir, forceSongsScan = false) => request('/api/osu/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ osu_dir: osuDir, force_songs_scan: forceSongsScan }),
  }),
  getScanStatus: () => request('/api/osu/scan/status'),
  getRenderDevices: (refresh = false) => request(`/api/system/devices${refresh ? '?refresh=1' : ''}`),
  createDemo: () => request('/api/osu/create-demo', { method: 'POST' }),
  searchReplays: (q = '') => request(`/api/replays?q=${encodeURIComponent(q)}`),
  reviewInput: (session_id, choice) => request('/api/session/input-review', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id, choice }),
  }),
  searchBeatmaps: (q = '', maniaOnly = true) => request(`/api/beatmaps?q=${encodeURIComponent(q)}&mania_only=${maniaOnly ? 1 : 0}`),
  loadSession: (replayPath, beatmapPath, skinId) => request('/api/session/load', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ replay_path: replayPath, beatmap_path: beatmapPath, skin_id: skinId }),
  }),
  getPreviewState: (timeMs) => request(`/api/preview/state?compact=1&time_ms=${encodeURIComponent(timeMs)}`),
  listPlugins: () => request('/api/plugins'),
  updatePlugin: (pid, patch) => request(`/api/plugins/${encodeURIComponent(pid)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  }),
  importPluginZip: (file) => {
    const fd = new FormData();
    fd.append('file', file);
    return request('/api/plugins/import', { method: 'POST', body: fd });
  },
  importPluginPath: (folderPath) => request('/api/plugins/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ folder_path: folderPath }),
  }),
  deletePlugin: (pid) => request(`/api/plugins/${encodeURIComponent(pid)}`, { method: 'DELETE' }),
  startRender: (outputFilename = '', clip = null) => request('/api/render/start', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ output_filename: outputFilename, clip }),
  }),
  getRenderStatus: () => request('/api/render/status'),
  cancelRender: () => request('/api/render/cancel', { method: 'POST' }),
  pickPath: (mode, initialDir = '') => request('/api/system/pick-path', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode, initial_dir: initialDir, language }),
  }),
};
