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
  短线基准: '短线基准（实验）',
  市场状态: '短线按市场状态（实验）',
  日线支撑: '第二支撑 · 日线箱体（实验）',
  趋势支撑: '第二支撑 · 同趋势沿用（实验）',
  乖离250: 'MA250 背驰修正',
  控盘选档: '控盘线选档',
  线与长乖离: '区间内控盘线 + MA250',
  分档: '第二档均线修正（实验）',
  长周期: '第二档日周线修正（实验）',
  原价反推: '原价反推第二压力（实验）',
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

function controlLines(time) {
  const lines = [75180, 94150];
  if (time > Date.parse('2026-06-17T17:03:10+08:00') / 1000) lines.push(63060);
  return lines;
}

function structureLevels(history, time) {
  const last = history.at(-1);
  const levels = { '4小时MA30': last.ma30, '4小时MA250': last.ma250 };
  const closes = history.filter(b => b.time % 86400 === 72000);
  levels['日线MA30'] = average(closes.slice(-30).map(b => b.close));
  for (const n of [7, 30, 60]) {
    const box = history.slice(-6 * n);
    levels[n + '日上沿'] = extreme(box, 1);
    levels[n + '日下沿'] = extreme(box, -1);
  }
  // 币安周线从 UTC 周一开始，只取上一完整周。
  const monday = (Math.floor((time / 86400 + 3) / 7) * 7 - 3) * 86400;
  const week = history.filter(b => b.time >= monday - 604800 && b.time < monday);
  levels['上周高'] = extreme(week, 1);
  levels['上周低'] = extreme(week, -1);
  for (const line of controlLines(time)) levels['控盘线' + line] = line;
  return levels;
}

