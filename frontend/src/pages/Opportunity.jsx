import React,{useState} from 'react';

const venues={bn:'币安',ok:'OKX',bg:'Bitget'};
const fmt=(x,n=2)=>x==null?'—':Number(x).toFixed(n);
const ratio=(n,d)=>d?fmt(100*n/d,1)+'%':'—';
const sec=n=>n>=60?n/60+' 分':n+' 秒';
const money=x=><span className={x>0?'ab-green':x<0?'ab-red':''}>{fmt(x,4)}</span>;

export default function Opportunity({data,fast=false}){
 const [choice,choose]=useState('');
 if(!data)return <section><small>等待机会追踪接口，更新后端并重启后开始记录。</small></section>;
 if(!data.groups)return <section>{data.warning}</section>;
 const {groups,recent,steps}=data;
 const keys=Object.keys(groups).sort((a,b)=>Number(b==='通过')-Number(a==='通过')||groups[b].count-groups[a].count);
 const selected=groups[choice]?choice:keys[0];
 const group=groups[selected];
 return <section>
  <div className="ab-row"><h3>套利机会追踪 · 近 72 个整点小时</h3><small>仅观察　跟踪中 {data.active} 组</small></div>
  {data.warning&&<p className="ab-red">{data.warning}</p>}
  <small>假设发现时按盘口入场，按原币量在各时间点平仓。净损益单位 U，已扣双腿开平手续费与滑点，未计资金费。观察结果不计入账户。</small>
  <div className="ab-actions">{keys.map(k=><button key={k} aria-pressed={selected===k} onClick={()=>choose(k)}>{k} · {groups[k].count}</button>)}</div>
  {group?<div className="ab-scroll"><table><thead><tr>{['观察时间','有效 / 缺测','同向仍通过 / 可复核','盈利占比','平均净损益 U'].map(k=><th key={k}>{k}</th>)}</tr></thead>
   <tbody>{steps.map(t=>{
    const x=group.points[t]||{};
    return <tr key={t}><td>{sec(t)}</td><td>{x.n||0} / {x.miss||0}</td>
     <td>{x.checked?x.passed+' / '+x.checked:'—'}</td><td>{ratio(x.win,x.n)}</td><td>{x.n?money(x.sum/x.n):'—'}</td></tr>
   })}</tbody></table></div>:<p>正在等待首个候选。统计从启用追踪后开始。</p>}
  <details><summary>最近 50 条中的当前组 · 逐笔净损益及实际采样时间</summary>
   <div className="ab-scroll"><table><thead><tr>{['发现时间','多 / 空','预计净空间 bp',fast?'模拟复核':'预估资金费 bp',...steps.map(sec),'首分钟最低 / 最高 U'].map(h=><th key={h}>{h}</th>)}</tr></thead>
    <tbody>{recent.filter(p=>p.status===selected).map((p,i)=><tr key={i}>
     <td>{new Date(p.at).toLocaleString()}</td><td>{p.coin} · {venues[p.long]} / {venues[p.short]}</td>
     <td>{fmt(p.edge)}</td><td>{fast?p.decision||'未选中':fmt(p.fund)}</td>
     {steps.map(t=>{const point=p.points[t];return <td key={t}>{point?<>{money(point.net)}<small>{fmt(point.ms/1000,1)} 秒 · {point.status||'无同向复核'}</small></>:point===null?'缺测':'等待'}</td>})}
     <td>{money(p.low)} / {money(p.high)}</td>
    </tr>)}</tbody></table></div>
  </details>
  <details><summary>样本范围和缺测规则</summary>
   <p>{fast?'通过项及价差、偏离或扣费空间不足且价差至少 30 bp、Z 至少 2 的候选。取目标后 1.5 秒内首个有效盘口，实际入选复核的信号单独保留。':'通过项及结算前 2–30 分钟、正费差、预计净空间至少 −20 bp 的净空间或风险未通过项。取目标后 30 秒内首个有效盘口。通过表示单轮通过。'}</p>
   <p>同方向同筛选结果每分钟最多采一次。每次成交按 6 bp 手续费和 2 bp 滑点估算。换池、报价过期、深度不足可能缺测，未到期和缺测均不计入盈利占比。首分钟极值仅覆盖采到的有效盘口。净损益为立即入场假设，未模拟下单延迟，不能直接累加为策略收益。</p>
  </details>
 </section>
}
