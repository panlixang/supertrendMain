export const factors = {
  短线支撑: [-2.984790899427955, -2.168101958494936],
  第二支撑: [-6.288012139605464, -5.271976713416245],
  短线压力: [1.4185057775425627, 2.333289084004377],
  第二压力: [4.6234670947672925, 6.034787173777804],
};

// 2026 年 7 月前含线样本的中位数，按从低到高的价格顺序排列。
const offsets = {
  短线支撑: [-0.24467700642326393, 0.39060577268788105],
  第二支撑: [0, 1.3680013894711447],
  短线压力: [-0.7819492267628858, 0.004414229505919517],
  第二压力: [-0.5219916609187878, 1.0149099623553084],
};

export const models = {
  波幅: '原波幅',
  乖离250: 'MA250 背驰修正',
  控盘选档: '控盘线选档',
  线与长乖离: '区间内控盘线 + MA250',
  波幅距离选档: '控盘线 · 波幅距离',
  百分比选档: '控盘线 · 百分比',
  线在区内: '区间内控盘线',
  乖离30: 'MA30 背驰修正',
  均线250: 'MA250 均线',
  箱体: '箱体边界',
  多触箱沿: '多次触碰箱沿',
  前摆点: '前摆点',
  颈线: '双顶双底颈线',
  等幅: '箱体等幅投射',
  结构与乖离: '结构与乖离中位数',
  综合: '控盘优先 + 结构与乖离',
};

const gapMedian = {
  短线支撑: [0.026169420101644747, 2.5062904929025174],
  第二支撑: [0.07498331465148217, 8.191904748772288],
  短线压力: [0.03934957011738649, 2.637220470768871],
  第二压力: [0.10413318133882565, 5.285255910357838],
};

const average = values => values.reduce((a, b) => a + b, 0) / values.length;
const ascending = (a, b) => a - b;
const extreme = (bars, side) => side > 0
  ? Math.max(...bars.map(b => b.high)) : Math.min(...bars.map(b => b.low));

export function indicators(bars) {
  const ranges = [];
  const sums = { 30: 0, 250: 0 };
  return bars.map((bar, i) => {
    const prev = bars[i - 1]?.close ?? bar.close;
    ranges.push(Math.max(prev, bar.high) - Math.min(prev, bar.low));
    const v = average(ranges.slice(-14));
    const result = { ...bar, v };
    for (const n of [30, 250]) {
      sums[n] += bar.close - (bars[i - n]?.close ?? 0);
      if (i + 1 < n) continue;
      const ma = sums[n] / n;
      result['ma' + n] = ma;
      result['z' + n] = v ? (bar.close - ma) / v : 0;
    }
    return result;
  });
}

function turningPoints(history) {
  const turns = [];
  for (let i = 2; i < history.length - 2; i++) {
    for (const side of [1, -1]) {
      const price = side > 0 ? history[i].high : history[i].low;
      if (price === extreme(history.slice(i - 2, i + 3), side)) turns.push({ i, side, price });
    }
  }
  return turns;
}

function neckline(history, turns, side, p, v) {
  let last = null;
  for (const direction of [-1, 1]) {
    const same = turns.filter(t => t.side === direction);
    for (let i = 1; i < same.length; i++) {
      const a = same[i - 1], b = same[i];
      if (b.i - a.i < 3 || Math.abs(a.price - b.price) > v) continue;
      const price = extreme(history.slice(a.i + 1, b.i), -direction);
      if ((price - p) * side <= 0 || Math.min(Math.abs(a.price - price), Math.abs(b.price - price)) < v) continue;
      if (!last || b.i > last.i || (b.i === last.i && price > last.price)) last = { i: b.i, price };
    }
  }
  return last?.price;
}

