import assert from 'node:assert/strict';
import {project} from '../frontend/src/pages/laotang/models.js';
import {priceLevels,nearestSupport} from '../frontend/src/pages/laotang/priceLevels.js';
import {startOfDay,schedule,DAY,HOUR} from '../frontend/src/pages/laotang/levels.js';

const key='第二支撑';
const same=(a,b)=>a.name===b.name && a.ratio===b.ratio && a.price===b.price &&
  a.anchors.join()===b.anchors.join();
const inside=(r,x)=>x.price>=r.lo && x.price<=r.hi;

export function reviewPrices({rows,collect,mean,median,date,round,link,csv,error,overlap,later,bars}){
  const sample=rows.filter(r=>r.name===key).concat(later.reports.flatMap(p=>{
    const z=p.zones.find(z=>z[0]===key);
    return z && date(p.time).startsWith('2026')?[{time:p.time,id:p.id,name:key,lo:z[1],hi:z[2]}]:[];
  })).sort((a,b)=>a.time-b.time);
  const details=[['原帖','估算时间','原下沿','原上沿','模型下沿','模型上沿','方案','候选数','落入原文数','选择价','比例','锚点日期','调整下沿','调整上沿','原误差%','新误差%']];
  const pairs=[['原帖','上一帖','估算时间','前后相交','上下沿相同','方案','相同锚点和价格数','同时在两条原文内','比例','锚点日期']];
  const results=[];
  for(const r of sample){
    const slot=schedule.map(s=>startOfDay(r.time)+s.hour*HOUR).findLast(t=>t<=r.time);
    const {day,base}=collect(r,slot);
    const levels=priceLevels(bars,slot);
    const end=Math.floor((slot-bars[0].time)/DAY);
    assert.deepEqual(levels,priceLevels(bars.slice(end-70,end),slot));
    const zones=project(day,'日线支撑',[]).zones;
    const [,lo,hi]=zones.find(z=>z[0]===key);
    const first=zones.find(z=>z[0]==='短线支撑')[1];
    const half=(hi-lo)/2, center=(lo+hi)/2;
    const previous=results.findLast(x=>x.r.time<slot && startOfDay(x.r.time)<startOfDay(r.time));
    const pair=previous && r.time-previous.r.time<=7*DAY?previous:null;
    const repeated=pair && overlap(r,[pair.r.lo,pair.r.hi]);
    const identical=pair && r.lo===pair.r.lo && r.hi===pair.r.hi;
    const families={'无调整':[]};
    for(const name of ['上涨回撤','下跌反弹','上涨等幅','下跌等幅','上周分位','上月分位','大阳中点','大阳起点','大阴中点','大阴起点']){
      families[name]=levels.filter(x=>x.name===name);
    }
    for(const ratio of [.382,.5,.618,.786]) families['回撤'+ratio]=families.上涨回撤.filter(x=>x.ratio===ratio);
    // 同一对高低点、相同候选数的等距对照。
    families.等距对照=families.上涨回撤.map((x,i)=>{
      const [a,b]=x.anchors.map(t=>bars[(t-bars[0].time)/DAY]);
      const ratio=[.2,.4,.6,.8][i];
      return {...x,ratio,price:b.high+(a.low-b.high)*ratio};
    });
    families.全部=levels;
    families.大阳起点半移=families.大阳起点;
    const methods={};
    for(const [name,items] of Object.entries(families)){
      const x=nearestSupport(items,center,half,first,base);
      const target=x && name==='大阳起点半移'?(x.price+center)/2:x?.price;
      const z=x?[target-half,target+half]:[lo,hi];
      assert(Math.abs(z[1]-z[0]-2*half)<1e-8);
      if(x) assert(z[1]<first);
      const common=pair?items.filter(l=>pair.families[name].some(p=>same(p,l))):[];
      const matched=common.filter(l=>inside(r,l)&&inside(pair.r,l));
      const n=items.filter(l=>inside(r,l)).length;
      methods[name]={x,z,n,common,matched};
      const dates=l=>l.anchors.map(t=>date(t).slice(0,10)).join(' / ');
      if(items.length) details.push([link(r),date(slot),r.lo,r.hi,round(lo),round(hi),name,items.length,n,
        x?round(x.price):'',x?.ratio??'',x?dates(x):'',...z.map(round),round(error(r,[lo,hi])),round(error(r,z))]);
      if(pair && name!=='无调整') pairs.push([link(r),link(pair.r),date(slot),+repeated,+identical,name,common.length,
        matched.map(l=>round(l.price)).join(' / '),matched.map(l=>l.ratio).join(' / '),matched.map(dates).join('；')]);
    }
    results.push({r,slot,day,first,methods,families,paired:!!pair,repeated,identical});
  }
  const summary=[['期间','方案','样本','有候选','原文含候选','调整次数','相交数','中位误差%','平均误差%','两端均在0.5%内',
    '跨日配对','原文相交','相交且锚点未变','相交且同价落入两篇','两端完全相同','完全相同且同价落入两篇','锚点未变','锚点未变且两端完全相同']];
  for(const [label,from,to] of [['2024–2025','2024','2026'],['2026','2026','2027'],['7–10月','2026-07','2027'],['全部','2024','2027']]){
    const group=results.filter(({r})=>date(r.time)>=from && date(r.time)<to);
    for(const name of Object.keys(results[0].methods)){
      const count=fn=>group.filter(t=>fn(t,t.methods[name])).length;
      const e=group.map(({r,methods})=>error(r,methods[name].z));
      summary.push([label,name,group.length,count(t=>t.families[name].length),count((t,m)=>m.n),count((t,m)=>m.x),
        count(({r},m)=>overlap(r,m.z)),round(median(e)),round(mean(e)),
        count(({r},m)=>Math.max(Math.abs(m.z[0]/r.lo-1),Math.abs(m.z[1]/r.hi-1))<=.005),
        count(t=>t.paired),count(t=>t.repeated),count((t,m)=>t.repeated&&m.common.length),count((t,m)=>t.repeated&&m.matched.length),
        count(t=>t.identical),count((t,m)=>t.identical&&m.matched.length),count((t,m)=>m.common.length),count((t,m)=>t.identical&&m.common.length)]);
    }
  }
  csv('价格结构对照',summary);
  csv('价格结构逐条',details);
  csv('跨日锚点核对',pairs);
  const test=[['期间','沿用条件','样本','沿用次数','超过48小时','重叠','中位误差%','平均误差%','两端均在0.5%内']];
  for(const [label,from,to] of [['2024–2025','2024','2026'],['2026','2026','2027'],['7–10月','2026-07','2027']]){
    const group=results.filter(({r})=>date(r.time)>=from && date(r.time)<to);
    for(const mode of ['箱体','大阳起点','两者同时','任一','不筛结构']){
      let held=0,older=0,hits=0,tight=0;
      const errors=[];
      for(const {r,slot,day,first,methods,families} of group){
        const previous=results.findLast(x=>x.r.time<slot);
        const box=previous && previous.r.time>=day.dailyBox.since;
        const big=previous && families.大阳起点.some(l=>previous.families.大阳起点.some(p=>same(l,p)));
        const eligible={'箱体':box,'大阳起点':big,'两者同时':box&&big,'任一':box||big,'不筛结构':!!previous}[mode];
        let z=methods.无调整.z;
        if(eligible){
          const ref=previous.r;
          const mid=(ref.lo+ref.hi)/2, half=(z[1]-z[0])/2;
          const intact=bars.every(b=>b.time+DAY<=ref.time || b.time+DAY>slot || b.close>=ref.lo);
          if(intact && mid+half<first){
            held++;
            if(slot-ref.time>2*DAY) older++;
            z=[mid-half,mid+half];
          }
        }
        errors.push(error(r,z));
        if(overlap(r,z)) hits++;
        if(Math.max(Math.abs(z[0]/r.lo-1),Math.abs(z[1]/r.hi-1))<=.005) tight++;
      }
      test.push([label,mode,group.length,held,older,hits,round(median(errors)),round(mean(errors)),tight]);
    }
  }
  csv('大阳起点沿用',test);
}
