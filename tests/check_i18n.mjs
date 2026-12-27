// Run with node tests/check_i18n.mjs from the repository root.
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { backendMessage, locales, t } from '../web/js/i18n.js';
import { patternName } from '../web/js/pattern-rows.js';

const keys = Object.keys(locales.zh).sort();
const params = (s) => (s.match(/\{\w+\}/g) || []).sort();
for (const code of ['zh', 'en', 'ja', 'ko']) {
  const messages = locales[code];
  assert.deepEqual(Object.keys(messages).sort(), keys);
  for (const key of keys) {
    assert.ok(messages[key].trim(), code + ': ' + key);
    assert.deepEqual(params(messages[key]), params(locales.zh[key]), code + ': ' + key);
  }
}
const read = (path) => readFileSync(path, 'utf8');
for (const file of readdirSync('web/js').filter((f) => f.endsWith('.js'))) {
  for (const [, key] of read('web/js/' + file).matchAll(/\b(?:tr|t)\('([^']+)'\s*[,)]/g))
    assert.ok(keys.includes(key), file + ': ' + key);
}
for (const [, key] of read('web/index.html').matchAll(/data-i18n-[\w-]+="([^"]+)"/g))
  assert.ok(keys.includes(key), key);

for (const preset of ['ultrafast', 'veryfast', 'fast', 'medium', 'slow'])
  assert.ok(keys.includes('preset.' + preset));
assert.equal(backendMessage('渲染中 (CPU · libx264)'), t('backend.rendering') + ' (CPU · libx264)');
assert.equal(backendMessage('渲染失败: 视频管道写入异常: EPIPE'),
  t('backend.renderError') + ': ' + t('backend.pipe') + ': EPIPE');
assert.equal(patternName('Jumpstream/Handstream Tech'),
  t('patterns.Jumpstream') + '/' + t('patterns.Handstream') + ' ' + t('patterns.Tech'));
let builtins = 0;
for (const dir of readdirSync('plugins', { withFileTypes: true })) {
  if (!dir.isDirectory()) continue;
  const base = 'plugins/' + dir.name + '/';
  if (!readdirSync(base).includes('manifest.json')) continue;
  const manifest = JSON.parse(read(base + 'manifest.json'));
  if (!manifest.builtin) continue;
  builtins++;
  for (const code of ['en', 'ja', 'ko']) {
    assert.ok(manifest.names[code] && manifest.descriptions[code], base + code);
    for (const field of JSON.parse(read(base + 'settings.json'))) {
      for (const item of [field, ...(field.options || [])]) {
        assert.ok(item.labels[code], base + field.uniqueID + code);
        if (item.description) assert.ok(item.descriptions[code]);
      }
    }
  }
}
console.log(keys.length, 'keys in all 4 locales,', builtins, 'built-in plugins');