function anchors(history, turns, side, second, p) {
  const { v, ma250 } = history.at(-1);
  const windowSize = second ? 90 : 30;
  const box = history.slice(-windowSize);
  const edge = extreme(box, side);
  const touches = turns.filter(t => t.side === side && t.i >= 250 - windowSize && Math.abs(t.price - edge) <= 0.5 * v);
  const result = {
    均线250: ma250,
    箱体: edge,
    前摆点: turns.findLast(t => (t.price - p) * side > 0)?.price,
    颈线: neckline(history.slice(-250), turns, side, p, v),
    等幅: 2 * edge - extreme(box, -side),
  };
  if (touches.length && touches.at(-1).i - touches[0].i >= 3) result.多触箱沿 = edge;
  // 当前已收盘的一根提供 MA 和 V，历史分布只用更早的 250 根。
  for (const n of [30, 250]) {
    const z = history.slice(-251, -1).map(b => side * b['z' + n]).sort(ascending);
    result['乖离' + n] = history.at(-1)['ma' + n] + side * v * z[second ? 237 : 224];
  }
  return result;
}

function control(day, name, side, model, low, high) {
  const { base, volatility: v, time } = day;
  const lines = [75180, 94150];
  if (time > Date.parse('2026-06-17T17:03:10+08:00') / 1000) lines.push(63060);
  const line = lines.filter(x => (x - base) * side > 0)
    .sort((a, b) => Math.abs(a - base) - Math.abs(b - base))[0];
  const margin = ['线在区内', '线与长乖离'].includes(model) ? 0 : v;
  if (!line || line < low - margin || line > high + margin) return null;
  function distance(key) {
    const gap = Math.abs(line - base);
    if (model === '百分比选档') return Math.abs(gap / base - gapMedian[key][0]);
    if (model === '波幅距离选档') return Math.abs(gap / v - gapMedian[key][1]);
    return Math.abs(gap / v - Math.abs(average(factors[key])));
  }
  const suffix = name.slice(2);
  const short = '短线' + suffix, second = '第二' + suffix;
  if (name !== (distance(short) <= distance(second) ? short : second)) return null;
  const [a,b] = offsets[name].map(x => line + x * v);
  if (side > 0 ? a <= base : b >= base) return null;
  return [name, a, b, '控盘线', line];
}

export function project(day, model) {
  const { base, volatility: v, zones, references } = day;
  if (model === '波幅' || !references || !v) return day;
  const adjusted = zones.map(zone => {
    const [name, low, high] = zone;
    const side = name.endsWith('压力') ? 1 : -1;
    const center = (low + high) / 2;
    if (['控盘选档','百分比选档','波幅距离选档','线在区内','线与长乖离','综合'].includes(model)) {
      const match = control(day, name, side, model, low, high);
      if (match) return match;
    }
    function movement(key) {
      const anchor = references[name][key];
      if (!Number.isFinite(anchor) || (anchor - base) * side <= 0 || Math.abs(anchor - center) > 2 * v) return 0;
      return (anchor - center) / 2;
    }
    const key = model === '线与长乖离' ? '乖离250' : model;
    if (key === '综合' || key === '结构与乖离') {
      const shifts = ['乖离30','乖离250','箱体','前摆点'].map(movement).sort(ascending);
      const delta = (shifts[1] + shifts[2]) / 2;
      return delta ? [name, low + delta, high + delta, '结构与乖离'] : zone;
    }
    const delta = movement(key);
    return delta ? [name, low + delta, high + delta, models[key], references[name][key]] : zone;
  });
  return { ...day, zones: adjusted };
}

export function estimateAt(series, i, time, base) {
  const { v: volatility } = series[i - 1];
  const zones = Object.entries(factors).map(([name, [low, high]]) => [
    name, base + low * volatility, base + high * volatility,
  ]);
  const day = { time, base, volatility, zones };
  if (i >= 500) {
    const history = series.slice(i - 500, i);
    const turns = turningPoints(history.slice(-250));
    day.references = {};
    for (const [name] of zones) {
      day.references[name] = anchors(history, turns, name.endsWith('压力') ? 1 : -1, name.startsWith('第二'), base);
    }
  }
  return day;
}
