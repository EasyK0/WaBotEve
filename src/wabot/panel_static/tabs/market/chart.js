import { dateLang, el, hm, isk, svgEl } from '/core/dom.js';
import { units } from '/core/figures.js';
export { priceChart };

// Price chart of the opened item --------------------------------------------------

const RANGE_DAYS = {'1D': 1, '1W': 7, '1M': 30, '3M': 90, '6M': 180, '1Y': 365};
const DAY_MS = 86400000;

// What the chart draws, oldest first. 1D and 1W: the recorded best prices {t, buy, sell}. Longer:
// EVE's daily figures {t, v, lo, hi, units}, from half a year on one bar per week.
function chartPoints(data, range) {
  if (RANGE_DAYS[range] <= 7) {
    const prices = data.prices.map(([at, buy, sell]) => ({t: at * 1000, buy, sell}));
    return prices.length ? prices.filter(p => p.t >= prices.at(-1).t - RANGE_DAYS[range] * DAY_MS) : [];
  }
  const days = data.history.map(([day, v, lo, hi, units]) => ({t: Date.parse(day), v, lo, hi, units}));
  if (!days.length) return [];
  const end = days.at(-1).t, recent = days.filter(d => d.t > end - RANGE_DAYS[range] * DAY_MS);
  return RANGE_DAYS[range] < 180 ? recent : weekBars(recent, end);
}
function weekBars(days, end) {
  const weeks = new Map();
  for (const d of days) {
    const start = end - (Math.floor((end - d.t) / DAY_MS / 7) * 7 + 6) * DAY_MS;
    weeks.set(start, [...(weeks.get(start) || []), d]);
  }
  return [...weeks].map(([t, week]) => {
    const sold = week.reduce((sum, d) => sum + d.units, 0);
    const v = sold ? week.reduce((sum, d) => sum + d.v * d.units, 0) / sold : week[0].v;
    return {t, v, lo: Math.min(...week.map(d => d.lo)), hi: Math.max(...week.map(d => d.hi)), units: sold};
  });
}

function ticks(lo, hi, count) {
  const raw = (hi - lo) / count, power = 10 ** Math.floor(Math.log10(raw)), out = [];
  const step = [1, 2, 2.5, 5, 10].map(m => m * power).find(s => s >= raw);
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return out;
}

// Prices are recorded every half hour: a longer way between two means nothing was recorded,
// null that nobody sold (or bought) then.
const GAP_MS = 75 * 60000;
function linePath(points, side, x, y) {
  let path = '', last = null;
  for (const p of points) {
    if (p[side] === null) { last = null; continue; }
    path += (last !== null && p.t - last <= GAP_MS ? 'L' : 'M') + x(p.t).toFixed(1) + ' ' + y(p[side]).toFixed(1);
    last = p.t;
  }
  return path;
}

let view = null, widthWatcher = null;
// From the lowest to the highest price. An alert line close to them fits in; a far one must not
// flatten the chart.
function priceScale(values, lines) {
  let lo = Math.min(...values), hi = Math.max(...values);
  const reach = (hi - lo || hi * .02 || 1) / 2, near = lines.map(l => l.price).filter(p => p > lo - reach && p < hi + reach);
  lo = Math.min(lo, ...near); hi = Math.max(hi, ...near);
  const pad = (hi - lo || hi * .02 || 1) * .07;
  return [Math.max(0, lo - pad), hi + pad];
}

// Draws into `host` and again whenever its width changes, also when a hidden one appears.
// `lines`: the alerts {price, on}; `pick`: called with the price where the chart is clicked.
function priceChart(host, data, range, {lines, pick} = {lines: []}) {
  view = {host, range, lines, pick, points: chartPoints(data, range), width: 0};
  if (!widthWatcher) {
    widthWatcher = new ResizeObserver(() => { if (view.host.clientWidth !== view.width) drawChart(); });
    widthWatcher.observe(host);
  }
  drawChart();
}

