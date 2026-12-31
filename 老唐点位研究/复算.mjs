import fs from 'node:fs';
import assert from 'node:assert/strict';
import { indicators, estimateAt, project } from '../frontend/src/pages/laotang/models.js';
import { longAverages } from '../frontend/src/pages/laotang/levels.js';
import { review } from './结构验证.mjs';
import { reviewStates } from './状态复核.mjs';
import { reviewSupport } from './第二支撑复核.mjs';
import { reviewLevels } from './支撑结构复核.mjs';
import { reviewPrices } from './价格结构复核.mjs';
import { reviewChanges } from './支撑换档复核.mjs';
const read = file => JSON.parse(fs.readFileSync(new URL(file, import.meta.url)));
const reports = read('报价.json');
const h = read('小时线.json');
const later = read('../frontend/src/pages/laotang/archive.json');
for(const [t,,hi,lo,c] of later.hours){
 const i=(t-1696118400)/3600;
 if(i<h.length)assert.equal(h[i][2],c);
 else {assert.equal(i,h.length);h.push([hi,lo,c]);}
}
const start = 1696118400;
const hour = 3600;
const daily=read('../frontend/src/pages/laotang/daily.json');
const hourlyCloses=h.map((b,i)=>({time:start+i*hour,close:b[2]}));
const priorDaily={start:daily.start,closes:daily.closes.slice(0,(start-daily.start)/86400)};
const averages=longAverages(hourlyCloses,priorDaily);
const available=longAverages(hourlyCloses,priorDaily,{allowPartial:true});
const split = Date.parse('2025-01-01T00:00:00+08:00') / 1000;
const date = t => new Date((t + 28800) * 1000).toISOString().slice(0,16).replace('T',' ');
const mean = a => a.reduce((s,x) => s+x,0)/a.length;
function median(a) {
  const b = [...a].sort((x,y)=>x-y);
  return (b[Math.floor(b.length/2)] + b[Math.floor((b.length-1)/2)])/2;
}
function aggregate(n) {
  const result = [];
  for(let i=0;i+n<=h.length;i+=n) {
    const bars=h.slice(i,i+n);
    result.push({time:start+i*hour,high:Math.max(...bars.map(b=>b[0])),
      low:Math.min(...bars.map(b=>b[1])),close:bars.at(-1)[2]});
  }
  return indicators(result);
}
const series=[1,4,12,24].map(n=>[n,aggregate(n)]);
const rows=[],excluded=[];
const names=['短线支撑','短线压力','第二支撑','第二压力'];
const rules = ['固定百分比','4H波幅','混合距离','均线修正','箱体修正','前文控盘线','上一同档','现有原波幅'];
const round=n=>+n.toFixed(4);
const error=(r,[a,b])=>50*(Math.abs(a/r.lo-1)+Math.abs(b/r.hi-1));
const overlap=(r,[a,b])=>r.lo<=b&&r.hi>=a;
function collect(r,slot) {
  const idx=Math.floor((slot-start)/hour);
  assert(idx>=2000 && idx<h.length && slot<=r.time);
  const base=h[idx-1][2];
  const count=Math.floor(idx/4);
  const day=estimateAt(series[1][1],count,slot,base);
  if(day.levels)Object.assign(day.levels,averages.get(Math.floor(slot/86400)*86400));
  const baseline=project(day,'短线基准').zones.find(z=>z[0]===r.name).slice(1,3);
  const v=day.volatility, ma={},box={};
  for(const [n,bars] of series) {
    const last=bars[Math.floor(idx/n)-1];
    for(const k of [30,250]) if(last['ma'+k]) ma[n+'H MA'+k]=last['ma'+k];
  }
  for(const days of [1,3,5,7,15,30,60]){
    const window=h.slice(idx-days*24,idx);
    box[days+'日低']=Math.min(...window.map(b=>b[1]));
    box[days+'日高']=Math.max(...window.map(b=>b[0]));
  }
  const prior=reports.filter(p=>p.time<slot);
  const line=prior.findLast(p=>p.lines.length)?.lines.at(-1);
  const previous=rows.findLast(p=>p.name===r.name&&p.time<slot);
  return {...r,day,slot,base,v,ma,box,line,previous,短线基准:baseline,raw:day.zones.find(z=>z[0]===r.name).slice(1,3)};
}
for(const p of reports)for(const [name,lo,hi,conditions] of p.zones){
  const r={id:p.id,time:p.time,name,lo,hi,conditions,terms:p.terms,side:name.endsWith('支撑')?-1:1};
  const slot=Math.floor(p.time/hour)*hour;
  if(hi/lo>1.1 || (p.id==='1960212471127667197' && name==='第二支撑')){
    excluded.push(r); continue;
  }
  rows.push(collect(r,slot));
}
function fit(a,alpha){
  return ['lo','hi'].map(key=>median(a.map(r=>(r[key]-r.base)/(r.base**(1-alpha)*r.v**alpha))));
}
function predict(r,rule,params){
  const {base,v,side,previous}=r;
  if(rule==='现有原波幅')return r.raw;
  const alpha=rule==='固定百分比'?0:rule==='混合距离'?0.5:1;
  const [a,b]=params[alpha].map(x=>base+x*base**(1-alpha)*v**alpha);
  const center=(a+b)/2;
  if(rule==='上一同档'&&previous&&r.slot-previous.time<=48*hour&&
    (side>0?previous.lo>base:previous.hi<base))return [previous.lo,previous.hi];
  const refs=rule==='均线修正'?Object.values(r.ma):rule==='箱体修正'?Object.values(r.box):
    rule==='前文控盘线'?[r.line]:[];
  const anchor=refs.filter(x=>(x-base)*side>(b-a)/2&&Math.abs(x-center)<=2*v)
    .sort((x,y)=>Math.abs(x-center)-Math.abs(y-center))[0];
  const shift=anchor==null?0:(anchor-center)/2;
  return [a+shift,b+shift];
}
const coefficients={};
const summary=[['档位','2024拟合数','2025复核数','方法','中位误差%','平均误差%','相交数','相交率%','两端均在0.5%内']];
for(const name of names){
  const all=rows.filter(r=>r.name===name);
  const train=all.filter(r=>r.time<split),test=all.filter(r=>r.time>=split);
  const params=Object.fromEntries([0,0.5,1].map(k=>[k,fit(train,k)]));
  coefficients[name]=params;
  console.log(name,train.length,test.length,params[1].map(round),params[0].map(round));
  for(const rule of rules){
    for(const r of all)r[rule]=predict(r,rule,params);
    const errors=test.map(r=>error(r,r[rule]));
    const hits=test.filter(r=>overlap(r,r[rule])).length;
    const tight=test.filter(r=>Math.abs(r[rule][0]/r.lo-1)<=.005&&Math.abs(r[rule][1]/r.hi-1)<=.005).length;
    summary.push([name,train.length,test.length,rule,round(median(errors)),round(mean(errors)),hits,round(100*hits/test.length),tight]);
    console.log(rule,summary.at(-1).slice(4).join(' '));
  }
}
const validation=[['样本','基准时点','类型','方法','数量','相交数','相交率%','中位误差%','平均误差%','两端误差均不超过0.5%']];
const samples=[];
const laterRows=later.reports.filter(p=>p.time>=Date.parse('2026-01-01T00:00:00+08:00')/1000)
.flatMap(p=>p.zones.filter(z=>z[0].startsWith('短线')).map(([name,lo,hi])=>({id:p.id,time:p.time,name,lo,hi,side:name.endsWith('支撑')?-1:1})));
for(const [year,data] of [['2025',rows.filter(r=>r.name.startsWith('短线')&&r.time>=split)],['2026',laterRows]]){
 for(const mode of ['发文前整点','页面最近时段','08时']){
  const sample=[];
  for(const r of data){
   const midnight=Math.floor((r.time+28800)/86400)*86400-28800;
   const slot=mode==='08时'?midnight+28800:mode==='页面最近时段'?[0,8,12,15,16,20].map(n=>midnight+hour*n).findLast(t=>t<=r.time):Math.floor(r.time/hour)*hour;
   if(slot>r.time)continue;
   const x=collect(r,slot);
   x.反推=predict(x,x.side<0?'混合距离':'固定百分比',coefficients[x.name]);
   x.原波幅=x.raw;
   sample.push(x);
  }
  samples.push({year,mode,sample});
  for(const name of ['短线支撑','短线压力','短线'])for(const model of ['原波幅','短线基准','反推']){
   const subset=sample.filter(r=>r.name.startsWith(name));
   const e=subset.map(r=>error(r,r[model]));
   const hits=subset.filter(r=>overlap(r,r[model])).length;
   validation.push([year,mode,name,model,e.length,hits,round(100*hits/e.length),round(median(e)),round(mean(e)),
    subset.filter(r=>Math.max(Math.abs(r[model][0]/r.lo-1),Math.abs(r[model][1]/r.hi-1))<=.005).length]);
  }
 }
}
console.log(validation.filter(r=>r[2]==='短线').map(a=>a.join(' ')).join('\n'));
const link=r=>'https://x.com/Xxoo3k5k/status/'+r.id;
function csv(file,data){
  const field=v=>'"'+String(v??'').replaceAll('"','""')+'"';
  fs.writeFileSync(new URL(file+'.csv',import.meta.url),'\ufeff'+data.map(row=>row.map(field).join(',')).join('\r\n')+'\r\n');
}
csv('方法对比',summary);
csv('短线跨年复核',validation);
csv('逐条点位',[
 ['北京时间','原帖','档位','原下沿','原上沿','纳入情况','前一小时收盘','4H波幅','原文括号关键词','文中提及','最近已提及的控盘线',
 '落入区间的均线和箱体边界',...rules.flatMap(m=>[m+'下沿',m+'上沿',m+'误差%'])],
 ...[...rows,...excluded].sort((a,b)=>a.time-b.time).map(r=>{
 const included=r.base!=null;
 return [date(r.time),link(r),r.name,r.lo,r.hi,included?'纳入':r.hi/r.lo>1.1?'排除：宽度超过下沿10%':'排除：第二支撑在压力上方',
 r.base,included?round(r.v):'',r.conditions.join('、'),r.terms.join('、'),r.line,
 Object.entries({...r.ma,...r.box}).filter(([,x])=>x>=r.lo&&x<=r.hi).map(([k])=>k).join('、'),
 ...rules.flatMap(k=>included?[...r[k].map(round),round(error(r,r[k]))]:['','',''])];
 })]);
