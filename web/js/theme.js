/* Material Design 3 Dynamic Tonal Palette Generator from Seed Hex Color */

function hexToRgb(hex) {
  const clean = String(hex || '#6750A4').replace('#', '');
  if (clean.length !== 6) return [103, 80, 164];
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

function mix(a, b, t) {
  return [
    Math.round(a[0] * (1 - t) + b[0] * t),
    Math.round(a[1] * (1 - t) + b[1] * t),
    Math.round(a[2] * (1 - t) + b[2] * t),
  ];
}

function rgb(c, a) {
  return a === undefined ? `rgb(${c[0]}, ${c[1]}, ${c[2]})` : `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${a})`;
}

export function applyMd3Theme(seedColor, mode = 'dark') {
  const seed = hexToRgb(seedColor);
  const r = document.documentElement.style;
  const isLight = mode === 'light';

  if (isLight) {
    r.setProperty('--md-bg', rgb(mix(seed, [251, 250, 254], 0.96)));
    r.setProperty('--md-surface', rgb(mix(seed, [255, 255, 255], 0.96)));
    r.setProperty('--md-surface-low', rgb(mix(seed, [245, 243, 250], 0.92)));
    r.setProperty('--md-surface-med', rgb(mix(seed, [238, 235, 246], 0.88)));
    r.setProperty('--md-surface-high', rgb(mix(seed, [228, 224, 240], 0.84)));
    r.setProperty('--md-on-surface', '#1C1B1F');
    r.setProperty('--md-on-surface-var', '#49454F');
    r.setProperty('--md-primary', rgb(mix(seed, [0, 0, 0], 0.12)));
    r.setProperty('--md-on-primary', '#FFFFFF');
    r.setProperty('--md-primary-container', rgb(mix(seed, [255, 255, 255], 0.78)));
    r.setProperty('--md-on-primary-container', rgb(mix(seed, [0, 0, 0], 0.62)));
    r.setProperty('--md-secondary-container', rgb(mix(seed, [235, 232, 245], 0.76)));
    r.setProperty('--md-on-secondary-container', rgb(mix(seed, [25, 22, 35], 0.72)));
    r.setProperty('--md-outline', rgb(seed, 0.32));
    r.setProperty('--md-outline-var', rgb(seed, 0.14));
  } else {
    r.setProperty('--md-bg', rgb(mix(seed, [14, 13, 19], 0.93)));
    r.setProperty('--md-surface', rgb(mix(seed, [20, 18, 26], 0.91)));
    r.setProperty('--md-surface-low', rgb(mix(seed, [26, 24, 34], 0.90)));
    r.setProperty('--md-surface-med', rgb(mix(seed, [34, 31, 44], 0.88)));
    r.setProperty('--md-surface-high', rgb(mix(seed, [46, 42, 60], 0.85)));
    r.setProperty('--md-on-surface', '#ECE6F5');
    r.setProperty('--md-on-surface-var', '#C2B9D1');
    r.setProperty('--md-primary', rgb(mix(seed, [255, 255, 255], 0.52)));
    r.setProperty('--md-on-primary', rgb(mix(seed, [12, 8, 24], 0.68)));
    r.setProperty('--md-primary-container', rgb(mix(seed, [22, 18, 34], 0.42)));
    r.setProperty('--md-on-primary-container', rgb(mix(seed, [255, 255, 255], 0.84)));
    r.setProperty('--md-secondary-container', rgb(mix(seed, [48, 44, 62], 0.72)));
    r.setProperty('--md-on-secondary-container', '#EAE2F8');
    r.setProperty('--md-outline', rgb(mix(seed, [255, 255, 255], 0.45), 0.28));
    r.setProperty('--md-outline-var', rgb(mix(seed, [255, 255, 255], 0.45), 0.12));
  }
}
