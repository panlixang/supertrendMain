import { estimateAt, indicators } from './models.js';

export const HOUR = 3600;
export const DAY = 24 * HOUR;
export const BJ = 8 * HOUR;
export const dateOf = time => new Date((time + BJ) * 1000).toISOString().slice(0, 10);
export const startOfDay = time => Math.floor((time + BJ) / DAY) * DAY - BJ;
export const clock = time => new Date((time + BJ) * 1000).toISOString().slice(11, 16);
export const price = value => value.toLocaleString('en-US', { maximumFractionDigits: 2 });

export function fourHours(hours) {
  const bars = [];
  for (const bar of hours) {
    const time = Math.floor(bar.time / (4 * HOUR)) * 4 * HOUR;
    const last = bars.at(-1);
    if (last?.time !== time) {
      bars.push({ ...bar, time });
    } else {
      last.high = Math.max(bar.high, last.high);
      last.low = Math.min(bar.low, last.low);
      last.close = bar.close;
    }
  }
  return bars;
}

export const schedule = [
  { hour: 0, label: '初始' },
  { hour: 8, label: '日线收盘' },
  { hour: 12, label: '结构修正' },
  { hour: 15, label: '下午预估' },
  { hour: 16, label: '主要参考' },
  { hour: 20, label: '晚间复核' },
];

// 小时线的时间戳是开盘时间。仅在新小时出现后使用前一小时的收盘价。
// 日线按 UTC 收盘，周线取周日收盘。仅在下一周期开始后使用该收盘价。
export function longAverages(hours, daily, { allowPartial = false } = {}) {
  const result = new Map();
  if (!daily) return result;
  const { start, closes } = daily;
  const first = Math.floor(hours[0].time / DAY) * DAY;
  if (start + closes.length * DAY !== first) return result;
  const prices = closes.concat(hours.filter(b => b.time % DAY === 23 * HOUR).map(b => b.close));
  const weeks = [];
  const mean = (a, n, end = a.length) => a.slice(end - n, end).reduce((x,y) => x+y, 0) / n;
  for (let i = 0; i < prices.length; i++) {
    const time = start + (i + 1) * DAY;
    if ((time / DAY + 3) % 7 === 0) weeks.push(prices[i]);
    if (time < first || (!allowPartial && weeks.length < 250)) continue;
    const levels = {};
    if (i+1 >= 250) levels.日线MA250 = mean(prices, 250, i + 1);
    if (weeks.length >= 30) levels.周线MA30 = mean(weeks, 30);
    if (weeks.length >= 250) levels.周线MA250 = mean(weeks, 250);
    result.set(time, levels);
  }
  return result;
}

export function estimates(hours, prior = [], daily) {
  const averages = longAverages(hours, daily);
  const origin = Math.ceil(hours[0].time / (4 * HOUR)) * 4 * HOUR;
  const bars = fourHours(hours.filter(bar => bar.time >= origin));
  const previous = prior.filter(bar => bar.time < origin);
  const contiguous = previous.at(-1)?.time === origin - 4 * HOUR;
  const series = indicators(contiguous ? previous.concat(bars) : bars);
  const entries = [];
  const first = series[0].time;
  for (let j = 0; j < hours.length; j++) {
    const time = hours[j].time;
    const day = startOfDay(time);
    const slot = schedule.findIndex(item => day + item.hour * HOUR === time);
    if (slot < 0 || time < origin) continue;
    // 15:00 仍使用 12:00 之前收完的四小时线，16:00 才能计入 12–16 点。
    const count = Math.floor((time - first) / (4 * HOUR));
    if (count < 15) continue;
    const base = j === 0 ? series[count - 1].close : hours[j - 1].close;
    const entry = estimateAt(series, count, time, base);
    if (entry.levels) Object.assign(entry.levels, averages.get(Math.floor(time / DAY) * DAY));
    const nextHour = schedule[slot + 1]?.hour ?? 24;
    entries.push({ ...entry, label: schedule[slot].label, until: day + nextHour * HOUR });
  }
  return entries;
}

async function candles(interval, signal, end) {
  const query = new URLSearchParams({ symbol: 'BTCUSDT', interval });
  if (end) query.set('end', String(end));
  const response = await fetch('/api/structure/candles?' + query, { signal });
  if (!response.ok) throw new Error('行情服务不可用');
  const bars = await response.json();
  const step = interval === '1h' ? HOUR : interval === '1d' ? DAY : 4 * HOUR;
  if (!Array.isArray(bars) || bars.length < 96 || bars.some((bar, index) =>
    !Number.isInteger(bar.time) || bar.time % step !== 0 ||
    (index && bar.time - bars[index - 1].time !== step) ||
    ![bar.open, bar.high, bar.low, bar.close].every(n => Number.isFinite(n) && n > 0)
  )) throw new Error('行情不完整');
  return bars;
}

async function dailyHistory(first, signal, cached) {
  if (cached && cached.start + cached.closes.length * DAY === first) return cached;
  let start = first;
  let closes = [];
  for (let page = 0; page < 4; page++) {
    const bars = await candles('1d', signal, start * 1000 - 1);
    if (bars.at(-1).time !== start - DAY) throw new Error('日线不连续');
    start = bars[0].time;
    closes = bars.map(b => b.close).concat(closes);
  }
  return { start, closes };
}

export async function loadLive(signal, cached = [], needsDaily = false, cachedDaily) {
  const hours = await candles('1h', signal);
  const origin = Math.ceil(hours[0].time / (4 * HOUR)) * 4 * HOUR;
  let prior = cached;
  if (prior.length < 500 || prior.at(-1).time !== origin - 4 * HOUR) {
    try {
      prior = await candles('4h', signal, origin * 1000 - 1);
    } catch (error) {
      if (signal.aborted) throw error;
      prior = [];
    }
  }
  const daily = needsDaily ? await dailyHistory(Math.floor(hours[0].time / DAY) * DAY,
    AbortSignal.any([signal, AbortSignal.timeout(10000)]), cachedDaily)
    .catch(() => undefined) : undefined;
  signal.throwIfAborted();
  return { hours, prior, daily, entries: estimates(hours, prior, daily) };
}
