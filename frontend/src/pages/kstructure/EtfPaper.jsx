import React,{useEffect,useMemo,useState} from 'react';
import StructureChart from './StructureChart';
import history from './etf-history.json';
import {simulate,versions,localTime} from './etf.mjs';

const pct=x=>(x*100).toFixed(2)+'%';
const usd=x=>'$'+x.toFixed(2);
const day=t=>new Date(t).toISOString().slice(0,10);
function read(key){
 try{
  const a=JSON.parse(localStorage.getItem(key));
  if(a?.money>=10&&typeof a.started==='string')return a;
 }catch{}
 return null;
}
export default function EtfPaper({sym}){
 const version=versions[sym],key='ks.etf.'+sym+'.'+version;
 const [account,setAccount]=useState(()=>read(key));
 const [live,setLive]=useState(!!account),[amount,setAmount]=useState('1000');
 const [feed,setFeed]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const [tick,refresh]=useState(0),[focus,locate]=useState(null);
 const [archive,setArchive]=useState('');
 useEffect(()=>{
  const sync=e=>{if(!e.key||e.key===key)setAccount(read(key))};
  window.addEventListener('storage',sync);
  return ()=>window.removeEventListener('storage',sync);
 },[key]);
 useEffect(()=>{
  if(!live)return;
  const ctrl=new AbortController();
  setBusy(true);setError('');
  fetch('/api/structure/etf?symbol='+sym,{signal:ctrl.signal,cache:'no-store'})
   .then(async r=>{
    const v=await r.json();
    if(!r.ok||v.symbol!==sym||!v.bars?.length)throw Error();
    if(!ctrl.signal.aborted)setFeed(v);
   }).catch(()=>{if(!ctrl.signal.aborted){setFeed(null);setError('联网日线不可用，模拟暂停。可重试或查看历史回测。')}})
   .finally(()=>{if(!ctrl.signal.aborted)setBusy(false)});
  const timer=setInterval(()=>refresh(x=>x+1),300000);
  return ()=>{ctrl.abort();clearInterval(timer)};
 },[live,sym,tick]);
 const stale=feed&&Date.now()-Date.parse(feed.bars.at(-1)[0])>5*86400000;
 const rows=live?feed?.bars:history[sym];
 const money=live&&account?account.money:+amount;
 const valid=Number.isFinite(money)&&money>=10&&money<=1e8;
 const start=live?(account?.started||'9999'):null;
 const result=useMemo(()=>rows&&valid?simulate(sym,rows,money,start):null,[rows,money,start,valid,sym]);
 const base=useMemo(()=>rows&&valid?simulate(sym,rows,money,start,true):null,[rows,money,start,valid,sym]);
 const bars=useMemo(()=>rows?.map(([date,o,h,l,c])=>[Date.parse(date),o,h,l,c]),[rows]);
 useEffect(()=>{
  if(!live||!account||!result||!rows?.length)return;
  let active=true;
  setArchive('正在保存模拟快照…');
  const body={symbol:sym,version,started:account.started,money,date:rows.at(-1)[0],nav:result.nav,orders:result.orders};
  fetch('/api/structure/etf/archive',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),keepalive:true})
   .then(r=>{if(!r.ok)throw Error();if(active)setArchive('模拟快照已归档至后端')})
   .catch(()=>{if(active)setArchive('归档失败，请刷新日线重试')});
  return ()=>{active=false};
 },[live,account,result,rows,sym,version,money]);
 function toggle(){
  if(account&&!window.confirm('清除本浏览器 '+sym+' 模拟起点？已归档的后端快照会保留。'))return;
  try{
   const next=account?null:{money,started:localTime(Date.now())};
   if(next)localStorage.setItem(key,JSON.stringify(next));else localStorage.removeItem(key);
   setAccount(next);locate(null);setError('');
  }catch{setError('浏览器无法保存模拟账户，请允许本地存储。')}
 }
 const show=!live||account;
 return <div className="ks-paper">
  <section>
   <header><h3>{sym} · {version}　{sym==='SPY'?'趋势与三连跌反弹':'趋势、反弹与高位防御'}</h3>
    <div className="ks-tools">{['历史回测','本地模拟'].map((t,i)=><button key={i} aria-pressed={live===!!i} onClick={()=>{setLive(!!i);locate(null);setError('')}}>{t}{i&&account?' · 已启用':''}</button>)}</div>
   </header>
   <div className="ks-tools">
    <label>本金 USD　<input type="number" min="10" max="100000000" disabled={!!(live&&account)} value={live&&account?money:amount} onChange={e=>{setAmount(e.target.value);locate(null)}}/></label>
    {live&&<><button disabled={busy} onClick={()=>refresh(x=>x+1)}>{busy?'更新中…':'刷新日线'}</button>
     <button disabled={!account&&(!valid||!rows||stale||busy)} onClick={toggle}>{account?'清除模拟账户':'启动本地模拟'}</button></>}
   </div>
   {!valid&&<p className="warn">本金范围为 10 至 1 亿美元。</p>}
   {live&&<><small>Yahoo Finance · 纽约时间 17 点后纳入当日日线。按启动后首个可用开盘价开始模拟，成交在当日完整日线发布后显示。{account&&' 启动时间 '+account.started+'（纽约）'}</small>
    <small>本浏览器保存本金与起点。打开模拟页时按复权数据重算并归档成交快照，历史修订可能改变结果。未接入券商。</small>
    {account&&<small className={archive.includes('失败')?'warn':''}>{archive}</small>}
    {error&&<p role="alert" className="warn">{error}</p>}
    {stale&&<p className="warn">行情已超过 5 天未更新，仅显示旧记录。</p>}</>}
   {!live&&<small>2020-07-01 至 2026-04-28 · 冻结研究数据 · 期末按收盘清仓 · 5 分钟行情计算回撤</small>}
   <small>单边成本 0.05% · 0.001 股精度 · 最低买入 1 美元 · 不计税费和闲置利息</small>
   <details><summary>查看调仓规则</summary>
    <p>收盘低于 50 日均线且该均线低于 10 个交易日前时空仓。连续三天下跌且收在 5 日均线下时允许反弹持仓，收复 5 日线或满 5 个交易日后恢复常规判断。</p>
    {sym==='QQQ'&&<p>收盘低于 20 日线、近 5 日触及 20 日最高价且收破此前 5 日最低价时启动额外防御。收复 20 日线解除。反弹信号优先。</p>}
    <p>收盘确认，下一交易日开盘全仓买入或清仓。同向持仓不重复下单。联网模拟按日内先高后低估算回撤，可能偏高。</p>
   </details>
  </section>
  {result&&<>
   {live&&!stale&&<section><header><h3>{rows.at(-1)[0]} 收盘 · {usd(rows.at(-1)[4])}</h3><strong>下一交易日目标　{result.signal.long?'持有 100%':'空仓'} · {result.signal.reason}</strong></header></section>}
   {show&&<div className="ks-metrics">{[
    ['账户净值',usd(result.nav)],['累计收益',pct(result.nav/money-1)],
    [live?'当前持仓':'年化收益',live?result.q.toFixed(3)+' 股':pct(result.cagr)],
    ['最大回撤',pct(result.dd)],[live?'同期持有收益':'持有年化',pct(live?base.nav/money-1:base.cagr)]
   ].map(([label,value])=><section key={label}><small>{label}</small><b>{value}</b></section>)}</div>}
   <StructureChart key={String(live)} etf coin={sym} archive={bars} orders={result.orders} label={version+' · 日线'} focus={focus}/>
   {show&&<section><header><h3>成交记录 · {result.orders.length} 次</h3><small>可用现金 {usd(result.cash)}　点击日期定位 K 线</small></header>
    <div className="ks-scroll" style={{maxHeight:360}}><table><thead><tr>{['纽约日期','方向','复权价','股数','成本','依据'].map(k=><th key={k}>{k}</th>)}</tr></thead>
     <tbody>{result.orders.slice().reverse().map((o,i)=><tr key={i}><td><button onClick={()=>locate({...o})}>{day(o.time)}</button></td><td className={o.qty>0?'up':'loss'}>{o.side}</td><td>{usd(o.price)}</td><td>{Math.abs(o.qty).toFixed(3)}</td><td>{usd(o.fee)}</td><td>{o.reason}</td></tr>)}</tbody>
    </table>{!result.orders.length&&<small>暂无成交，等待符合条件的完整日线。</small>}</div>
   </section>}
  </>}
 </div>
}
