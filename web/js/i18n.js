import zh from '../locales/zh.js';
import en from '../locales/en.js';
import ja from '../locales/ja.js';
import ko from '../locales/ko.js';

export const locales = { zh, en, ja, ko };
export const languageNames = { zh: '简体中文', en: 'English', ja: '日本語', ko: '한국어' };
const storageKey = 'om_language';
let saved;
try {
  saved = globalThis.window?.localStorage?.getItem(storageKey);
} catch {}
const initial = saved ?? globalThis.window?.navigator?.language?.split('-')[0];
export let language = Object.hasOwn(locales, initial) ? initial : 'zh';

export function t(key, params = {}) {
  const text = locales[language][key] ?? zh[key] ?? key;
  return text.replace(/\{(\w+)\}/g, (token, name) => params[name] ?? token);
}

export function translateShell() {
  document.documentElement.lang = language;
  for (const attr of ['text', 'alt', 'title', 'aria-label']) {
    const data = 'data-i18n-' + attr;
    for (const el of document.querySelectorAll('[' + data + ']')) {
      const value = t(el.getAttribute(data));
      // Keep child nodes like the score notification dot intact.
      if (attr === 'text') el.firstChild.nodeValue = value;
      else el.setAttribute(attr, value);
    }
  }
}

export function setLanguage(code) {
  if (!Object.hasOwn(locales, code)) return;
  language = code;
  try {
    localStorage.setItem(storageKey, code);
  } catch {}
  translateShell();
}

export const pluginName = (p) => p.names?.[language] || p.name;

// Keep the original API messages and preserve encoder names, paths and diagnostics.
const messages = new Map();
for (const key of Object.keys(zh).filter((k) => k.startsWith('backend.'))) {
  for (const source of [zh, en]) messages.set(source[key], key);
}
messages.set('Failed to fetch', 'backend.offline');

export function backendMessage(message = '') {
  if (!message) return '';
  if (message.startsWith('CDP error in ')) return t('backend.cdpError') + ' · ' + message.slice(13);
  if (message.startsWith('FFmpeg 编码失败 (code ')) {
    return message.replace('FFmpeg 编码失败 (code ', t('backend.encode') + ' (' + t('backend.code') + ' ');
  }
  if (messages.has(message)) return t(messages.get(message));
  for (const [source, key] of messages) {
    if (message.startsWith(source + ': ')) return t(key) + ': ' + backendMessage(message.slice(source.length + 2));
    if (message.startsWith(source + ' (')) return t(key) + message.slice(source.length);
  }
  return message;
}
