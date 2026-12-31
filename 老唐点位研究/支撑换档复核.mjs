import assert from 'node:assert/strict';
import {project,marketState} from '../frontend/src/pages/laotang/models.js';
import {startOfDay,schedule,DAY,HOUR} from '../frontend/src/pages/laotang/levels.js';
import {reviewDistance} from './换档距离.mjs';

export function reviewChanges({rows,collect,mean,median,date,round,link,csv,error,overlap,later,h,volume,start,four}){
  const key='第二支撑';
  const sample=rows.filter(r=>r.name===key).concat(later.reports.flatMap(p=>{
    const z=p.zones.find(z=>z[0]===key);
    return z && date(p.time).startsWith('2026')?[{time:p.time,id:p.id,name:key,lo:z[1],hi:z[2]}]:[];
  })).sort((a,b)=>a.time-b.time);
  assert.equal(new Set(sample.map(r=>r.id)).size,sample.length);
  const periods=[['全部','2024','2027'],['2024–2025','2024','2026'],['2026','2026','2027'],['2026年7–10月','2026-07','2027']];
  const total=[0];
  for(const [v] of volume) total.push(total.at(-1)+v);
  const ratio=i=>(total[i]-total[i-24])*20/(total[i-24]-total[i-504]);
  const state=t=>{
    const i=Math.floor((t-start)/(4*HOUR));
    return marketState(four[i-1],four[i-7]);
  };
  function features(p,t){
    assert(p.time<t);
    const begin=Math.ceil((p.time-start)/HOUR),end=Math.floor((t-start)/HOUR);
    assert(end>=504 && end<=h.length);
    const bars=h.slice(begin,end);
    const touch=bars.some(([hi,lo])=>lo<=p.hi && hi>=p.lo);
    const pierce=bars.some(([,lo])=>lo<p.lo);
    let broken=false;
    for(let d=Math.floor(p.time/DAY)*DAY+DAY;d<=t;d+=DAY){
      if(h[(d-start)/HOUR-1][2]<p.lo) broken=true;
    }
    const trend=state(t),initial=state(p.time);
    const change=100*(h[end-1][2]/h[Math.floor((p.time-start)/HOUR)-1][2]-1);
    return {hours:bars.length,touch,pierce,broken,trend,initial,change,vol:ratio(end),
      band:broken?'日收破':!bars.length?'无完整小时':pierce?'盘中跌破未日收破':touch?'触及未跌破':'未触及',
      lag:t-p.time<=DAY?'≤24h':t-p.time<=2*DAY?'24–48h':t-p.time<=7*DAY?'48h–7天':'>7天'};
  }
  const events=sample.slice(1).map((r,i)=>{
    const p=sample[i],f=features(p,r.time);
    const kind=r.lo===p.lo&&r.hi===p.hi?'完全沿用':overlap(r,[p.lo,p.hi])?'部分重叠':r.lo>p.hi?'上移':'下移';
    const j=Math.ceil((r.time-start)/HOUR);
    const after=j+24<=h.length?h.slice(j,j+24):null;
    return {p,r,...f,kind,moved:['上移','下移'].includes(kind),
      postVol:after?ratio(j+24):null,postTrend:after?state(start+(j+24)*HOUR):null,
      postTouch:after?+after.some(([hi,lo])=>lo<=p.hi&&hi>=p.lo):null};
  });
  csv('支撑换档逐条',[['上一帖','上次时间','原下沿','原上沿','本帖','本次时间','新下沿','新上沿','变化','间隔小时','完整小时','盘中触及','盘中跌破','日收破','价格变化%','量比','前趋势','现趋势','事后24h量比','事后趋势','事后触及旧支撑'],
    ...events.map(x=>[link(x.p),date(x.p.time),x.p.lo,x.p.hi,link(x.r),date(x.r.time),x.r.lo,x.r.hi,x.kind,
      round((x.r.time-x.p.time)/HOUR),x.hours,x.hours?+x.touch:'',x.hours?+x.pierce:'',+x.broken,round(x.change),round(x.vol),x.initial,x.trend,
      x.postVol==null?'':round(x.postVol),x.postTrend,x.postTouch])]);
  const summary=[['期间','间隔','分组','条件','配对','完全沿用','部分重叠','上移','下移','换档率%','事后可用','事后触旧支撑','事后放量','事后趋势改变']];
  const groups={全部:()=> '全部',接触:x=>x.band,量比:x=>x.vol>=1.5?'放量':'未放量',
    趋势:x=>x.trend,趋势改变:x=>x.trend===x.initial?'未变':'改变',
    涨跌幅:x=>x.change<=-3?'跌≥3%':x.change>=3?'涨≥3%':'不足3%',变化:x=>x.kind};
  for(const [period,from,to] of periods){
    const pool=events.filter(x=>date(x.r.time)>=from&&date(x.r.time)<to);
    for(const lag of ['全部','≤24h','24–48h','48h–7天','>7天']){
      const subset=pool.filter(x=>lag==='全部'||x.lag===lag);
      for(const [name,fn] of Object.entries(groups)){
        for(const k of new Set(subset.map(fn))){
          const g=subset.filter(x=>fn(x)===k),post=g.filter(x=>x.postVol!=null);
          summary.push([period,lag,name,k,g.length,...['完全沿用','部分重叠','上移','下移'].map(t=>g.filter(x=>x.kind===t).length),
            round(100*g.filter(x=>x.moved).length/g.length),post.length,post.filter(x=>x.postTouch).length,
            post.filter(x=>x.postVol>=1.5).length,post.filter(x=>x.postTrend!==x.trend).length]);
        }
      }
    }
  }
  csv('支撑换档分组',summary);

  // 按页面实际时段重新截断，发帖前最后几小时和事后统计均不参与。
  const reports=sample.map(r=>({time:r.time,zones:[[key,r.lo,r.hi]]}));
  const test=sample.map(r=>{
    const slot=schedule.map(s=>startOfDay(r.time)+s.hour*HOUR).findLast(t=>t<=r.time);
    const {day}=collect(r,slot);
    const p=sample.findLast(x=>x.time<slot);
    const zones=project(day,'日线支撑',[]).zones;
    const old=zones.find(z=>z[0]===key).slice(1,3);
    const first=zones.find(z=>z[0]==='短线支撑')[1];
    const f=p&&features(p,slot);
    const half=(old[1]-old[0])/2,mid=p&&(p.lo+p.hi)/2;
    const ok=p&&!f.broken&&mid+half<first;
    const rules={'无原文':false,'日线箱体':ok&&p.time>=day.dailyBox.since,'仅日收破失效':ok,
      '未触及':ok&&f.hours&&!f.touch,'未盘中跌破':ok&&!f.pierce,'未放量':ok&&f.vol<1.5,
      '趋势未变':ok&&f.initial===f.trend,'价格变化不足3%':ok&&Math.abs(f.change)<3,
      '七日内趋势相同':ok&&slot-p.time<=7*DAY&&f.initial===f.trend,
      '七日内趋势相同且未触及':ok&&slot-p.time<=7*DAY&&f.initial===f.trend&&f.hours&&!f.touch,
      '间隔不超48h':ok&&slot-p.time<=2*DAY};
    const methods={};
    for(const [name,hold] of Object.entries(rules)){
      const z=hold?[mid-half,mid+half]:old;
      assert(Math.abs(z[1]-z[0]-2*half)<1e-8);
      methods[name]={z,hold};
    }
    const actual=project(day,'趋势支撑',reports).zones.find(z=>z[0]===key);
    assert(actual.slice(1,3).every((v,i)=>Math.abs(v-methods.七日内趋势相同.z[i])<1e-8));
    assert.equal(!!actual[5],!!methods.七日内趋势相同.hold);
    if(actual[5]) assert(actual[5]===p.time && actual[5]<slot && slot-actual[5]<=7*DAY);
    return {r,methods,day,slot,p,first,half,mid,change:f?.change};
  });
  const stats=[['期间','条件','样本','沿用','重叠','重叠率%','中位误差%','平均误差%','两端均在0.5%内']];
  for(const [period,from,to] of periods){
    const g=test.filter(x=>date(x.r.time)>=from&&date(x.r.time)<to);
    for(const key of Object.keys(g[0].methods)){
      const errors=g.map(x=>error(x.r,x.methods[key].z));
      const hits=g.filter(x=>overlap(x.r,x.methods[key].z)).length;
      const tight=g.filter(({r,methods})=>Math.max(Math.abs(methods[key].z[0]/r.lo-1),Math.abs(methods[key].z[1]/r.hi-1))<=.005).length;
      stats.push([period,key,g.length,g.filter(x=>x.methods[key].hold).length,hits,round(100*hits/g.length),
        round(median(errors)),round(mean(errors)),tight]);
    }
  }
  csv('支撑换档策略',stats);
  reviewDistance({test,events,periods,mean,median,date,round,link,csv,error,overlap});
}
