import React,{useEffect,useState} from 'react';

import Opportunity from './Opportunity';
const venues={ok:'OKX',bn:'币安',bg:'Bitget'};
const n=(x,d=2)=>x==null?'—':Number(x).toFixed(d);
const time=t=>t?new Date(t).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const value=v=><b className={v>0?'ab-green':v<0?'ab-red':''}>{n(v)}</b>;
const route=r=>r.coin+' · '+venues[r.long]+' 多 / '+venues[r.short]+' 空';
function Grid({labels,rows}){
 return <div className="ab-scroll"><table><thead><tr>{labels.map(x=><th key={x}>{x}</th>)}</tr></thead>
 <tbody>{rows.map((row,i)=><tr key={i}>{row.map((cell,j)=><td key={j}>{cell}</td>)}</tr>)}</tbody></table>
 {!rows.length&&<small>暂无记录</small>}</div>;
}
export default function Radar(){
 const [s,set]=useState(null),[err,error]=useState(''),[filter,change]=useState('');
 useEffect(()=>{
  let active=true,t;
  async function poll(){
   try{
    const r=await fetch('/api/arb/radar',{cache:'no-store',signal:AbortSignal.timeout(10000)});
    if(!r.ok)throw Error();
    const data=await r.json();
    if(active){set(data);error('')}
   }catch{if(active)error('雷达请求失败，请检查后端版本和连接。')}
   if(active)t=setTimeout(poll,8000)
  }
  poll();return ()=>{active=false;clearTimeout(t)};
 },[]);
 if(!s?.at)return <section><h3>A5 全市场雷达</h3><p>{err||s?.warning||'正在同步三家交易所行情…'}</p></section>;
 const a=s.account,p=a.position,stale=Date.now()-s.at>60000||!!err;
 const list=s.checked.filter(r=>r.coin.includes(filter.trim().toUpperCase()));
 return <>
  <section>
   <div className="ab-row"><h3>公开雷达 · 本地模拟</h3><small>本地时间 {time(s.at)}　{stale?'数据过期':'后台轮询'}</small></div>
   <small>仅使用公开行情，不调用交易账户。切换页面不影响后台。每腿上限 100 U，等币量，最多持有一组。</small>
   {(err||s.warning||stale)&&<p className="ab-red">{err||s.warning||'行情超过一分钟未更新，请勿使用旧报价。'}</p>}
   <div className="ab-grid">{[['匹配币种',s.coins],['跨所组合',s.pairs],['窗口内正费差',s.active],['波动压力通过',stale?'—':s.checked.filter(r=>r.status==='通过').length]].map(([k,v])=><div className="ab-stat" key={k}><small>{k}</small><strong>{v}</strong></div>)}</div>
   <div className="ab-actions">{Object.entries(s.sources).map(([e,v])=><small key={e} className={!v?'ab-red':''}>{venues[e]} {v||'暂无有效报价'}</small>)}<small>深度复核 {s.checked.length} 个方向，跳过 {s.rejected} 个</small></div>
  </section>
  <section>
   <div className="ab-row"><h3>候选与价格风险 · bp</h3><input placeholder="筛选已复核币种" value={filter} onChange={e=>change(e.target.value)}/></div>
   <Grid labels={['方向','结算时间','预计费差','当前基差','盘口损耗','扣费净值','基差风险','单腿风险','压力后','状态']} rows={list.map(r=>[
    route(r),time(r.settle),value(r.fundBp),n(r.basisBp),n(r.widthBp),value(r.netBp),n(r.basisRisk),n(r.legRisk),value(r.stress),stale?'已过期':r.count?'通过 '+Math.min(r.count,3)+'/3':r.status])}/>
   <small>1 bp = 0.01%，按单腿名义计算。按下一次结算计收付，基差假设不变。净值扣除两边盘口、每笔手续费 6 bp 和额外滑点 2 bp。</small>
   <details><summary>价格波动如何影响入场</summary>
    <p>按两所同步的 60 个一分钟收益估计风险。基差风险取 10 bp、持有期两倍波动估计和同长度历史最大不利变化中最大值。单腿风险取两边较大一分钟绝对涨跌的第 95 百分位，模拟一腿滞后。</p>
    <p>预计资金收入打七五折，再扣交易成本和两项风险。距结算 2–30 分钟、扣费后至少 10 bp、压力后仍为正，连续通过三次才模拟开仓。极端跳价可能超过该估计。</p>
   </details>
  </section>
  <Opportunity data={s.observation}/>
  <section><h3>本地模拟持仓与损益 · USDT</h3>
   {p?<><b>{route(p)}　{p.qty} 枚　已成交 {p.slices} 批　结算 {time(p.settle)}</b>
    <Grid labels={['腿','入场均价','预计平仓均价','估值时间']} rows={[[venues[p.long]+' 多',p.buy,p.closeLong,time(p.markAt)],[venues[p.short]+' 空',p.sell,p.closeShort,time(p.markAt)]]}/>
    <p>价差 {value(p.gross)}　预估资金费 {n(p.forecast,4)}　手续费与滑点 {n(p.fee+p.slippage,4)}　当前净损益 {value(p.net)}　最差单腿 {n(p.worstLeg*100)}%</p></>:<p>当前空仓，等待连续通过风险检查。</p>}
   <div className="ab-grid">{[['已平仓',a.total],['胜率',a.total?n(100*a.won/a.total,1)+'%':'—'],['累计净损益',value(a.pnl)],['累计手续费',n(a.fees)],['最大回撤 · U',n(a.dd)]].map(([k,v])=><div className="ab-stat" key={k}><small>{k}</small><strong>{v}</strong></div>)}</div>
   <small>按轮询盘口估计平仓损益。组合亏损达单腿名义 1%、任一腿亏损达 4%、费率反转、压力不通过或结算后 30 秒触发退出。资金费按结算前最近预估计入，超过 60 秒无更新按零暂记。模拟成交无法保证真实成交。</small>
   <Grid labels={['退出时间','方向','价差损益','估算资金费','手续费','滑点','净收益','最差浮亏','退出原因']} rows={a.closed.map(x=>[new Date(x.exit).toLocaleString(),route(x),n(x.gross,4),x.uncertain?'缺失':n(x.funding,4),n(x.fee,4),n(x.slippage,4),value(x.net),n(x.worst,4),x.reason])}/>
   <details><summary>每日统计 · 北京时间</summary><Grid labels={['日期','连续通过次数','平仓','净损益']} rows={Object.entries(a.days).reverse().map(([day,v])=>[day,v.signals,v.count,value(v.net)])}/></details>
  </section>
  <section><h3>资金费率绝对值排行 · 前 20</h3>
   <Grid labels={['合约','交易所','预估费率','下次结算','收取方']} rows={s.ranking.map(r=>[r.coin+'USDT',venues[r.ex],n(r.rate/100,5)+'%',time(r.when),r.rate<0?'多头':r.rate>0?'空头':'—'])}/>
   <small>合约按同名基础币匹配，交易所指数、保证金与结算周期可能不同。高费率不代表可盈利。</small>
  </section>
 </>;
}
