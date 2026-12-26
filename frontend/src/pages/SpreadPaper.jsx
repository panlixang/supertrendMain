import React,{useEffect,useState} from 'react';

const label={bn:'币安',bg:'Bitget',ok:'OKX'};
const fixed=(n,d=2)=>n==null?'—':Number(n).toFixed(d);
const clock=t=>t?new Date(t).toLocaleTimeString('zh-CN',{hour12:false}):'—';
const route=p=>p.coin+' · '+label[p.long]+' 多 / '+label[p.short]+' 空';
const color=n=><b className={n>0?'ab-green':n<0?'ab-red':''}>{fixed(n,4)}</b>;
function Table({head,rows}){
 return rows.length?<div className="ab-scroll"><table>
  <thead><tr>{head.map(h=><th key={h}>{h}</th>)}</tr></thead>
  <tbody>{rows.map((r,i)=><tr key={i}>{r.map((v,j)=><td key={j}>{v}</td>)}</tr>)}</tbody>
 </table></div>:<small>暂无记录</small>;
}
export default function SpreadPaper(){
 const [data,set]=useState(),[err,fail]=useState('');
 useEffect(()=>{
  let active=true,timer;
  async function poll(){
   try{
    const r=await fetch('/api/arb/spread',{cache:'no-store',signal:AbortSignal.timeout(6000)});
    if(!r.ok)throw Error();
    const d=await r.json();
    if(active){set(d);fail(d.error||'')}
   }catch{if(active)fail('A10 行情请求失败，请检查后端版本和网络。')}
   if(active)timer=setTimeout(poll,2000)
  }
  poll();return ()=>{active=false;clearTimeout(timer)}
 },[]);
 if(!data?.at)return <section>{err||'等待 A10 公开盘口…'}</section>;
 const d=data,p=d.position;
 const warning=err||(Date.now()-d.at>7000?'快照已过期，请勿参考当前报价':d.at-d.source>60000?'全市场行情未就绪，暂停开仓':!d.rows.length?'等待两家同步盘口及足够深度':'');
 const stats=[['全市场可配对币种',d.universe],['同步组合',d.rows.length],['信号 / 放弃',d.signals+' / '+d.skipped],['平仓 / 胜率',d.count+' / '+(d.count?fixed(100*d.wins/d.count,1)+'%':'—')],['已实现净损益 · U',color(d.net)],['手续费 / 滑点 · U',fixed(d.fees,3)+' / '+fixed(d.slip,3)]];
 return <>
 <section>
  <div className="ab-row"><h3>A10　跨所价差回归</h3><small>仅本地模拟 · {clock(d.at)}</small></div>
  {warning&&<b className="ab-red">{warning}</b>}
  <div className="ab-grid">{stats.map(([name,v])=><div className="ab-stat" key={name}><small>{name}</small><strong>{v}</strong></div>)}</div>
  <small>实时五档 · {Object.entries(d.feeds).map(([k,v])=>label[k]+' '+v).join('　')}　｜　跟踪 {d.selected.join('、')||'等待筛选'}</small>
  <div className="ab-leg">{p?<><b>{route(p)}</b>　{clock(p.opened)} 开仓　币量 {p.qty}　浮动净损益 {color(p.mark?.net)} U　{p.exit?'等待退出 · '+p.exit:'持仓中'}<br/>多腿 {p.buy}　空腿 {p.sell}</>:d.pending?'等待下一秒复核 · '+route(d.pending):'空仓 · 等待满足条件的价差'}</div>
  <details><summary>筛选规则、成本和模拟限制</summary>
  <p>每 5 分钟选跨所偏离较大的 8 个币，按秒观察。每腿约 100 U，近 3 分钟取 120 个不重复的同步样本，至少 3 次穿越均值。价差 ≥ 40 bp、方向 Z ≥ 3、扣成本后预计回归空间 ≥ 15 bp 才考虑。1 bp = 0.01%。</p>
  <p>两边时间差 ≤ 500 毫秒，使用五档成交均价。信号后约 1 秒复核，最多一组。回归至入场均值上方 0.5 个标准差、组合亏损达多腿开仓金额 1% 或持仓 30 分钟触发延迟退出。持仓盘口中断 {d.gaps} 次采样，恢复后优先退出。</p>
  <p>每笔手续费 6 bp、滑点 2 bp。避开临近结算，未计实际资金费、单腿拒单、强平及排队。切换页面不停止采集。A10 不使用账户密钥，也不向交易所下单。</p></details>
 </section>
 <section><h3>实时价差 · 按预计净空间排序</h3>
 <Table head={['组合','价差 bp','均值 bp','Z','预计净空间 bp','样本','状态']} rows={d.rows.map(r=>[route(r),fixed(r.spread),fixed(r.mean),fixed(r.z),r.samples<120?'—':fixed(r.edge),r.samples+'/120',r.status])}/>
 </section>
 <section><h3>信号复核</h3><Table head={['时间','组合','信号价差 bp','预计净空间 bp','复核结果']} rows={d.events.map(r=>[clock(r.signal),route(r),fixed(r.spread),fixed(r.edge),r.outcome])}/></section>
 <section><h3>最近模拟平仓</h3><Table head={['平仓时间','组合','持有秒数','毛收益 U','手续费 U','滑点 U','净收益 U','原因']} rows={d.trades.map(r=>[new Date(r.closed).toLocaleString(),route(r),fixed((r.closed-r.opened)/1000,1),fixed(r.gross,4),fixed(r.fee,4),fixed(r.slip,4),color(r.net),r.exit])}/></section>
 </>
}