csv('分档系数',[['档位','尺度指数','下沿系数','上沿系数'],...names.flatMap(n=>[0,.5,1].map(k=>[n,k,...coefficients[n][k]]))]);
for(const n of names){
 const a=rows.filter(r=>r.name===n);
 const active=a.filter(r=>r.line>=r.lo&&r.line<=r.hi);
 console.log(n,'最近控盘线在区间内',active.length,'完全等于边界',active.filter(r=>[r.lo,r.hi].includes(r.line)).length,'自身文章提及的控盘线等于边界',a.filter(r=>reports.find(p=>p.id===r.id).lines.some(x=>x===r.lo||x===r.hi)).length);
}
console.log('纳入',rows.length,'排除',excluded.length,'文章',new Set(rows.map(r=>r.id)).size);
review({h,volume:read('小时成交量.json'),reports,series,start,hour,mean,median,date,round,link,csv,error,overlap,samples});
reviewStates({rows,split,collect,samples,fit,mean,median,date,round,link,csv,error,overlap,later});
reviewSupport({rows,collect,mean,median,date,round,link,csv,error,overlap,later,daily,four:series[1][1]});
reviewLevels({rows,collect,mean,median,date,round,link,csv,error,overlap,later,four:series[1][1],volume:read('小时成交量.json'),start,available});
reviewPrices({rows,collect,mean,median,date,round,link,csv,error,overlap,later,bars:series[3][1]});
reviewChanges({rows,collect,mean,median,date,round,link,csv,error,overlap,later,h,volume:read('小时成交量.json'),start,four:series[1][1]});
