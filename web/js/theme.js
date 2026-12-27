export function applyMd3Theme(seed, mode = 'dark') {
  const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  const mix = (a, b, t) => a.map((v, i) => Math.round(v * (1 - t) + b[i] * t));
  const css = (c, a = 1) => `rgb(${c.join(' ')} / ${a})`;
  const lum = (c) =>
    c
      .map((v) => ((v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
      .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
  const s = hex(seed),
    L = mode === 'light',
    W = [255, 255, 255],
    K = [0, 0, 0];
  const acc = L ? s : mix(s, W, 0.45);
  let ink = acc;
  if (L) while (1.05 / (lum(ink) + 0.05) < 4.6) ink = mix(ink, K, 0.08);
  const v = L
    ? {
        bg: css(mix(s, [240, 240, 242], 0.96)),
        surface: css(mix(s, [253, 253, 254], 0.98)),
        raised: css(mix(s, [232, 232, 236], 0.95)),
        field: '#fff',
        segon: '#fff',
        ink: '#1a191d',
        ink2: '#5b5862',
        line: css(K, 0.09),
        line2: css(K, 0.17),
        warn: '#a85a00',
        warnbg: '#fff0d6',
      }
    : {
        bg: css(mix(s, [15, 15, 17], 0.97)),
        surface: css(mix(s, [24, 24, 27], 0.96)),
        raised: css(mix(s, [37, 37, 41], 0.95)),
        field: css(mix(s, [18, 18, 20], 0.97)),
        segon: css(mix(s, [64, 64, 70], 0.92)),
        ink: '#eeecf1',
        ink2: '#a9a5b1',
        line: css(W, 0.08),
        line2: css(W, 0.16),
        warn: '#ffb454',
        warnbg: '#3a2d18',
      };
  Object.assign(v, {
    accent: css(acc),
    'accent-ink': css(ink),
    'accent-stage': css(mix(s, W, 0.5)),
    'on-accent': lum(acc) > 0.2 ? '#17161a' : '#fff',
    sel: css(acc, L ? 0.14 : 0.2),
  });
  for (const k in v) document.documentElement.style.setProperty('--' + k, v[k]);
  document.documentElement.style.colorScheme = mode;
}
