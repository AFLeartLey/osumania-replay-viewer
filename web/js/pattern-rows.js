import { t as tr, locales } from './i18n.js';
// Translate after grouping so display names never affect weights or ordering.
export function patternName(name) {
  if (!name) return name;
  if (name.includes('/')) return name.split('/').map(patternName).join('/');
  const suffix = name.match(/^(.+) (Density|Hybrid|Tech)$/);
  if (suffix) return patternName(suffix[1]) + ' ' + patternName(suffix[2]);
  const key = 'patterns.' + name;
  return Object.hasOwn(locales.zh, key) ? tr(key) : name;
}

// Input is already sorted by importance. Preserve the first occurrence of each core pattern.
export function patternRows(clusters) {
  const merged = new Map();
  for (const { Pattern, SpecificTypes, Amount, BPM } of clusters) {
    if (!merged.has(Pattern)) merged.set(Pattern, { name: Pattern, amount: 0, bpm: 0, weights: new Map() });
    const group = merged.get(Pattern);
    group.amount += Amount;
    group.bpm = Math.max(group.bpm, BPM);
    for (const [type, ratio] of SpecificTypes) {
      group.weights.set(type, (group.weights.get(type) || 0) + ratio * Amount);
    }
  }
  const shown = Array.from(merged.values()).slice(0, 5);
  const maximum = Math.max(0, ...shown.map((group) => group.amount));
  return Array.from({ length: 5 }, (_, i) => {
    const group = shown[i];
    if (!group) return { name: '-', width: 0, types: '-', bpm: 0 };
    const types = Array.from(group.weights)
      .map(([name, weight]) => [name, group.amount ? weight / group.amount : 0])
      .sort((a, b) => b[1] - a[1])
      .map(([name, ratio]) => `${patternName(name)} (${(ratio * 100).toFixed(1)}%)`)
      .join(', ');
    return {
      name: patternName(group.name),
      width: maximum ? (group.amount / maximum) * 100 : 0,
      types: types || '-',
      bpm: group.bpm,
    };
  });
}
