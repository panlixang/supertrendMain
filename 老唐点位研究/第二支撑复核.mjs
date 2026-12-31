import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { project, dailyBox, quoteHistory, supportLimit } from '../frontend/src/pages/laotang/models.js';
import { estimates, startOfDay, schedule, HOUR, DAY } from '../frontend/src/pages/laotang/levels.js';

const key = '第二支撑';
const second = p => p.zones.find(z => z[0] === key);
const bounds = z => z.slice(1,3);
const others = p => p.zones.filter(z => z[0] !== key);

export function reviewSupport({rows,collect,mean,median,date,round,link,csv,error,overlap,later,daily,four}) {
  const pairs = [];
  const offsets = rows.filter(r => r.name === key).map(r => {
    const slot = schedule.map(s => startOfDay(r.time)+s.hour*HOUR).findLast(t => t <= r.time);
    const {day,base,previous} = collect(r,slot);
    if(previous) pairs.push({period:'2024–2025',gap:(slot-previous.time)/HOUR,
      stable:previous.time>=day.dailyBox.since,repeated:overlap(r,[previous.lo,previous.hi])});
    return 1-(r.lo+r.hi)/2/base;
  }).sort((a,b)=>a-b);
  assert.equal(offsets.length,176);
  assert(Math.abs(offsets[Math.floor(offsets.length*.9)]-supportLimit)<1e-12);
  const bars = data => data.map(([time,open,high,low,close])=>({time,open,high,low,close}));
  const warmup = JSON.parse(readFileSync(new URL('../frontend/src/pages/laotang/warmup.json',import.meta.url)));
  const days = estimates(bars(later.hours),bars(warmup),daily);
  const quotes = quoteHistory(later.reports,days);
  const articles = quotes.filter(second);
  const sample = articles.filter(p=>date(p.time).startsWith('2026'));
  const summary = [['期间','时段','方法','样本','相交数','相交率%','中位误差%','平均误差%','两端均在0.5%内']];
  const details = [['原帖','北京时间','估算时间','实际下沿','实际上沿','原模型下沿','原模型上沿','实验下沿','实验上沿',
    '原误差%','实验误差%','调整','箱体下沿','箱体上沿','连续起始','上一报价','原文相交','引用间隔小时']];
  for (const day of days) {
    const old = project(day,'市场状态',quotes);
    const trend = project(day,'趋势支撑',quotes);
    assert.deepEqual(others(trend),others(old));
    assert.deepEqual(trend.zones,project(day,'趋势支撑',quotes.filter(p=>p.time<day.time)).zones);
    assert.deepEqual(second(project(day,'趋势支撑',[])),second(project(day,'日线支撑',[])));
    const next = project(day,'日线支撑',quotes);
    assert.deepEqual(others(next),others(old));
    assert.deepEqual(next.zones,project(day,'日线支撑',quotes.filter(p=>p.time<day.time)).zones);
    const [,a,b] = second(old), [,x,y,,,t] = second(next);
    assert(Math.abs((y-x)-(b-a))<1e-8);
    if (x!==a) assert(y<next.zones.find(z=>z[0]==='短线支撑')[1]);
    if (t) assert(t>=day.dailyBox.since && t<day.time);
  }
  const trendHits=sample.filter(p=>{
    const day=days.findLast(d=>d.time<=p.time);
    const [lo,hi]=bounds(second(p));
    return overlap({lo,hi},bounds(second(project(day,'趋势支撑',quotes))));
  });
  console.log('页面同趋势沿用',trendHits.length,'/',sample.length);
  // 同一箱体内报价后跌破再收回，旧报价必须失效。未收盘日线不参与。
  const fake = Array.from({length:60},(_,i)=>({time:i*4*HOUR,low:1,high:i>=54?200:100,close:80}));
  fake[47].close=40;
  const box=dailyBox(fake,9*DAY+12*HOUR);
  assert.deepEqual(box,{low:1,high:100,since:7*DAY,closes:[80,40,80]});
  assert.equal(dailyBox(fake,10*DAY).since,10*DAY);
  const test={...days.at(-1),dailyBox:box,time:9*DAY};
  const ref=[{time:7*DAY+1,zones:[[key,50,60]]}];
  assert.equal(second(project(test,'日线支撑',ref))[5],undefined);
  ref[0].time=8*DAY+1;
  assert.equal(second(project(test,'日线支撑',ref))[5],ref[0].time);

  for (const mode of ['最近时段','08:00']) {
    const results=[];
    for (const p of sample) {
      const time=mode==='最近时段'?p.time:startOfDay(p.time)+8*HOUR;
      if(time>p.time) continue;
      const day=days.findLast(d=>d.time<=time);
      const box=day.dailyBox;
      const prev=articles.findLast(q=>q.time<day.time);
      const [lo,hi]=bounds(second(p)), r={lo,hi};
      const old=bounds(second(project(day,'市场状态',quotes)));
      const zone=second(project(day,'日线支撑',quotes)), next=bounds(zone);
      const cap=bounds(second(project(day,'日线支撑',[])));
      const held=!!zone[5];
      const stable=prev && prev.time>=box.since;
      const repeated=prev && overlap(r,bounds(second(prev)));
      if(mode==='最近时段' && prev) pairs.push({period:'2026',gap:(day.time-prev.time)/HOUR,stable,repeated});
      const age=held?(day.time-zone[5])/HOUR:0;
      const methods={'市场状态':old,'仅箱体':held?next:old,'仅距离限制':cap,'日线支撑':next,
        '同趋势沿用':bounds(second(project(day,'趋势支撑',quotes)))};
      const end=Math.floor((day.time-four[0].time)/(4*HOUR));
      const history=four.slice(end-500,end);
      assert.deepEqual(dailyBox(history,day.time),box);
      for(const n of [15,30,60]){
        const alt={...day,dailyBox:dailyBox(history,day.time,n)};
        const z=second(project(alt,'日线支撑',quotes));
        methods['仅箱体'+n+'日']=z[5]?bounds(z):old;
      }
      results.push({p,r,methods,held,stable,repeated,age,prev});
      details.push([link(p),date(p.time),mode+' '+date(day.time),lo,hi,...old.map(round),...next.map(round),
        round(error(r,old)),round(error(r,next)),held?'沿用中心':old[0]!==next[0]?'距离限制':'未调整',
        box.low,box.high,date(box.since),prev?link(prev):'',prev?+repeated:'',held?round(age):'']);
    }
    for (const [period,set] of [['2026',results],['7–10月',results.filter(x=>date(x.p.time)>='2026-07')]]) {
      for (const name of Object.keys(set[0].methods)) {
        const e=set.map(x=>error(x.r,x.methods[name]));
        const hits=set.filter(x=>overlap(x.r,x.methods[name])).length;
        const tight=set.filter(({methods,r})=>Math.max(Math.abs(methods[name][0]/r.lo-1),Math.abs(methods[name][1]/r.hi-1))<=.005).length;
        summary.push([period,mode,name,set.length,hits,round(100*hits/set.length),round(median(e)),round(mean(e)),tight]);
      }
    }
    for(const stable of [true,false]){
      const group=results.filter(x=>x.prev && x.stable===stable);
      console.log(mode,stable?'箱体未变':'箱体变化','前后原文相交',group.filter(x=>x.repeated).length,group.length,
        '沿用',group.filter(x=>x.held).length,'超过48小时',group.filter(x=>x.age>48).length);
    }
  }
  csv('第二支撑对照',summary);
  csv('第二支撑明细',details);
  const groups=[['期间','距上篇报价','箱体','配对数','前后原文相交数','相交率%']];
  for(const period of ['2024–2025','2026']){
    for(const [label,check] of [['全部',()=>true],['≤24h',g=>g<=24],['24–48h',g=>g>24&&g<=48],['>48h',g=>g>48]]){
      for(const stable of [true,false]){
        const group=pairs.filter(p=>p.period===period && check(p.gap) && p.stable===stable);
        const hits=group.filter(p=>p.repeated).length;
        groups.push([period,label,stable?'未变':'变化',group.length,hits,group.length?round(100*hits/group.length):'']);
      }
    }
  }
  csv('第二支撑沿用',groups);
}