function drawChart() {
  const {host, range, points, lines, pick} = view, live = RANGE_DAYS[range] <= 7;
  const W = view.width = host.clientWidth;
  if (!W) return;
  if (points.length < 2) {
    host.onpointermove = host.onpointerdown = host.onkeydown = host.onfocus = host.onclick = null;
    host.replaceChildren(el('p', {class: 'empty', text: live
      ? 'Nothing to draw yet. The server saves the prices every 30 minutes, so this chart fills up by itself.'
      : 'No trades in this period.'}));
    return;
  }
  const small = W < 480, left = 4, right = 62, top = 10, PW = W - left - right, PH = small ? 220 : 360, H = PH + 24;
  // One silly trade must not flatten the rest: the bars' ends count without the outermost 4%.
  const sorted = values => values.sort((a, b) => a - b), cut = share => Math.round((points.length - 1) * share);
  const values = live ? points.flatMap(p => [p.buy, p.sell]).filter(v => v !== null)
    : [...points.map(p => p.v), sorted(points.map(p => p.lo))[cut(.04)], sorted(points.map(p => p.hi))[cut(.96)]];
  const [lo, hi] = priceScale(values, lines);
  const first = points[0].t, span = points.at(-1).t - first, step = live ? 0 : (RANGE_DAYS[range] < 180 ? 1 : 7) * DAY_MS;
  const slot = live ? 0 : PW / (span / step + 1);
  const x = t => left + slot / 2 + (t - first) / span * (PW - slot), y = v => top + (hi - v) / (hi - lo) * (PH - top);

  const svg = svgEl('svg', {height: H, viewBox: `0 0 ${W} ${H}`, translate: 'no'},
    svgEl('clipPath', {id: 'chartClip'}, svgEl('rect', {x: 0, y: 0, width: left + PW, height: PH})));
  const word = (px, py, text, anchor) => svg.append(svgEl('text', {x: px, y: py, 'text-anchor': anchor, text}));
  const day = (t, year) => new Date(t).toLocaleDateString(dateLang(), {day: 'numeric', month: 'short', timeZone: 'UTC', ...(year ? {year: 'numeric'} : {})});
  for (const v of ticks(lo, hi, small ? 4 : 6)) {
    svg.append(svgEl('line', {class: 'gridline', x1: left, x2: left + PW, y1: y(v), y2: y(v)}));
    word(left + PW + 8, y(v) + 4, isk(v), 'start');
  }
  const marks = small ? 3 : 6;
  for (let n = 0; n < marks; n++) {
    const t = first + span * n / (marks - 1);
    word(x(t), H - 6, range === '1D' ? hm(t / 1000) : day(t), n === 0 ? 'start' : n === marks - 1 ? 'end' : 'middle');
  }
  const plot = svgEl('g', {'clip-path': 'url(#chartClip)'});
  if (live) {
    for (const [side, colour] of [['sell', 'var(--danger)'], ['buy', 'var(--ok)']]) {
      plot.append(svgEl('path', {d: linePath(points, side, x, y), fill: 'none', stroke: colour, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round'}));
    }
  } else {
    const width = Math.max(1, Math.min(14, slot - 2)), most = Math.max(1, ...points.map(p => p.units));
    for (const p of points) {
      const height = p.units / most * PH * .28;
      plot.append(svgEl('rect', {class: 'volume', x: x(p.t) - width / 2, y: PH - height, width, height}));
    }
    const tick = Math.max(2, width * .8);
    points.forEach((p, n) => {
      const colour = !n || p.v >= points[n - 1].v ? 'var(--ok)' : 'var(--danger)';
      plot.append(svgEl('line', {x1: x(p.t), x2: x(p.t), y1: y(p.hi), y2: y(p.lo), stroke: colour, 'stroke-width': Math.max(1, tick / 3)}),
        svgEl('line', {x1: x(p.t) - tick / 2, x2: x(p.t) + tick / 2, y1: y(p.v), y2: y(p.v), stroke: colour, 'stroke-width': 2}));
    });
  }
  const cross = svgEl('line', {y1: top, y2: PH, stroke: 'var(--muted)', visibility: 'hidden'});
  svg.append(plot, cross);
  for (const {price, on} of lines) {
    // Out of the chart: the label waits at the edge with an arrow to where the price is.
    const label = (price > hi ? '↑ ' : price < lo ? '↓ ' : '') + isk(price), width = label.length * 7 + 8;
    const at = Math.max(top, Math.min(PH - 9, y(price)));
    const mark = svgEl('g', {class: 'alertline' + (on ? '' : ' rang')});
    if (price <= hi && price >= lo) mark.append(svgEl('line', {x1: left, x2: left + PW, y1: at, y2: at}));
    mark.append(svgEl('rect', {x: W - width, y: at - 9, width, height: 18, rx: 4}), svgEl('text', {x: W - width / 2, y: at + 4, 'text-anchor': 'middle', text: label}));
    svg.append(mark);
  }
  const tip = el('div', {class: 'charttip hidden', 'aria-live': 'polite'});
  host.replaceChildren(svg, tip);

  let at = points.length - 1;
  const show = n => {
    at = Math.max(0, Math.min(points.length - 1, n));
    const p = points[at], px = x(p.t);
    cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible');
    const rows = live
      ? [['Best sell', isk(p.sell)], ['Best buy', isk(p.buy)], ['Spread', p.buy && p.sell ? ((p.sell / p.buy - 1) * 100).toFixed(1) + '%' : '–']]
      : [['Average', isk(p.v)], ['High', isk(p.hi)], ['Low', isk(p.lo)], ['Units', units(p.units)]];
    const date = day(p.t, true) + (live ? ' ' + hm(p.t / 1000) : '');
    tip.replaceChildren(el('div', {class: 'muted', text: step > DAY_MS ? 'Week from ' + date : date}),
      el('dl', {}, ...rows.flatMap(([name, value]) => [el('dt', {text: name}), el('dd', {text: value})])));
    tip.classList.remove('hidden');
    const width = tip.offsetWidth;
    tip.style.left = (px + width + 18 > left + PW ? Math.max(0, px - width - 12) : px + 12) + 'px';
  };
  const hide = () => { tip.classList.add('hidden'); cross.setAttribute('visibility', 'hidden'); };
  host.onpointermove = host.onpointerdown = e => {
    const px = e.clientX - host.getBoundingClientRect().left;
    let near = 0;
    points.forEach((p, n) => { if (Math.abs(x(p.t) - px) < Math.abs(x(points[near].t) - px)) near = n; });
    show(near);
  };
  host.onpointerleave = host.onblur = hide;
  host.classList.toggle('picking', !!pick);
  // EVE takes prices with four digits that count, like 1,234,000.
  host.onclick = pick && (e => {
    const py = Math.max(top, Math.min(PH, e.clientY - host.getBoundingClientRect().top));
    pick(Number((hi - (py - top) / (PH - top) * (hi - lo)).toPrecision(4)));
  });
  host.onfocus = () => { if (host.matches(':focus-visible')) show(at); };
  host.onkeydown = e => {
    const move = {ArrowLeft: -1, ArrowRight: 1}[e.key];
    if (move) { e.preventDefault(); show(at + move); }
  };
}
