import { parseOsuManiaFromText } from '../vendor/mania-patterns/parser/patternOsuParser.js';
import { fromChart } from '../vendor/mania-patterns/patterns/summary.js';

self.onmessage = async ({ data: { digest, rate } }) => {
  try {
    const response = await fetch('/api/beatmap/patterns/' + digest);
    if (!response.ok) throw new Error();
    const chart = parseOsuManiaFromText(await response.text());
    const report = fromChart(chart);
    // Count successive LN chords sharing a column, separately from the upstream clusters.
    let previous = [],
      last = -Infinity,
      repeats = 0;
    for (const row of chart.Notes) {
      const heads = row.Data.flatMap((type, i) => (type === 2 ? [i] : []));
      if (!heads.length) continue;
      if (
        heads.length >= 2 &&
        previous.length >= 2 &&
        row.Time - last <= 250 * rate &&
        heads.some((i) => previous.includes(i))
      )
        repeats++;
      last = row.Time;
      previous = heads;
    }

    // Copy the data only. Upstream clusters also contain a format method.
    postMessage({
      source: 'mania-patterns',
      keys: chart.Keys,
      rate,
      modeTag: report.ModeTag,
      category: report.Category,
      lnPercent: report.LNPercent,
      hbRowRatio: report.HBRowRatio,
      svAmount: report.SVAmount,
      duration: report.Duration,
      clusters: report.Clusters.map((c) => ({
        Pattern: c.Pattern,
        SpecificTypes: c.SpecificTypes.map(([name, ratio]) => [name, ratio]),
        RatingMultiplier: c.RatingMultiplier,
        BPM: c.BPM,
        Mixed: c.Mixed,
        Amount: c.Amount,
        Importance: c.Importance,
      })),
      extra: { lnChordjackRepeats: repeats },
    });
  } catch {
    postMessage(null);
  }
};
