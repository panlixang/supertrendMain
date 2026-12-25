import StructureChart from './StructureChart';
﻿import WaveMonitor from './WaveMonitor';
import React, {useEffect, useRef, useState} from 'react';

function describe(s){
  if(s?.status&&(s.long||s.short))return s.long?'E 点做多':'E 点做空';
  if(s?.long)return '多头突破';
  if(s?.short)return '空头扫损';
  if(s?.extra)return '补充'+direction(s.extra)+(s.extra.heavy?' · 巨量待确认':' · 收缩突破');
  if(s?.confirmed!=null)return s.confirmed?'巨量确认通过':'巨量确认取消';
  return s?.status||'等待信号';
}
function protection(flags){
  return flags?.length?'减半 · '+flags.join('、'):'';
}
const fmt=(v,d=2)=>Number.isFinite(v)?v.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const pct=v=>Number.isFinite(v)?fmt(v*100)+'%':'—';
const time=t=>t?new Date(t).toISOString().slice(0,19).replace('T',' '):'—';
const tone=v=>v>0?'up':v<0?'loss':'';
const direction=p=>p?(p.d>0?'多头':'空头'):'空仓';
function equity(b,q){
  const p=b.position;
  return p?b.cash+p.d*p.qty*(q?.price-p.entry):b.cash;
}
function exportData(a,version,coin){
  const el=document.createElement('a');
  el.href=URL.createObjectURL(new Blob([JSON.stringify(a,null,2)],{type:'application/json'}));
  el.download=coin+'-'+version+'-'+Date.now()+'.json';
  el.click();setTimeout(()=>URL.revokeObjectURL(el.href),1000);
}

function Companion({wave}){
  const [state,setState]=useState('同步中');
  useEffect(()=>{
    let active=true,timer;
    async function sync(){
      try{
        const res=await fetch(wave?'/api/eth-v14-paper':'/api/btc-wave-paper',
          {cache:'no-store',signal:AbortSignal.timeout(10000)});
        if(!res.ok)throw Error();
        const a=await res.json();
        const stale=a.error||!a.tick||Math.abs(Date.now()-a.tick.at)>45000;
        const running=a.enabled?'已启用':a.actual.position||a.theory.position?'仅管理持仓':'已停止';
        if(active)setState(running+' · 报价账'+direction(a.actual.position)+(stale?' · 等待行情':''));
      }catch{
        if(active)setState('暂时无法读取状态');
      }
      if(active)timer=setTimeout(sync,10000);
    }
    sync();
    return ()=>{active=false;clearTimeout(timer)};
  },[wave]);
  return <small>另一账户　{wave?'ETH V14-A':'BTC 浪形结构 V6-A'}　{state}</small>;
}