function control(day, name, side, model, low, high) {
  const { base, volatility: v, time } = day;
  const lines = controlLines(time);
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

export const families = {
  箱体: ['箱体','7日下沿','7日上沿','30日下沿','30日上沿','60日下沿','60日上沿','上周高','上周低'],
  控盘: ['控盘线75180','控盘线94150','控盘线63060'],
  均线: ['日线MA30','4小时MA250','4小时MA30','乖离250','乖离30'],
};
families.全部 = Object.values(families).flat();
families.长周期 = ['日线MA250', '周线MA30', '周线MA250'];
families.扩展 = families.均线.concat(families.长周期);

// 参数由 analyze.mjs 在 2026-07-01 以前的样本上选择。
export const secondRules = {
  第二支撑: ['均线', 2, 1],
  第二压力: ['均线', 2, 0.5],
};
export const longRules = { ...secondRules, 第二支撑: ['扩展', 2, 1] };

export function adjustSecond(day, zone, first, [family, limit, weight]) {
  const [name, low, high] = zone;
  const side = name.endsWith('压力') ? 1 : -1;
  const edge = first[side > 0 ? 2 : 1];
  const center = (low + high) / 2;
  const refs = { ...day.levels, ...day.references[name] };
  let nearest;
  for (const key of families[family]) {
    const value = refs[key];
    if (!Number.isFinite(value) || (value - edge) * side <= (high - low) / 2) continue;
    const distance = Math.abs(value - center);
    if (distance <= limit * day.volatility && (!nearest || distance < nearest.distance)) {
      nearest = { key, value, distance };
    }
  }
  if (!nearest || !weight) return zone;
  const delta = (nearest.value - center) * weight;
  return [name, low + delta, high + delta, nearest.key, nearest.value];
}

// 用发文前最近一次估算的基准价对齐历史报价，绝不使用本次估算之后的文章。
export function quoteHistory(reports, days) {
  return reports.map(report => ({
    ...report, base: days.findLast(d => d.time <= report.time)?.base,
  }));
}

export const pressureRule = [2, 10, 1, 0.75];

export function pointZone(day, zones, name, reports, [maxDays, maxGap, weight, shift]) {
  const zone = zones.find(z => z[0] === name);
  const report = reports.findLast(r => r.time < day.time && r.zones.some(z => z[0] === name));
  if (!Number.isFinite(report?.base) || day.time - report.time > maxDays * 86400) return zone;
  const [, prevLow, prevHigh] = report.zones.find(z => z[0] === name);
  const delta = (day.base - report.base) * shift;
  const low = prevLow + delta, high = prevHigh + delta;
  const [, a, b] = zone;
  const first = zones.find(z => z[0] === '短线' + name.slice(2));
  if (name.endsWith('压力') ? low <= first[2] : high >= first[1]) return zone;
  if (Math.abs(low + high - a - b) > 2 * maxGap * day.volatility) return zone;
  return [name, a + (low - a) * weight, b + (high - b) * weight, '原价中心', (prevLow + prevHigh) / 2, report.time];
}

// 前 107 条短线支撑相对发文前基准价的上下沿偏移中位数。
export const supportOffsets = [-0.038135497926259504, -0.02749145244048227];

// 2024–2025 年 176 个第二支撑中心距当时基准价的第 90 百分位。
export const supportLimit = 0.09964630121668483;

export function dailyBox(history, time, days = 7) {
  const size = days * 6;
  const midnight = Math.floor(time / 86400) * 86400;
  const end = history.findLastIndex(b => b.time < midnight) + 1;
  if (end < size) return null;
  const windowAt = i => history.slice(i - size, i);
  const box = windowAt(end);
  if (box.some((b, j) => b.time !== midnight - (size - j) * 14400)) return null;
  const low = extreme(box, -1), high = extreme(box, 1);
  const closes = [box.at(-1).close];
  let since = midnight;
  for (let i = end - 6; i >= size; i -= 6) {
    const prior = windowAt(i);
    if (prior.slice(0, 6).some((b, j) => b.time !== since - (size + 6 - j) * 14400)) break;
    if (extreme(prior, -1) !== low || extreme(prior, 1) !== high) break;
    since -= 86400;
    closes.unshift(prior.at(-1).close);
  }
  return { low, high, since, closes };
}

// 只供核对，不移动模型报价。按北京时间 08:00 切分完整日线。
export function completedDays(history, time) {
  const end = Math.floor(time / 86400) * 86400;
  const bars = history.filter(b => b.time < end).slice(-420);
  if (bars.length !== 420 || bars.some((b,i) => b.time !== end - (420-i)*14400)) return null;
  const days = [];
  for (let i=0; i<bars.length; i+=6) {
    const group = bars.slice(i,i+6);
    days.push({ time: group[0].time, high: extreme(group,1), low: extreme(group,-1), close: group[5].close });
  }
  return days;
}

export function supportLevels(history, time, days = completedDays(history, time)) {
  if (!days) return null;
  const end = Math.floor(time / 86400) * 86400;
  const levels = [];
  for (let i=0; i<=days.length; i++) {
    const time = days[i]?.time ?? end;
    if (i>=7 && (time/86400+3)%7===0) {
      const price = extreme(days.slice(i-7,i),-1);
      if (days.slice(i).every(b=>b.close>=price)) levels.push({name:'周低', price, time:days[i-7].time});
    }
    if (i<2 || i+2>=days.length) continue;
    const {low, high} = days[i];
    const window = days.slice(i-2,i+3);
    const after = days.slice(i+1);
    if (low===extreme(window,-1) && after.every(b=>b.close>=low)) {
      levels.push({name:'日线前低', price:low, time});
    }
    if (high!==extreme(window,1)) continue;
    const j = after.findIndex(b=>b.close>high);
    if (j<0 || after.slice(j+1).some(b=>b.close<high)) continue;
    const retest = after.slice(j+1).some(b=>b.low<=high);
    levels.push({name:'突破位', price:high, time:after[j].time, retest});
  }
  return levels;
}

export const supportAverages = ['日线MA30', '日线MA250', '周线MA30'];

// 只看当前估算时段已知的均线与价位。每组取均线和结构价的中点。
export function supportPairs(day, levels, zone, first, names = supportAverages) {
  const [, low, high] = zone;
  const center = (low + high) / 2;
  const pairs = [];
  for (const name of names) {
    const ma = day.levels?.[name];
    if (!Number.isFinite(ma) || ma >= first) continue;
    for (const level of levels) {
      const gap = Math.abs(ma - level.price);
      const price = (ma + level.price) / 2;
      if (level.price >= first || gap > day.base * .005 ||
          Math.abs(price - center) > day.base * .025 || price + (high-low)/2 >= first) continue;
      pairs.push({name, ma, level, price, gap});
    }
  }
  return pairs.sort((a,b) => Math.abs(a.price-center) - Math.abs(b.price-center) || a.gap-b.gap);
}

function dailySupport(day, reports, byTrend = false) {
  const previous = project(day, '市场状态', reports);
  const first = previous.zones.find(z => z[0] === '短线支撑');
  const [, low, high] = previous.zones.find(z => z[0] === '第二支撑');
  const half = (high - low) / 2;
  const box = day.dailyBox;
  const since = byTrend ? day.time - 7 * 86400 : box?.since;
  const report = reports.findLast(p => p.time < day.time && p.time >= since &&
    p.zones.some(z => z[0] === '第二支撑'));
  const ref = report?.zones.find(z => z[0] === '第二支撑');
  const center = ref && (ref[1] + ref[2]) / 2;
  let replacement;
  const state = byTrend && report && day.recentStates?.findLast(s => s.time <= report.time);
  const intact = ref && (byTrend
    ? state && state.time === Math.floor(report.time/14400)*14400 && state.regime === day.regime &&
      day.recentStates.every(s => s.time <= report.time || s.time % 86400 !== 0 || s.close >= ref[1])
    : box.closes.every((close, i) => box.since + i * 86400 <= report.time || close >= ref[1]));
  if (intact && center + half < first[1]) {
    replacement = ['第二支撑', center - half, center + half,
      byTrend ? '前后状态相同 · 原文中心' : '箱体未变 · 原文中心', center, report.time];
  } else {
    const floor = day.base * (1 - supportLimit);
    if (floor > (low + high) / 2 && floor + half < first[1]) {
      replacement = ['第二支撑', floor - half, floor + half, '历史距离上限 · 中心', floor];
    }
  }
  if (!replacement) return previous;
  return { ...previous, zones: previous.zones.map(z => z[0] === '第二支撑' ? replacement : z) };
}

// 2024–2025 发文前最近时段，先支撑后压力。由老唐点位研究/复算.mjs 校验。
export const regimeBands = {
  上涨: [[-0.2780204325950746, -0.1802915728388597], [0.16637938263291835, 0.27824379223418966]],
  下跌: [[-0.2889621345932015, -0.1909463492513183], [0.1518327932746609, 0.231247959554912]],
  震荡: [[-0.26722870209022725, -0.1745093607102952], [0.13097209412484304, 0.2196574413794502]],
  转换: [[-0.2650997008769941, -0.1634949396125966], [0.1610616500626073, 0.24721855109142873]],
};

export function marketState(last, prior) {
  const change = last.ma30 - prior.ma30;
  if (Math.abs(change) < 0.5 * last.v) return '震荡';
  if (change > 0 && last.close > last.ma30) return '上涨';
  if (change < 0 && last.close < last.ma30) return '下跌';
  return '转换';
}

export function project(day, model, reports = []) {
  const { base, volatility: v, zones, references } = day;
  if (model === '波幅' || !references || !v) return day;
  if (model === '日线支撑') return dailySupport(day, reports);
  if (model === '趋势支撑') return dailySupport(day, reports, true);
  if (model === '市场状态') {
    const baseline = project(day, '短线基准', reports);
    const bands = regimeBands[day.regime];
    if (!bands || day.time % 86400 === 0) return baseline;
    const scale = Math.sqrt(base * v);
    const adjusted = baseline.zones.map(zone => {
      const [name] = zone;
      if (!name.startsWith('短线')) return zone;
      const support = name === '短线支撑';
      const [low, high] = bands[support ? 0 : 1].map(x => base + x * scale);
      const second = baseline.zones.find(z => z[0] === '第二' + name.slice(2));
      if (support ? low <= second[2] : high >= second[1]) return zone;
      return [name, low, high, day.regime + ' · 状态修正'];
    });
    return { ...baseline, zones: adjusted };
  }
  if (model === '短线基准') {
    const previous = project(day, '原价反推', reports);
    // UTC 零点即北京时间 08:00。其余时段保留原短线规则。
    if (day.time % 86400 !== 0) return previous;
    const [low, high] = supportOffsets.map(x => base + x * base);
    if (low <= previous.zones.find(z => z[0] === '第二支撑')[2]) return previous;
    return { ...previous, zones: previous.zones.map(z => z[0] === '短线支撑'
      ? [z[0], low, high, '历史支撑偏移中位数'] : z) };
  }
  if (model === '原价反推') {
    const baseline = project(day, '长周期');
    const pressure = pointZone(day, baseline.zones, '第二压力', reports, pressureRule);
    return { ...baseline, zones: baseline.zones.map(z => z[0] === '第二压力' ? pressure : z) };
  }
  if (model === '分档' || model === '长周期') {
    const rules = model === '长周期' ? longRules : secondRules;
    const previous = project(day, '线与长乖离');
    return { ...day, zones: zones.map(zone => {
      const name = zone[0];
      if (!secondRules[name]) return previous.zones.find(z => z[0] === name);
      const first = previous.zones.find(z => z[0] === '短线' + name.slice(2));
      return adjustSecond(day, zone, first, rules[name]);
    }) };
  }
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
    day.regime = marketState(history.at(-1), history.at(-7));
    // 每条记录按 4 小时线收盘时间索引，包含七天前所在时段。
    const recent = history.slice(-49);
    if (recent.every((b,j)=>b.time === (Math.floor(time/14400)-49+j)*14400)) {
      day.recentStates = recent.slice(6).map((b,j)=>({
        time:b.time+14400, close:b.close, regime:marketState(b,recent[j]),
      }));
    }
    day.dailyBox = dailyBox(history, time);
    day.levels = structureLevels(history, time);
    const turns = turningPoints(history.slice(-250));
    day.references = {};
    for (const [name] of zones) {
      day.references[name] = anchors(history, turns, name.endsWith('压力') ? 1 : -1, name.startsWith('第二'), base);
    }
  }
  return day;
}
