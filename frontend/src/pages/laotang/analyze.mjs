import assert from 'node:assert/strict';
import { readFileSync, writeFileSync } from 'node:fs';
import { estimates, dateOf, clock, startOfDay, HOUR } from './levels.js';
import { project, factors, adjustSecond, families, secondRules, longRules,
  pointZone, pressureRule, quoteHistory, supportOffsets } from './models.js';

const read = file => JSON.parse(readFileSync(new URL(file, import.meta.url), 'utf8'));
const bars = rows => rows.map(([time, open, high, low, close]) => ({ time, open, high, low, close }));
const archive = read('archive.json');
// daily.json 为币安现货 BTCUSDT 1d 从 2021-01-01 UTC 至小时存档开始前的连续收盘价。
const daily = read('daily.json');
assert.equal(daily.start + daily.closes.length * 86400, archive.hours[0][0]);
assert(daily.closes.every(x => Number.isFinite(x) && x > 0));
const days = estimates(bars(archive.hours), bars(read('warmup.json')), daily);
const quotes = quoteHistory(archive.reports, days);
const split = '2026-07-01';
const rows = archive.reports.flatMap(({ id, time, zones }) => {
  const day = days.findLast(d => d.time <= time);
  const morning = days.find(d => d.time === startOfDay(time) + 8 * HOUR);
  return zones.map(([name, low, high]) => ({ id, time, name, low, high, day, morning }));
});
const train = rows.filter(r => dateOf(r.time) < split);
const test = rows.filter(r => dateOf(r.time) >= split);
const median = xs => {
  const sorted = xs.slice().sort((a, b) => a - b);
  return (sorted[Math.floor((xs.length - 1) / 2)] + sorted[Math.floor(xs.length / 2)]) / 2;
};
function levels({ day, name }) {
  return { ...day.levels, ...day.references[name] };
}

function error({ low, high }, [, a, b]) {
  return 50 * (Math.abs(a / low - 1) + Math.abs(b / high - 1));
}
function find(day, name, model) {
  return project(day, model, quotes).zones.find(z => z[0] === name);
}
function fitPoints(name) {
  const samples = train.filter(r => r.name === name).map(r => ({
    r, zones: project(r.day, '长周期').zones,
  }));
  let best = Infinity, rule;
  for (const age of [1, 2, 3, 5, 7]) {
    for (const gap of [2, 4, 6, 10]) {
      for (const weight of [0, 0.25, 0.5, 0.75, 1]) {
        for (const shift of [0, 0.25, 0.5, 0.75, 1]) {
          const params = [age, gap, weight, shift];
          const errors = samples.map(({ r, zones }) =>
            error(r, pointZone(r.day, zones, name, quotes, params)));
          const score = median(errors) + errors.reduce((a,b) => a+b, 0) / errors.length;
          if (score < best) {
            best = score;
            rule = params;
          }
        }
      }
    }
  }
  return rule;
}
function fit(name) {
  const samples = train.filter(r => r.name === name).map(r => ({
    r, zone: find(r.day, name, '波幅'), first: find(r.day, '短线' + name.slice(2), '线与长乖离'),
  }));
  let best = Infinity, rule;
  for (const family of Object.keys(families)) {
    for (const limit of [1, 2, 3, 4]) {
      for (const weight of [0, 0.25, 0.5, 0.75, 1]) {
        const params = [family, limit, weight];
        const errors = samples.map(({ r, zone, first }) => error(r, adjustSecond(r.day, zone, first, params)));
        const score = median(errors) + errors.reduce((a,b) => a+b, 0) / errors.length;
        if (score < best) {
          best = score;
          rule = params;
        }
      }
    }
  }
  return rule;
}

assert.deepEqual([train.length, test.length], [335, 173]);
const supports = train.filter(r => r.name === '短线支撑');
assert.equal(supports.length, 107);
assert.deepEqual(['low', 'high'].map(key =>
  median(supports.map(r => (r[key] - r.day.base) / r.day.base))), supportOffsets);
