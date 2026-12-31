import assert from 'node:assert/strict';
import {DAY} from '../frontend/src/pages/laotang/levels.js';

const center=r=>(r.lo+r.hi)/2;
const direction=delta=>delta>0?'上移':'下移';
const sides=['上移','下移'];

export function reviewDistance({test,events,periods,mean,median,date,round,link,csv,error,overlap}){
  const eventById=new Map(events.map(e=>[e.r.id,e]));
  const moves=[];
  for(const x of test){
    const {r,day:{base,volatility:v},slot}=x;
    const e=eventById.get(r.id);
    x.kind=e?.kind??'首条';
    x.baseline=x.methods.七日内趋势相同.z;
    if(x.p) assert(x.p.time<slot && slot<=r.time);
    x.guess=x.p && slot-x.p.time<=7*DAY && x.change!==0?direction(x.change):null;
    if(!e?.moved) continue;
    const delta=center(r)-center(e.p), gap=base-center(r);
    const relative=delta/center(e.p);
    moves.push({x,e,delta,relative,units:delta/v,gap:gap/base,gapV:gap/v,
      scale:gap/Math.sqrt(base*v),same:delta*e.change>0,available:e.p.id===x.p?.id});
  }
  const subset=(list,a,b)=>list.filter(x=>date(x.r.time)>=a && date(x.r.time)<b);
  const stats=[['期间','方向','次数','中心变动中位%','中心变动25%分位%','中心变动75%分位%','移动波幅倍数中位','新中心低于基准中位%','新中心距基准波幅倍数中位','发帖间价格同向数','此前报价可用','七天内按涨跌判对']];
  const q=(values,p)=>values.slice().sort((a,b)=>a-b)[Math.floor((values.length-1)*p)];
  for(const [period,a,b] of periods) for(const kind of sides){
    const group=moves.filter(m=>m.e.kind===kind && date(m.e.r.time)>=a && date(m.e.r.time)<b);
    if(!group.length) continue;
    const shifts=group.map(m=>100*m.relative);
    const med=k=>median(group.map(m=>m[k]));
    stats.push([period,kind,group.length,...[median(shifts),q(shifts,.25),q(shifts,.75),med('units'),
      100*med('gap'),med('gapV')].map(round),group.filter(m=>m.same).length,group.filter(m=>m.available).length,
      group.filter(m=>m.available&&m.x.guess===kind).length]);
  }
  csv('换档距离统计',stats);
  csv('换档距离逐条',[['原帖','前帖','估算时间','方向','旧中心','新中心','中心变动%','变动波幅倍数','估算基准','新中心距基准%','新中心距基准波幅倍数','发帖间涨跌%','页面可见前帖','页面推测方向'],
    ...moves.map(({x,e,relative,units,gap,gapV,available})=>[link(e.r),link(e.p),date(x.slot),e.kind,center(e.p),center(e.r),
      round(relative*100),round(units),x.day.base,round(gap*100),round(gapV),round(e.change),+available,x.guess??''])]);
  // 用旧样本的真实方向分别拟合。应用时只能用估算时刻前已经观察到的价格变化。
  const fit={};
  for(const side of sides){
    const train=moves.filter(m=>date(m.e.r.time)<'2026' && m.e.kind===side && m.available);
    fit[side]=Object.fromEntries(['relative','units','gap','gapV','scale'].map(k=>[k,median(train.map(m=>m[k]))]));
  }
  csv('换档距离系数',[['拟合期','方向','旧中心涨跌比例','移动波幅倍数','基准距离比例','基准距离波幅倍数','混合尺度'],
    ...sides.map(k=>['2024–2025',k,...Object.values(fit[k])])]);
  for(const x of test){
    const {day:{base,volatility:v},guess,mid,half,first,change,baseline}=x;
    const coeff=fit[guess];
    const targets={
      旧中心比例:mid*(1+coeff?.relative),旧中心波幅:mid+coeff?.units*v,
      基准比例:base*(1-coeff?.gap),基准波幅:base-coeff?.gapV*v,
      混合尺度:base-coeff?.scale*Math.sqrt(base*v),
      跟随涨跌:mid*(1+change/100),跟随一半:mid*(1+change/200),
      双倍涨跌:mid*(1+change/50),加一波幅:mid*(1+change/100)+Math.sign(change)*v
    };
    x.pred={同趋势沿用:baseline};
    for(const [label,t] of Object.entries(targets)){
      for(const [mode,allow] of [['未沿用',!x.methods.七日内趋势相同.hold],['涨跌至少3%',Math.abs(change)>=3]]){
        const valid=guess && allow && t>half && t+half<first && t!==mid && direction(t-mid)===guess;
        const z=valid?[t-half,t+half]:baseline;
        assert(Math.abs(z[1]-z[0]-2*half)<1e-8);
        x.pred[mode+label]=z;
      }
    }
  }
  const diagnosis=[['期间','方案','原文情况','实际调整','判反','同向移动不足','同向移动过远','相交','新增相交','失去相交']];
  const detail=[['原帖','估算时间','原文情况','原文下沿','原文上沿','上次可用报价','可见涨跌%','原模型下沿','原模型上沿','跟随下沿','跟随上沿','结果']];
  for(const [period,a,b] of periods){
    const group=subset(test,a,b);
    for(const name of Object.keys(group[0].pred).slice(1)){
      for(const kind of ['上移','下移','仍有重叠']){
        const g=group.filter(x=>x.pred[name]!==x.baseline && (x.kind===kind ||
          (kind==='仍有重叠' && ['部分重叠','完全沿用'].includes(x.kind))));
        const codes=g.map(x=>{
          const z=x.pred[name];
          const result=overlap(x.r,z)?'相交':kind==='仍有重叠'?'无需换档':x.guess!==kind?'判反':
            (z[1]<x.r.lo)===(kind==='上移')?'同向移动不足':'同向移动过远';
          if(period==='全部' && name==='未沿用跟随涨跌'){
            detail.push([link(x.r),date(x.slot),x.kind,x.r.lo,x.r.hi,link(x.p),round(x.change),
              ...x.baseline.map(round),...z.map(round),result]);
          }
          return result;
        });
        assert.equal(g.filter(x=>overlap(x.r,x.pred[name])).length,codes.filter(c=>c==='相交').length);
        diagnosis.push([period,name,kind,g.length,...['判反','同向移动不足','同向移动过远','相交'].map(k=>codes.filter(c=>c===k).length),
          g.filter(x=>overlap(x.r,x.pred[name])&&!overlap(x.r,x.baseline)).length,
          g.filter(x=>!overlap(x.r,x.pred[name])&&overlap(x.r,x.baseline)).length]);
      }
    }
  }
  csv('换档距离诊断',diagnosis);
  csv('跟随涨跌核对',detail);
  const comparison=[['期间','样本范围','方案','样本','调整数','相交数','相交率%','中位误差%','平均误差%','两端均在0.5%内']];
  for(const [period,a,b] of periods){
    const group=subset(test,a,b);
    for(const part of ['全部','上移','下移','仍有重叠']){
      const g=group.filter(x=>part==='全部'||x.kind===part||(part==='仍有重叠'&&['部分重叠','完全沿用'].includes(x.kind)));
      if(!g.length) continue;
      for(const name of Object.keys(g[0].pred)){
        const errors=g.map(x=>error(x.r,x.pred[name]));
        const hits=g.filter(x=>overlap(x.r,x.pred[name])).length;
        const tight=g.filter(({r,pred})=>Math.max(Math.abs(pred[name][0]/r.lo-1),Math.abs(pred[name][1]/r.hi-1))<=.005).length;
        comparison.push([period,part,name,g.length,g.filter(x=>x.pred[name]!==x.baseline).length,hits,
          round(100*hits/g.length),round(median(errors)),round(mean(errors)),tight]);
      }
    }
  }
  csv('换档距离策略',comparison);
}
