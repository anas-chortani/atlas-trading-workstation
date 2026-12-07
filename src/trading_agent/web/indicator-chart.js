/* Chart geometry for observed indicators. No quotes, candles or signals are generated. */
(function (global) {
  'use strict';
  // Literal SVG colours keep exported charts self-contained and readable
  // offline. These semantic roles match the application CSS design tokens.
  const theme = Object.freeze({
    background: '#101015', grid: '#2a2633', gridStrong: '#393241',
    text: '#f2f0f6', axis: '#a39cac', muted: '#908798',
    bullish: '#16dca1', bearish: '#e44686', amber: '#f5a623',
    violet: '#b497f0', cyan: '#78c9de', blue: '#82a9e9',
    rose: '#d99bc7', peach: '#e9b98c', sage: '#9ec6b2',
    pivotHigh: '#d9a0b4', pivotLow: '#83c6b3', current: '#d1c9df',
    drawing: '#c3a8f1', focus: '#dfcbff',
    font: 'Inter, Segoe UI, Arial, sans-serif'
  });
  global.AtlasChartTheme = theme;
  const finite = value => value !== null && value !== undefined && value !== '' && Number.isFinite(Number(value));
  const number = value => Number(value);
  const FIB = [0, .236, .382, .5, .618, .786, 1];

  function segments(points, maxGap = Infinity) {
    const result = []; let part = [];
    for (const point of points || []) {
      if (!point || !finite(point.timestamp) || !finite(point.price)) {
        if (part.length) result.push(part); part = []; continue;
      }
      const next = {timestamp: number(point.timestamp), price: number(point.price)};
      if (part.length && (next.timestamp <= part.at(-1).timestamp || next.timestamp - part.at(-1).timestamp > maxGap)) {
        result.push(part); part = [];
      }
      part.push(next);
    }
    if (part.length) result.push(part);
    return result;
  }

  function createModel({all = [], data = [], rows = [], annotations = {}, toggles = {}, step = 900, atLatest = true}) {
    const model = {lines: [], cloud: [], values: [], notes: [], forwardBars: 0, confirmedPivots: [], asOf: null};
    const features = new Map(rows.filter(row => finite(row.timestamp)).map(row => [number(row.timestamp), row]));
    const visible = data.filter(bar => !bar.forming && features.has(number(bar.timestamp)));
    if (!visible.length) {
      if (Object.values(toggles).some(Boolean)) model.notes.push('Indicator values need completed candles; a forming quote is not an indicator observation.');
      return model;
    }
    const first = number(data[0].timestamp), last = number(visible.at(-1).timestamp), asOf = last + step;
    model.asOf = asOf;
    const rowAt = bar => features.get(number(bar.timestamp));
    function line(points, color, label, dashed = false, gap = Infinity) {
      const parts = segments(points, gap);
      parts.forEach((part, index) => model.lines.push({points: part, color, label: index === parts.length - 1 ? label : '', dashed}));
      points.filter(Boolean).forEach(point => {
        if (finite(point.price) && point.timestamp >= first && point.timestamp <= last + step * (atLatest ? 27 : 1)) model.values.push(number(point.price));
      });
    }
    function series(key, color, label) {
      line(data.map(bar => {
        const value = rowAt(bar)?.[key];
        return finite(value) ? {timestamp: number(bar.timestamp), price: number(value)} : null;
      }), color, label, false, step);
    }

    if (toggles.ichimoku) {
      series('ichimoku_tenkan9', theme.amber, 'Ichimoku · Tenkan 9');
      series('ichimoku_kijun26', theme.violet, 'Ichimoku · Kijun 26');
      const cloud = visible.map(bar => ({timestamp: number(bar.timestamp),
        a: rowAt(bar)?.ichimoku_cloud_a, b: rowAt(bar)?.ichimoku_cloud_b, projected: false}));
      if (atLatest) {
        const observed = all.filter(bar => !bar.forming && features.has(number(bar.timestamp)) && number(bar.timestamp) <= last);
        for (let index = Math.max(0, observed.length - 26); index < observed.length; index++) {
          const origin = observed[index], row = rowAt(origin), offset = index + 26 - observed.length + 1;
          if (offset <= 0 || !finite(row?.ichimoku_span_a) || !finite(row?.ichimoku_span_b)) continue;
          cloud.push({timestamp: last + offset * step, a: number(row.ichimoku_span_a), b: number(row.ichimoku_span_b),
                      projected: true, origin: number(origin.timestamp)});
        }
        if (cloud.some(point => point.projected)) model.forwardBars = 27;
      }
      for (let index = 1; index < cloud.length; index++) {
        const previous = cloud[index - 1], current = cloud[index];
        if (![previous.a, previous.b, current.a, current.b].every(finite) || current.timestamp - previous.timestamp !== step) continue;
        model.cloud.push([previous, current]);
        model.values.push(number(previous.a), number(previous.b), number(current.a), number(current.b));
      }
      for (const [key, color, label] of [['a', theme.pivotLow, 'Ichimoku · Span A'], ['b', theme.pivotHigh, 'Ichimoku · Span B']]) {
        line(cloud.map(point => finite(point[key]) ? {timestamp: point.timestamp, price: number(point[key])} : null), color, label, false, step);
      }
      if (!model.cloud.length) model.notes.push('Ichimoku cloud needs 78 completed bars for its full displaced cloud.');
      else model.notes.push('Ichimoku 9/26/52 · cloud projected 26 chart intervals from observed history; no future prices are shown.');
    }
    if (toggles.chikou) {
      const observed = all.filter(bar => !bar.forming && features.has(number(bar.timestamp)) && number(bar.timestamp) <= last);
      line(observed.map((bar, index) => index >= 26 && finite(bar.close) ?
        {timestamp: number(observed[index - 26].timestamp), price: number(bar.close)} : null), theme.sage, 'Chikou · observed close shifted back · visual only', true, step);
      model.notes.push('Chikou is a visual 26-bar backward shift of closes known at this view; it is not historical predictive evidence.');
    }

    const pivots = new Map();
    for (const point of annotations.zigzag?.confirmed_pivots || []) {
      if (![point.timestamp, point.price, point.confirmed_at].every(finite) || number(point.confirmed_at) > asOf) continue;
      if (!['HIGH', 'LOW'].includes(point.type)) continue;
      pivots.set(number(point.timestamp) + ':' + point.type, {...point, timestamp: number(point.timestamp), price: number(point.price), confirmed_at: number(point.confirmed_at)});
    }
    for (const row of rows) {
      if (!finite(row.timestamp) || number(row.timestamp) > last || !finite(row.zigzag_pivot_price) || !finite(row.zigzag_pivot_timestamp)) continue;
      const type = row.zigzag_pivot_type;
      if (!['HIGH', 'LOW'].includes(type)) continue;
      const point = {timestamp: number(row.zigzag_pivot_timestamp), price: number(row.zigzag_pivot_price), type,
        confirmed_at: finite(row.closed_at) ? number(row.closed_at) : number(row.timestamp) + step};
      if (point.confirmed_at <= asOf) pivots.set(point.timestamp + ':' + type, point);
    }
    model.confirmedPivots = [...pivots.values()].sort((a, b) => a.timestamp - b.timestamp);
    if (toggles.zigzag) {
      if (model.confirmedPivots.length > 1) {
        const selected = model.confirmedPivots.filter((point, index, list) => point.timestamp >= first || list[index + 1]?.timestamp >= first);
        line(selected, theme.rose, 'ZigZag · confirmed close swings · 2×ATR', false);
      } else model.notes.push('ZigZag needs a confirmed 2×ATR close reversal; the current unfinished swing is not treated as confirmed.');
    }
    if (toggles.fibonacci) {
      const anchors = model.confirmedPivots.slice(-2);
      if (anchors.length === 2 && anchors[0].type !== anchors[1].type && anchors[0].price !== anchors[1].price) {
        const [a, b] = anchors, from = Math.max(first, b.confirmed_at), to = last + step * (atLatest ? 5 : 1);
        FIB.forEach(ratio => {
          const value = b.price + (a.price - b.price) * ratio;
          line([{timestamp: from, price: value}, {timestamp: to, price: value}], ratio === .618 ? theme.amber : theme.violet,
            'Fib ' + (ratio * 100).toFixed(ratio === .236 || ratio === .382 || ratio === .618 || ratio === .786 ? 1 : 0) + '% · confirmed swing', true);
        });
        model.notes.push('Automatic Fibonacci uses the latest two confirmed swings available at this view. Manual Fibonacci remains in Drawing tools.');
      } else model.notes.push('Automatic Fibonacci is waiting for two opposite confirmed swing anchors. Use Drawing tools → Fibonacci to place your own anchors.');
    }

    function pivotLines(kind) {
      const sessions = new Map();
      for (const bar of visible) {
        const row = rowAt(bar), context = row?.pivot_context;
        if (row?.pivot_status !== 'available' || !context || !finite(context.available_at) || number(context.available_at) > number(bar.timestamp) + step) continue;
        const start = context.for_session_start, end = context.for_session_end;
        if (!finite(start) || !finite(end) || number(end) <= first) continue;
        sessions.set(number(start), {row, context});
      }
      const keys = kind === 'pivot' ? ['pivot_p', 'pivot_r1', 'pivot_r2', 'pivot_r3', 'pivot_s1', 'pivot_s2', 'pivot_s3'] :
        ['camarilla_h1', 'camarilla_h2', 'camarilla_h3', 'camarilla_h4', 'camarilla_l1', 'camarilla_l2', 'camarilla_l3', 'camarilla_l4'];
      const latestSession = Math.max(...sessions.keys());
      for (const [start, {row, context}] of sessions) for (const key of keys) {
        if (!finite(row[key])) continue;
        const suffix = key.split('_').at(-1).toUpperCase(), color = /R|H/.test(suffix) ? theme.pivotHigh : /S|L/.test(suffix) ? theme.pivotLow : theme.amber;
        const to = Math.min(number(context.for_session_end), last + step * (atLatest ? 5 : 1));
        if (to <= Math.max(first, start)) continue;
        line([{timestamp: Math.max(first, start), price: number(row[key])}, {timestamp: to, price: number(row[key])}], color,
          start === latestSession ? (kind === 'pivot' ? 'Pivot ' : 'Camarilla ') + suffix : '', true);
      }
      if (!sessions.size) model.notes.push((kind === 'pivot' ? 'Pivot points' : 'Camarilla') + ': ' +
        (rowAt(visible.at(-1))?.pivot_context?.unavailable_reason || 'a complete prior UTC session is unavailable; partial-day levels are not invented.'));
      else model.notes.push((kind === 'pivot' ? 'Traditional pivot' : 'Camarilla') + ' levels use the previous completed UTC session, not the unfinished day.');
    }
    if (toggles.pivots) pivotLines('pivot');
    if (toggles.camarilla) pivotLines('camarilla');
    return model;
  }

  function draw(model, {layer, sv, x, y, phase = 'all', maxLabelWidth = Infinity}) {
    const labelBoxes = [];
    for (const [a, b] of phase === 'lines' ? [] : model.cloud || []) {
      const upward = (number(a.a) / 2 + number(b.a) / 2) >= (number(a.b) / 2 + number(b.b) / 2);
      layer.append(sv('polygon', {points: [[x(a.timestamp), y(a.a)], [x(b.timestamp), y(b.a)], [x(b.timestamp), y(b.b)], [x(a.timestamp), y(a.b)]].map(point => point.join(',')).join(' '),
        fill: upward ? theme.bullish : theme.bearish, 'fill-opacity': b.projected ? .12 : .2, stroke: 'none'}));
    }
    for (const line of phase === 'cloud' ? [] : model.lines || []) {
      if (line.points.length < 2) continue;
      const path = sv('path', {d: 'M' + line.points.map(point => [x(point.timestamp), y(point.price)].join(',')).join(' L'),
        fill: 'none', stroke: line.color, 'stroke-width': 1.25, 'stroke-dasharray': line.dashed ? '4 4' : 'none',
        'data-indicator-label': line.label || '', ...(line.label ? {role: 'img', 'aria-label': line.label} : {})});
      if (line.label) path.append(sv('title', {}, line.label));
      layer.append(path);
      if (line.label) {
        const maxCharacters = finite(maxLabelWidth) ? Math.max(10, Math.floor(number(maxLabelWidth) / 4.7)) : Infinity;
        const printedLabel = line.label.length > maxCharacters ? line.label.slice(0, maxCharacters - 1) + '…' : line.label;
        const end = line.points.at(-1), labelX = x(end.timestamp) - 5, labelY = y(end.price) - 5;
        // Several independent studies can legitimately share a level. Keep
        // every path and its accessible/hover title; suppress only colliding
        // printed names instead of drawing unreadable text over other text.
        const box = {left: labelX - String(printedLabel).length * 4.7 - 3,
          right: labelX + 3, top: labelY - 11, bottom: labelY + 3};
        const overlaps = labelBoxes.some(other => box.left < other.right && box.right > other.left &&
          box.top < other.bottom && box.bottom > other.top);
        if (!overlaps && [labelX, labelY].every(Number.isFinite)) {
          labelBoxes.push(box);
          const label = sv('text', {x: labelX, y: labelY, 'text-anchor': 'end', fill: line.color, 'font-size': 9,
            'aria-hidden': 'true', 'font-family': theme.font}, printedLabel);
          label.append(sv('title', {}, line.label));
          layer.append(label);
        }
      }
    }
  }
  const api = {segments, createModel, draw, theme};
  global.AtlasIndicatorChart = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window === 'undefined' ? globalThis : window);