const fitted = Object.fromEntries(Object.keys(longRules).map(name => [name, fitPoints(name)]));
assert.deepEqual(fitted.第二压力, pressureRule);
for (const name of Object.keys(longRules)) assert.deepEqual(fit(name), longRules[name]);
for (const r of rows) {
  assert(r.morning.time <= r.time && r.day.time <= r.time && r.day.references);
}
for (const day of days) {
  for (const key of families.长周期) assert(Number.isFinite(day.levels[key]));
  const old = project(day, '线与长乖离');
  const next = project(day, '长周期');
  const inferred = project(day, '原价反推', quotes);
  const short = project(day, '短线基准', quotes);
  for (const z of short.zones) {
    if (z[0] !== '短线支撑' || day.time % 86400 !== 0) {
      assert.deepEqual(z, inferred.zones.find(old => old[0] === z[0]));
    }
  }
  assert.deepEqual(inferred, project(day, '原价反推', quotes.filter(q => q.time < day.time)));
  for (const zone of inferred.zones) {
    if (zone[0] !== '第二压力') assert.deepEqual(zone, next.zones.find(z => z[0] === zone[0]));
    else {
      assert(zone[1] > inferred.zones.find(z => z[0] === '短线压力')[2] && zone[2] > zone[1]);
      if (zone[5]) assert(zone[5] < day.time && day.time - zone[5] <= 48 * HOUR);
    }
  }
  for (const [name, a, b] of next.zones) {
    assert(Number.isFinite(a) && a < b && Number.isFinite(b));
    if (secondRules[name]) {
      const first = next.zones.find(z => z[0] === '短线' + name.slice(2));
      assert(name.endsWith('压力') ? first[2] < a : first[1] > b);
    } else {
      assert.deepEqual(next.zones.find(z => z[0] === name), old.zones.find(z => z[0] === name));
    }
  }
}
const second = test.filter(r => secondRules[r.name]);
const first = test.filter(r => r.name.startsWith('短线'));
const round = n => Number(n.toFixed(4));
for (const slot of ['day', 'morning']) {
  for (const name of ['短线', '短线支撑', '短线压力']) {
    const sample = first.filter(r => r.name.startsWith(name));
    for (const model of ['波幅', '原价反推', '短线基准']) {
      const predictions = sample.map(r => find(r[slot], r.name, model));
      const errors = sample.map((r,i) => error(r, predictions[i]));
      const hits = sample.filter((r,i) => r.low <= predictions[i][2] && r.high >= predictions[i][1]);
      const edges = ['low','high'].map((key,j) =>
        round(median(sample.map((r,i) => 100 * Math.abs(predictions[i][j+1] / r[key] - 1)))));
      console.log(slot, name, model, '上下沿中位%', edges, '中位%', round(median(errors)),
        '平均%', round(errors.reduce((a,b) => a+b, 0)/sample.length), '重叠', hits.length, '/', sample.length);
    }
  }
  for (const name of ['合计', ...Object.keys(secondRules)]) {
    const sample = second.filter(r => name === '合计' || r.name === name);
    for (const model of ['波幅', '线与长乖离', '分档', '长周期', '双侧反推', '原价反推']) {
      const predicted = sample.map(r => model === '双侧反推'
        ? pointZone(r[slot], project(r[slot], '长周期').zones, r.name, quotes, fitted[r.name])
        : find(r[slot], r.name, model));
      const errors = sample.map((r,i) => error(r, predicted[i]));
      const overlaps = sample.filter((r,i) => r.low <= predicted[i][2] && r.high >= predicted[i][1]);
      console.log(slot, name, model, '中位%', round(median(errors)), '平均%',
        round(errors.reduce((a,b) => a+b, 0)/sample.length), '重叠', overlaps.length, '/', sample.length);
    }
  }
}

// 一行对应一个原始区间。保留所有可用参考价，便于调整“附近”的定义。
const keys = [...new Set(rows.flatMap(r => Object.keys(levels(r))))].filter(k => k !== '均线250');
const csv = [['样本','解盘链接','发文时间(北京)','估算时刻','类型','原文下沿','原文上沿','基准价','波幅',
  '旧模型下沿','旧模型上沿','实验下沿','实验上沿','修正依据','旧误差%','实验误差%','区间内指标','最近指标','距区间%',
  '日周线模型下沿','日周线模型上沿','日周线修正依据','日周线误差%',
  '反推下沿','反推上沿','反推误差%','引用原文','引用原价下沿','引用原价上沿','基准价变化',
  '08时短线基准价','08时短线下沿','08时短线上沿','08时短线依据','08时短线误差%','08时原模型误差%', ...keys]];
for (const r of rows) {
  const refs = levels(r);
  const old = find(r.day, r.name, '线与长乖离');
  const next = find(r.day, r.name, '分档');
  const long = find(r.day, r.name, '长周期');
  const inferred = find(r.day, r.name, '原价反推');
  const short = r.name.startsWith('短线') ? find(r.morning, r.name, '短线基准') : null;
  const quote = quotes.find(q => q.time === inferred[5]);
  const original = quote?.zones.find(z => z[0] === r.name);
  const distance = k => Math.max(0, r.low - refs[k], refs[k] - r.high);
  const sorted = keys.filter(k => Number.isFinite(refs[k])).sort((a,b) => distance(a)-distance(b));
  csv.push([dateOf(r.time) < split ? '拟合' : '验证', 'https://x.com/Xxoo3k5k/status/' + r.id,
    dateOf(r.time) + ' ' + clock(r.time), clock(r.day.time), r.name, r.low, r.high, r.day.base, round(r.day.volatility),
    round(old[1]), round(old[2]), round(next[1]), round(next[2]), next[3] ?? '原波幅',
    round(error(r, old)), round(error(r, next)), sorted.filter(k => !distance(k)).join('、'),
    sorted[0], round(200 * distance(sorted[0]) / (r.low + r.high)),
    round(long[1]), round(long[2]), long[3] ?? '原波幅', round(error(r, long)),
    round(inferred[1]), round(inferred[2]), round(error(r, inferred)),
    quote ? 'https://x.com/Xxoo3k5k/status/' + quote.id : '',
    original?.[1], original?.[2], quote ? round(r.day.base - quote.base) : '',
    ...(short ? [r.morning.base, round(short[1]), round(short[2]), short[3] ?? '原波幅',
      round(error(r, short)), round(error(r, find(r.morning, r.name, '原价反推')))] : Array(6).fill('')),
    ...keys.map(k => Number.isFinite(refs[k]) ? round(refs[k]) : '')]);
}
for (const name of Object.keys(factors)) {
  const sample = train.filter(r => r.name === name);
  const counts = keys.map(k => [k, sample.filter(r => {
    const value = levels(r)[k];
    return value >= r.low && value <= r.high;
  }).length]);
  console.log(name, sample.length, counts.sort((a,b) => b[1]-a[1]).slice(0,5));
}
writeFileSync(new URL('../../../../老唐区间对照.csv', import.meta.url),
  '\uFEFF' + csv.map(row => row.join(',')).join('\n') + '\n');
