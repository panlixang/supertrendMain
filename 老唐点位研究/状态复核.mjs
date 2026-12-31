import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { project, regimeBands, marketState, quoteHistory } from '../frontend/src/pages/laotang/models.js';
import { estimates, startOfDay, schedule, HOUR, DAY } from '../frontend/src/pages/laotang/levels.js';

const states = Object.keys(regimeBands);
const targets = ['短线支撑', '短线压力'];
const testBar = { ma30: 100, v: 10, close: 102 };
for (const [ma30, close, expected] of [[96,102,'震荡'],[95,102,'上涨'],[105,98,'下跌'],[95,98,'转换']]) {
  assert.equal(marketState({...testBar, close}, {ma30}), expected);
}

export function reviewStates({rows,split,collect,samples,fit,mean,median,date,round,link,csv,error,overlap,later}) {
  const train = rows.filter(r => r.time < split && targets.includes(r.name)).map(r => {
    const start = startOfDay(r.time);
    const slot = schedule.map(s => start + s.hour * HOUR).findLast(t => t <= r.time);
    return collect(r,slot);
  });
  const select = samples.find(s => s.year === '2025' && s.mode === '页面最近时段').sample;
  const bands = [['拟合期','状态','方向','组内样本','全局样本','下沿系数','上沿系数']];
  function fitBands(pool, name, state, alpha) {
    const all = pool.filter(r => r.name === name);
    const group = all.filter(r => r.day.regime === state);
    const global = fit(all, alpha);
    const local = group.length ? fit(group, alpha) : global;
    const w = group.length / (group.length + 30);
    const result = local.map((x,i) => x*w + global[i]*(1-w));
    if (alpha === 0.5 && state) bands.push([pool.length===train.length?'2024':'2024–2025',
      state,name,group.length,all.length,...result]);
    return result;
  }
  const summary = [['年份','时段','方向','状态','方案','区间数','相交数','相交率%','中位误差%','平均误差%','两端均在0.5%内']];
  const details = [['原文','北京时间','估算时间','状态','档位','原下沿','原上沿','基准下沿','基准上沿','新下沿','新上沿','调整','原误差%','新误差%']];
  const bars = data => data.map(([time,open,high,low,close])=>({time,open,high,low,close}));
  const read = file => JSON.parse(readFileSync(new URL('../frontend/src/pages/laotang/'+file,import.meta.url)));
  const days = estimates(bars(later.hours),bars(read('warmup.json')),read('daily.json'));
  const quotes = quoteHistory(later.reports,days);
  const byTime = new Map(days.map(d=>[d.time,d]));
  for (const day of days) {
    const before = project(day,'短线基准',quotes);
    const after = project(day,'市场状态',quotes);
    if (day.time % DAY === 0) assert.deepEqual(after,before);
    for (const [i,z] of after.zones.entries()) {
      assert(z[1] < z[2]);
      if (z[0].startsWith('第二')) assert.deepEqual(z,before.zones[i]);
    }
  }
  for (const year of ['2025','2026']) {
    const pool = year==='2025'?train:train.concat(select);
    const tables = new Map();
    for (const alpha of [0,0.5,1]) for (const [index,name] of targets.entries()) {
      for (const state of ['',...states]) {
        const pair = fitBands(pool,name,state,alpha);
        if (year==='2026' && alpha===0.5 && state) assert.deepEqual(pair,regimeBands[state][index]);
        tables.set([alpha,name,state].join(),pair);
      }
    }
    for (const {mode,sample} of samples.filter(s=>s.year===year)) {
      const methods = ['固定百分比','状态百分比','固定混合','状态混合','固定波幅','状态波幅','上轮反推','短线基准'];
      if (year==='2026') methods.push('页面实验版');
      const data=sample.map(r=>{
        const day = byTime.get(r.slot) ?? r.day;
        assert.equal(day.regime,r.day.regime);
        const predictions = {'上轮反推':r.反推};
        for(const [j,alpha] of [0,0.5,1].entries()) for(const [i,state] of ['',day.regime].entries()){
          const pair=tables.get([alpha,r.name,state].join());
          predictions[methods[j*2+i]]=pair.map(k=>r.base+k*r.base**(1-alpha)*r.v**alpha);
        }
        const get = model => project(day,model,quotes).zones.find(z=>z[0]===r.name);
        const original=get('短线基准');
        predictions.短线基准=original.slice(1,3);
        if(year==='2026'){
          const current=get('市场状态');
          predictions.页面实验版=current.slice(1,3);
          if (mode==='页面最近时段') details.push([link(r),date(r.time),date(r.slot),day.regime,r.name,r.lo,r.hi,
            ...predictions.短线基准.map(round),...predictions.页面实验版.map(round),
            current[3]?.includes('状态修正')?'状态修正':'沿用基准',
            round(error(r,predictions.短线基准)),round(error(r,predictions.页面实验版))]);
        }
        return {r,predictions};
      });
      for(const name of [...targets,'短线']) for(const state of ['全部',...states]) for(const model of methods){
        const group=data.filter(({r})=>r.name.startsWith(name)&&(state==='全部'||state===r.day.regime));
        if(!group.length)continue;
        const errors=group.map(({r,predictions:p})=>error(r,p[model]));
        const hits=group.filter(({r,predictions:p})=>overlap(r,p[model])).length;
        const tight=group.filter(({r,predictions:p})=>Math.max(Math.abs(p[model][0]/r.lo-1),Math.abs(p[model][1]/r.hi-1))<=.005).length;
        summary.push([year,mode,name,state,model,group.length,hits,round(100*hits/group.length),round(median(errors)),round(mean(errors)),tight]);
      }
    }
  }
  csv('状态分组系数',bands);
  csv('市场状态复核',summary);
  csv('市场状态逐条',details);
}
