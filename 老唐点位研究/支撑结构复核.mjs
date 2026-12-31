import assert from 'node:assert/strict';
import { project, supportLevels, supportAverages, supportPairs } from '../frontend/src/pages/laotang/models.js';
import { startOfDay, schedule, HOUR, DAY } from '../frontend/src/pages/laotang/levels.js';

const zone = day => project(day,'日线支撑',[]).zones.find(z=>z[0]==='第二支撑').slice(1,3);
const center = ([a,b]) => (a+b)/2;

function volumeNodes(volume,end) {
  const bins=new Map();
  for(const [btc,usd] of volume.slice(end-60*24,end)) {
    const price=Math.round(usd/btc/250)*250;
    bins.set(price,(bins.get(price)??0)+btc);
  }
  return [...bins].sort((a,b)=>b[1]-a[1]).slice(0,20).map(([price])=>price);
}

export function reviewLevels({rows,collect,mean,median,date,round,link,csv,error,overlap,later,four,volume,start,available}) {
  const candles=Array.from({length:420},(_,i)=>({time:i*14400,low:50,high:90,close:70}));
  candles[384].high=100;
  candles[407].high=110;
  candles[407].close=105;
  const breakout=()=>supportLevels(candles,70*DAY).find(l=>l.price===100);
  assert.equal(breakout(),undefined);
  candles[413].close=101;
  candles[419].close=102;
  for(const b of candles.slice(408)) b.high=110;
  assert.equal(breakout().retest,true);
  assert.deepEqual(supportLevels([...candles,{time:70*DAY,low:1,high:200,close:1}],70*DAY+14400),
    supportLevels(candles,70*DAY));
  candles[413].close=99;
  assert.equal(breakout(),undefined);
  assert.equal(supportLevels(candles.slice(1),70*DAY),null);
  const sample=rows.filter(r=>r.name==='第二支撑').concat(later.reports.flatMap(p=>{
    const z=p.zones.find(z=>z[0]==='第二支撑');
    return z && date(p.time).startsWith('2026')?[{time:p.time,id:p.id,name:z[0],lo:z[1],hi:z[2]}]:[];
  }));
  const results=sample.map(r=>{
    const slot=schedule.map(s=>startOfDay(r.time)+s.hour*HOUR).findLast(t=>t<=r.time);
    const {day,base}=collect(r,slot);
    const midnight=Math.floor(slot/DAY)*DAY;
    const end=(midnight-start)/HOUR;
    const levels=supportLevels(four.slice(end/4-420,end/4),slot);
    const prices=name=>levels.filter(l=>l.name===name).map(l=>l.price);
    const options={
      周低:prices('周低'),日线前低:prices('日线前低'),突破位:prices('突破位'),
      突破回踩:levels.filter(l=>l.retest).map(l=>l.price),成交密集:volumeNodes(volume,end),
      前低与突破:[...prices('日线前低'),...prices('突破位')]
    };
    const original=zone(day),half=(original[1]-original[0])/2;
    const first=project(day,'市场状态').zones.find(z=>z[0]==='短线支撑')[1];
    const methods={无原文:original};
    function move(x) {
      return x+half<first?[x-half,x+half]:original;
    }
    let held;
    for(let t=day.dailyBox.since;t<=midnight;t+=DAY) {
      if(!held || day.dailyBox.closes[(t-day.dailyBox.since)/DAY]<held[0]) held=zone(collect(r,t).day);
    }
    methods.沿用自身=day.dailyBox.since<midnight?move(center(held)):original;
    return {r,slot,methods,options,move,first,half,base,day,levels};
  });
  const gap=median(results.filter(x=>date(x.r.time)<'2026').map(({r,base})=>1-(r.lo+r.hi)/2/base));
  for(const {methods,options,move,first,half,base} of results) {
    for(const [prefix,target] of [['',center(methods.无原文)],['固定距离',base*(1-gap)]]) {
      if(prefix) methods[prefix]=move(target);
      for(const [name,candidates] of Object.entries(options)) {
        const x=candidates.filter(x=>x+half<first && Math.abs(x-target)<=base*.025)
          .sort((a,b)=>Math.abs(a-target)-Math.abs(b-target))[0];
        methods[prefix+name]=move(x??target);
        assert(Math.abs(methods[prefix+name][1]-methods[prefix+name][0]-2*half)<1e-8);
      }
    }
  }
  const summary=[['期间','方法','样本','移动次数','相交数','相交率%','中位误差%','平均误差%','两端均在0.5%内']];
  const names=Object.keys(results[0].methods);
  for(const [label,a,b] of [['2024–2025','2024','2026'],['2026','2026','2027'],['7–10月','2026-07','2027']]) {
    const group=results.filter(({r})=>date(r.time)>=a && date(r.time)<b);
    for(const name of names) {
      const errors=group.map(({r,methods})=>error(r,methods[name]));
      const hits=group.filter(({r,methods})=>overlap(r,methods[name])).length;
      const moved=group.filter(({methods})=>Math.abs(methods[name][0]-methods.无原文[0])>1e-8).length;
      const tight=group.filter(({r,methods})=>Math.max(Math.abs(methods[name][0]/r.lo-1),Math.abs(methods[name][1]/r.hi-1))<=.005).length;
      summary.push([label,name,group.length,moved,hits,round(100*hits/group.length),round(median(errors)),round(mean(errors)),tight]);
    }
  }
  csv('支撑结构对照',summary);
  csv('支撑结构明细',[['原文','估算时间','原文下沿','原文上沿',...names.flatMap(n=>[n+'下沿',n+'上沿'])],
    ...results.map(({r,slot,methods})=>[link(r),date(slot),r.lo,r.hi,...names.flatMap(n=>methods[n].map(round))])]);

  const stats=[['期间','配对','样本','触发','触发组原相交','触发组调整后相交','未触发组原相交','全部相交','中位误差%','平均误差%','两端均在0.5%内']];
  const detail=[['原文','估算时间','方案','实际下沿','实际上沿','原模型下沿','原模型上沿','均线','均线价','结构','结构价','调整下沿','调整上沿','原误差%','调整误差%']];
  const reverse=[['估算时间','原帖','原文下沿','原文上沿','均线','均线价','线在原文内','原文内最近结构','结构价','原文内最近成交密集价']];
  for(const item of results) {
    const {r,slot,methods,day,levels,options,first,move,half}=item;
    const enriched={...day,levels:{...day.levels,...available.get(Math.floor(slot/DAY)*DAY)}};
    assert(supportAverages.every(k=>Number.isFinite(enriched.levels[k])));
    const nodes=options.成交密集.map(price=>({price,name:'成交密集'}));
    for(const name of supportAverages){
      const ma=enriched.levels[name];
      const inside=ma>=r.lo && ma<=r.hi;
      const closest=list=>inside && list.filter(l=>l.price>=r.lo && l.price<=r.hi && Math.abs(l.price-ma)<=day.base*.005)
        .sort((a,b)=>Math.abs(a.price-ma)-Math.abs(b.price-ma))[0];
      const level=closest(levels);
      reverse.push([date(slot),link(r),r.lo,r.hi,name,round(ma),+inside,level?.name??'',level?.price??'',closest(nodes)?.price??'']);
    }
    const combined=levels.concat(nodes);
    const specs=[['无调整',[]],['均线与结构',levels],['均线与成交密集',nodes],['均线与任一',combined],
      ...supportAverages.map(k=>[k+'与结构',levels,[k]]),
      ['两条均线与结构',levels],['均线与结构及成交密集',levels]];
    const old=methods.无原文;
    item.pairs={};
    for(const [label,candidates,keys] of specs){
      const pairs=supportPairs(enriched,candidates,['第二支撑',...old],first,keys);
      const hit=pairs.find(p=>{
        if(label==='两条均线与结构') return pairs.some(q=>q.name!==p.name && q.level===p.level);
        if(label==='均线与结构及成交密集') return nodes.some(n=>Math.max(n.price,p.ma,p.level.price)-Math.min(n.price,p.ma,p.level.price)<=day.base*.005);
        return true;
      });
      const z=hit?move(hit.price):old;
      assert(Math.abs(z[1]-z[0]-2*half)<1e-8);
      if(hit) {
        assert(z[1]<first);
        detail.push([link(r),date(slot),label,r.lo,r.hi,...old.map(round),hit.name,round(hit.ma),hit.level.name,
          hit.level.price,...z.map(round),round(error(r,old)),round(error(r,z))]);
      }
      item.pairs[label]={hit,z};
    }
  }
  for(const [period,from,to] of [['2024–2025','2024','2026'],['2026','2026','2027'],['7–10月','2026-07','2027']]){
    const g=results.filter(({r})=>date(r.time)>=from && date(r.time)<to);
    for(const label of Object.keys(g[0].pairs)){
      const active=g.filter(x=>x.pairs[label].hit);
      const hits=(s,k)=>s.filter(x=>overlap(x.r,x.pairs[k].z)).length;
      const e=g.map(x=>error(x.r,x.pairs[label].z));
      const tight=g.filter(({r,pairs})=>Math.max(Math.abs(pairs[label].z[0]/r.lo-1),Math.abs(pairs[label].z[1]/r.hi-1))<=.005).length;
      stats.push([period,label,g.length,active.length,hits(active,'无调整'),hits(active,label),
        hits(g,'无调整')-hits(active,'无调整'),hits(g,label),round(median(e)),round(mean(e)),tight]);
    }
  }
  csv('均线结构对照',stats);
  csv('均线结构明细',detail);
  csv('原文均线核对',reverse);
}
