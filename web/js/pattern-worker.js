import { parseOsuManiaFromText } from '../vendor/mania-patterns/parser/patternOsuParser.js';
import { fromChart } from '../vendor/mania-patterns/patterns/summary.js';

self.onmessage = async ({data: {digest, rate}}) => {
  try {
    const response = await fetch('/api/beatmap/patterns/' + digest);
    if (!response.ok) throw new Error();
    const chart = parseOsuManiaFromText(await response.text());
    const report = fromChart(chart);
    const groups = report.Clusters.slice(0, 8).map(c => {
      const ln = ['Coordination', 'Density', 'Wildcard'].includes(c.Pattern);
      return (ln ? 'LN ' + c.Pattern + ' · ' : '') + c.format(rate);
    });
    // Count successive LN chords sharing a column, separately from the upstream clusters.
    let previous = [], last = -Infinity, repeats = 0;
    for (const row of chart.Notes) {
      const heads = row.Data.flatMap((type,i) => type === 2 ? [i] : []);
      if (!heads.length) continue;
      if (heads.length >= 2 && previous.length >= 2 && row.Time - last <= 250 * rate &&
          heads.some(i => previous.includes(i))) repeats++;
      last = row.Time;
      previous = heads;
    }
    if (repeats) groups.push('LN Chordjack · ' + repeats + ' 组');
    postMessage([report.ModeTag, ...groups].join('  /  '));
  } catch {
    postMessage('');
  }
};