export default function V6Paper({v14=false,wave=false}){
  const [focus,locate]=useState(null),chart=useRef(null);
  const coin=wave?'BTC':'ETH';
  const version=wave?'TFM-V6-A':v14?'V14-A':'V6-C';
  const endpoint=wave?'/api/btc-wave-paper':v14?'/api/eth-v14-paper':'/api/eth-v6-paper';
  const [a,setA]=useState(null),[error,setError]=useState(''),[note,setNote]=useState('');
  const [book,setBook]=useState('actual'),[busy,setBusy]=useState(false),[page,setPage]=useState(0);
  const [amount,setAmount]=useState('10000');
  const serial=useRef(0);
  async function request(body){
    const id=++serial.current;
    try{
      const res=await fetch(endpoint,{cache:'no-store',signal:AbortSignal.timeout(12000),
        ...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
      if(!res.headers.get('content-type')?.includes('application/json'))throw Error('请检查 '+version+' 模拟服务是否已启动');
      const data=await res.json();
      if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'模拟账户请求失败');
      if(id===serial.current){setA(data);setError('')}
    }catch(e){if(id===serial.current)(body?setNote:setError)(e.message)}
  }
  useEffect(()=>{
    if(busy)return;
    request();
    const timer=setInterval(()=>request(),5000);
    return ()=>{clearInterval(timer);serial.current++};
  },[busy]);
  async function act(action){
    if(busy)return;
    if(action==='reset'&&!window.confirm('清空 '+version+' 两本模拟账与全部成交记录？其他账户不受影响。'))return;
    if(action==='flat'&&!window.confirm('停止新开仓并按最新行情平掉 '+version+' 两本模拟账的持仓？'))return;
    setBusy(true);setNote('');
    try{await request({action,revision:a.revision,amount:action==='reset'?Number(amount):null});setPage(0)}
    finally{setBusy(false)}
  }
  if(!a)return <section role="status">{error||'正在连接 '+version+' 模拟账户…'}</section>;
  const q=a.tick,s=a.signal,b=a[book],p=b.position,nav=equity(b,q),gain=nav/a.initial-1;
  const positions=a.actual.position||a.theory.position;
  const stale=error||a.error||(!q?'正在同步 '+coin+'USDT 行情':Math.abs(Date.now()-q.at)>45000?'行情已过期，等待恢复':'');
  const closed=b.orders.filter(x=>Number.isFinite(x.net));
  const pages=Math.max(1,Math.ceil(b.orders.length/10)),index=Math.min(page,pages-1);
  const signal=describe(s);
  const extra=p?.module==='补充';
  const setup=b.wait||s?.extra;
  return <div className="ks-paper">
    <section>
      <header><div className="ks-title"><h3>{coin}USDT 永续 · {v14||wave?version:'V6-C × 1.5'}</h3>
        <strong>{stale?'行情暂停':a.enabled?'模拟运行中':positions?'仅管理持仓':'已停止'}</strong></div>
        <div className="ks-tools">
          <button aria-pressed={a.enabled} disabled={busy||!!stale||a.enabled} onClick={()=>act('start')}>启动模拟</button>
          <button disabled={busy||!a.enabled} onClick={()=>act('stop')}>停止新开仓</button>
          <button disabled={busy||!!stale||!positions} onClick={()=>act('flat')}>平仓并停止</button>
        </div>
      </header>
      <p>仅模拟 · 服务器共享账户 · 关闭页面后由后台继续处理 · 时间均为 UTC</p>
      {(wave||v14)&&<Companion wave={wave}/>}
      {(wave||v14)&&<p>ETH V14-A 与 BTC 浪形结构可同时运行，资金、持仓、开关分别管理。切换页签不会停止策略。</p>}
      {wave&&<p>15 分钟 ABCDE · 5 分钟同向确认 · 等幅止盈 · 四连亏后保留计划仓位的 25%</p>}
      {v14&&<p>主策略优先，补充仓位独立减仓。旧版账户的启停与持仓互不影响，如只跑新版，请分别检查旧版开关。</p>}
      <small>买一 {fmt(q?.bid)}　卖一 {fmt(q?.ask)}　报价 {time(q?.at)}　下一检查 {time(a.last?(Math.floor(a.last/900000)+1)*900000:0)}　超时信号 {a.missed}</small>
      {(stale||note)&&<p className="warn" role="alert">{note||stale}</p>}
      <details><summary>交易规则与历史研究表现</summary>
        {wave?<><p>仅交易 BTCUSDT 永续，按已收盘 K 线确认 E 点。主浪起点止损，从 E 点投射前一主浪等幅目标，无固定到期。每 5 分钟检查已收盘高低点，报价账还会轮询盘口。</p>
        <p>初始风险预算 1%，名义上限 100%。外收缩、扩张七浪、周期命中各减半，叠加相乘。每本账按平仓净盈亏独立累计多空连亏，连续至少 4 笔亏损后保留计划仓位的 25%，首次非亏损平仓后恢复。单边费用 0.05%，另计资金费。</p>
        <small>BTC 历史研究 · 2020-07-01 至 2026-11-30 之前 · 年化 20.99% · 最大回撤 11.01% · 1074 笔。四连亏参数经历史筛选，历史表现不代表未来收益。模型 {a.model}</small></>:<>
        <p>多头按整点放量突破开仓，过滤 30 日效率比低于 −0.2 的行情。30 日振幅不超过 18% 时保留原仓位的 20%。开仓后 30 分钟检查最大浮亏，达到 0.7R 退出，最长持仓 48 小时。</p>
        <p>空头按 15 分钟扫损反转，目标为箱体中点，风险预算 0.75%，本金上限 75%，最长 24 小时。多头优先。1R 为小时 ATR14 的 1.5 倍。单边费用 0.05%，另计资金费。</p>
        {v14?<><p>主策略遇突破过深，或异常放量、大振幅并出现衰竭特征时，风险与仓位上限减半，两个条件同时满足只减一次。</p>
        <p>补充策略在 10、30、60 小时均线收缩后，顺向放量突破 20 小时区间入场。量比达到 3 倍需等 15 分钟收盘确认。近 30 天至少 5 次同向突破且 24 小时平均推进不大于零时，风险预算从 0.25% 降至 0.125%，仓位上限从 25% 降至 12.5%。</p>
        <p>补充多空均设 1R 盘中止损、2R 小时收盘跟踪，最长持有 48 小时，主信号到来时让位。</p>
        <small>ETH 扩展回测 · 2020-07-01 至 2026-11-30 之前 · 年化 21.80% · 最大回撤 13.26% · 胜率 35.64% · 1055 笔。历史逐季训练、逐年校准，模拟使用固定快照 {a.model}。历史表现不代表未来收益。</small></>:<small>研究期 2024-01 至 2026-11　年化 30.40%　最大回撤 10.52%　Calmar 2.89　330 笔。2024 缺资金费。历史按季度更新，模拟固定模型 {a.model}。历史表现不代表未来收益。</small>}</>}
      </details>
    </section>
    <section>
      <header><div className="ks-tabs">{[['actual','报价账'],['theory','理论账']].map(([k,label])=>
        <button key={k} aria-pressed={book===k} onClick={()=>{setBook(k);setPage(0);locate(null)}}>{label} · {direction(a[k].position)} {fmt(equity(a[k],q))}</button>)}</div>
        <button onClick={()=>exportData(a,version,coin)}>导出两本账</button></header>
      <p>{book==='actual'?'买入取卖一，卖出取买一，行情延迟超过两分钟不补开。':'按周期开盘或止盈止损触发价模拟，恢复后可补算。'}</p>
      <div className="ks-metrics">
        {[['权益 USDT',fmt(nav)],['累计收益',pct(gain),tone(gain)],['浮动盈亏',fmt(nav-b.cash),tone(nav-b.cash)],
          ['已平仓',closed.length+' 笔'],['净胜率',pct(closed.filter(x=>x.net>0).length/closed.length)]].map(([k,v,c])=>
          <div key={k}><small>{k}</small><b className={c}>{v}</b></div>)}
      </div>
      {wave&&<p>当前连亏 {b.streak} 笔　{b.streak>=4?'下一笔保留计划仓位 25%':'下一笔按结构计算仓位'}</p>}
      <small>初始资金 {fmt(a.initial)} USDT　成交费 {fmt(b.orders.reduce((v,x)=>v+x.fee,0))} USDT</small>
      <details><summary>重置 {version} 账户</summary>
        <div className="ks-tools"><label>初始 USDT <input type="number" min="10" max="1000000000" value={amount} onChange={e=>setAmount(e.target.value)}/></label>
        <button disabled={busy||a.enabled||!!positions||!(+amount>=10&&+amount<=1e9)} onClick={()=>act('reset')}>清空并重置</button></div>
        <small>需先停止并清空持仓。此操作会删除 {version} 两本账的成交记录。</small></details>
    </section>
    {!document.body.dataset.v6Only&&<div ref={chart}><StructureChart key={book} coin={coin} orders={b.orders} position={p} label={book==='actual'?'本地模拟 · 报价账':'本地模拟 · 理论账'} focus={focus}/></div>}
    {wave&&<WaveMonitor account={a} book={book}/>}
    <div className="ks-grid">
      <section><header><h3>持仓 · {direction(p)}</h3><span>{time(p?.time)}</span></header>
        {p?<>{wave&&<p>执行倍率 {pct(p.weight)}　{protection(p.flags)} {p.before>=4?' · 连亏降仓':''}</p>}{v14&&<p>{p.module}　风险预算 {pct(p.risk)}　{protection(p.flags)}</p>}<p>{fmt(p.qty,wave?7:5)} {coin}　入场 {fmt(p.entry)}　止损 {fmt(p.stop)}　{wave?'等幅目标 '+fmt(p.target):extra?'跟踪线 '+fmt(p.trail??p.entry-2*p.d*p.r):p.d<0?'目标 '+fmt(p.target):'保护线 '+fmt(p.entry-.7*p.r)}</p>
        <small>{!wave&&'到期 '+time(p.due)}　已付资金费 {fmt(p.funding,4)}　{!wave&&!extra&&p.d>0&&(a.last<p.time+1800000?'浮亏检查 '+time(p.time+1800000):'已完成早期检查')}</small></>:
        <p>{b.wait?'等待 '+time(b.wait.origin+900000)+' 收盘确认，突破位 '+fmt(b.wait.edge):a.enabled?'按已收盘的 K 线判断，符合条件时自动模拟开仓。':'启动后从下一个 15 分钟边界开始检查。'}</p>}
        <small>理论账按完整 K 线判断，报价账使用轮询盘口及已收盘高低点，实际可成交量和滑点可能不同。</small>
      </section>
      <section><header><h3>{signal}</h3><span>{time(s?.time)}</span></header>
        {v14&&setup&&<p>补充{direction(setup)} · 同向样本 {setup.events} 次 · 平均推进 {fmt(setup.push)} ATR　{protection(setup.flags)}</p>}
        {v14&&!!s?.flags?.length&&<p>{protection(s.flags)}</p>}
        {wave?<>{s?.legs?<><p>{s.form} · 外区间{ s.outer } · {protection(s.flags)||'无结构减仓'}</p>
          <small>{s.legs.map((v,i)=>'ABCDE'[i]+' '+fmt(v)).join('　')}<br/>止损 {fmt(s.stop)}　目标 {fmt(s.target)}</small></>:<p>每个整点及 15、30、45 分检查浪形。最近报价与成交记录独立于 ETH。</p>}</>:<>
        <p>30 日效率比 {fmt(s?.er,3)}　振幅 {pct(s?.width)}</p>
        <small>4 小时效率比 {fmt(s?.efficiency,3)}　箱体中点 {fmt(s?.mid)}　1R {fmt(s?.r)}</small></>}
      </section>
    </div>
    <section>
      <header><h3>模拟成交 · {b.orders.length}</h3><div className="ks-tools">
        <button disabled={!index} onClick={()=>setPage(index-1)}>上一页</button>{index+1} / {pages}
        <button disabled={index+1>=pages} onClick={()=>setPage(index+1)}>下一页</button>
      </div></header>
      <div className="ks-scroll"><table><thead><tr>{['时间 UTC','操作','原因','成交价','数量 '+coin,'手续费','资金费','滑点 bp','净盈亏'].map(x=><th key={x}>{x}</th>)}</tr></thead>
      <tbody>{b.orders.slice(10*index,10*index+10).map((x,i)=><tr key={i}>
        <td>{document.body.dataset.v6Only?time(x.time):<button onClick={()=>{locate({...x});chart.current?.scrollIntoView()}}>{time(x.time)}</button>}</td><td>{x.side}</td><td>{x.module&&x.module+' · '}{x.reason}{wave&&<small> · {pct(x.weight)}{x.before>=4?' 连亏降仓':''}</small>}{!!x.flags?.length&&<small>　{protection(x.flags)}</small>}</td><td>{fmt(x.price)}</td><td>{fmt(x.qty,wave?7:5)}</td>
        <td>{fmt(x.fee,4)}</td><td>{fmt(x.funding,4)}</td><td>{fmt(x.slippage)}</td><td className={tone(x.net)}>{fmt(x.net)}</td>
      </tr>)}</tbody></table></div>
      {!b.orders.length&&<p>尚无模拟成交</p>}
      <details><summary>最近 24 次信号检查</summary>{a.audit.slice(0,24).map(x=><div className="ks-row" key={x.time}>
        <span>{time(x.time)}</span><span>{describe(x)} {protection(x.extra?.flags||x.flags)}</span><span>{!x.enabled?'已停开':x.late?'迟到':'按时'}</span>
      </div>)}</details>
    </section>
  </div>;
}
