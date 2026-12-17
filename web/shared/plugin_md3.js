/* Shared MD3 dynamic color sync + tosu WebSocket v2 connector for built-in plugins */
(function () {
  function hexToRgb(hex) {
    const clean = String(hex || '#6750A4').replace('#', '');
    if (clean.length !== 6) return [103, 80, 164];
    return [
      parseInt(clean.slice(0, 2), 16),
      parseInt(clean.slice(2, 4), 16),
      parseInt(clean.slice(4, 6), 16),
    ];
  }

  function mix(c1, c2, t) {
    return [
      Math.round(c1[0] * (1 - t) + c2[0] * t),
      Math.round(c1[1] * (1 - t) + c2[1] * t),
      Math.round(c1[2] * (1 - t) + c2[2] * t),
    ];
  }

  function rgbStr(c, a) {
    return a === undefined ? `rgb(${c[0]},${c[1]},${c[2]})` : `rgba(${c[0]},${c[1]},${c[2]},${a})`;
  }

  window.applyOmTheme = function (theme) {
    if (!theme) return;
    const seed = hexToRgb(theme.seed_color || '#6750A4');
    const isLight = theme.mode === 'light';
    const root = document.documentElement.style;
    if (isLight) {
      const primary = mix(seed, [0, 0, 0], 0.12);
      const container = mix(seed, [255, 255, 255], 0.78);
      const surf = mix(seed, [250, 250, 254], 0.94);
      root.setProperty('--md-primary', rgbStr(primary));
      root.setProperty('--md-primary-container', rgbStr(container));
      root.setProperty('--md-on-primary-container', rgbStr(mix(seed, [0, 0, 0], 0.6)));
      root.setProperty('--md-surface', rgbStr(surf, 0.88));
      root.setProperty('--md-surface-high', rgbStr(mix(seed, [240, 240, 248], 0.86), 0.94));
      root.setProperty('--md-on-surface', '#1C1B1F');
      root.setProperty('--md-on-surface-variant', '#49454F');
      root.setProperty('--md-outline', rgbStr(seed, 0.28));
    } else {
      const primary = mix(seed, [255, 255, 255], 0.52);
      const container = mix(seed, [18, 16, 24], 0.45);
      const surf = mix(seed, [16, 15, 22], 0.90);
      root.setProperty('--md-primary', rgbStr(primary));
      root.setProperty('--md-primary-container', rgbStr(container));
      root.setProperty('--md-on-primary-container', rgbStr(mix(seed, [255, 255, 255], 0.82)));
      root.setProperty('--md-surface', rgbStr(surf, 0.86));
      root.setProperty('--md-surface-high', rgbStr(mix(seed, [28, 26, 36], 0.84), 0.92));
      root.setProperty('--md-on-surface', '#ECE6F5');
      root.setProperty('--md-on-surface-variant', '#C4BDD0');
      root.setProperty('--md-outline', rgbStr(primary, 0.28));
    }
  };

  window.connectTosuV2 = function (onData, onSettings) {
    let settings = window.__OM_SETTINGS__ || {};
    let lastData = null;

    if (onSettings) {
      window.addEventListener('om:settings', (ev) => {
        settings = ev.detail || {};
        onSettings(settings);
        if (lastData) onData(lastData, settings);
      });
      if (Object.keys(settings).length) onSettings(settings);
    }

    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${location.host}/websocket/v2`);
    ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        lastData = data;
        if (data && data.om && data.om.theme) {
          window.applyOmTheme(data.om.theme);
        }
        onData(data, window.__OM_SETTINGS__ || settings);
      } catch (e) {}
    };
    return ws;
  };
})();
