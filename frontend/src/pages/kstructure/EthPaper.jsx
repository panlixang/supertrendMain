import StructureChart from './StructureChart';
import React, {useEffect,useRef,useState} from 'react';
import {account,advance,H} from './eth-paper.mjs';
import model from './eth-model.json';

const KEY='ks.eth.sim.v1';
const fmt=(n,d=2)=>Number.isFinite(n)?n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—';
const time=t=>t?new Date(t).toISOString().slice(0,16).replace('T',' '):'—';
const pct=v=>Number.isFinite(v)?fmt(v*100)+'%':'—';
const tone=v=>v<0?'loss':v>0?'up':'';
const endpoint='/api/eth-paper';
function backup(){
  const url=URL.createObjectURL(new Blob([localStorage.getItem(KEY)],{type:'application/json'}));
  const a=document.createElement('a');
  a.href=url;a.download='eth-local-backup.json';a.click();URL.revokeObjectURL(url);
}
function historyStart(rows){
  const i=rows.findIndex(r=>r[0]===Date.parse(model.from));
  return advance(account(),rows,i-1,model,false);
}

export default function EthPaper({visible}){
  const [live,setLive]=useState(account);
  const [demo,setDemo]=useState(null),[practice,setPractice]=useState(false);
  const [error,setError]=useState(''),[amount,setAmount]=useState('10000'),[page,setPage]=useState(0);
  const [busy,setBusy]=useState(false),[notice,setNotice]=useState('');
  const archive=useRef(null),requestId=useRef(0);
  const tick=live.tick;
  const active=live.enabled||!!live.position||!!live.theory?.position;
  const [legacy]=useState(()=>{try{return !!localStorage.getItem(KEY)}catch{return false}});
  async function request(body){
    const id=++requestId.current;
    try{
      const res=await fetch(endpoint,{cache:'no-store',signal:AbortSignal.timeout(10000),
        ...(body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})});
      if(!res.headers.get('content-type')?.includes('application/json'))throw Error('模拟服务不可用，请检查后端版本');
      const data=await res.json();
      if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'模拟账户请求失败');
      if(id===requestId.current){
        setLive(data);
        setError(data.error||(!data.tick?'等待后端行情':Math.abs(Date.now()-data.tick.at)>90000?'行情过期，等待恢复':''));
      }
    }catch(e){if(id===requestId.current)(body?setNotice:setError)(e.message)}
  }
  useEffect(()=>{
    if(!visible||busy)return;
    request();
    const timer=setInterval(()=>request(),5000);
    return ()=>{clearInterval(timer);};
  },[visible,busy]);

  async function enterDemo(){
    try{
      if(!archive.current)archive.current=(await import('./eth-demo.json')).default;
      if(!demo)setDemo(historyStart(archive.current));
      setPractice(true);setPage(0);
    }catch(e){setError(e.message)}
  }
  function step(until){
    let a=demo;
    const rows=archive.current;
    for(let i=(a.last-rows[0][0])/H+1;i<rows.length;i++){
      a=advance(a,rows,i,model);
      if(until==='hour'||(until==='order'&&a.orders.length!==demo.orders.length))break;
    }
    setDemo(a);setPage(0);
  }
  async function action(kind){
    if(busy)return;
    if(kind==='reset'&&!window.confirm('归档并重置服务器共享模拟账户的两本账？'))return;
    if(kind==='flat'&&!window.confirm('平掉服务器两本模拟账的持仓并停止新开仓？'))return;
    setNotice('');setBusy(true);
    try{
      await request({action:kind,revision:live.revision,amount:kind==='reset'?Number(amount):null});
      setPage(0);
    }finally{setBusy(false)}
  }
  const a=practice?demo:live,p=a.position,s=a.signal;
  const price=practice?archive.current[(a.last-archive.current[0][0])/H][1]:tick?.price;
  const value=p?a.cash+p.qty*(price-p.entry):a.cash;
  const finished=practice&&a.last>=Date.parse(model.to);
  const canTrade=!busy&&tick&&Math.abs(Date.now()-tick.at)<45000&&Date.now()<tick.hour+H&&tick.hour===live.last;
  const theory=live.theory;
  const eq=theory&&tick?theory.cash+(theory.position?theory.position.qty*(tick.price-theory.position.entry):0):NaN;
  const pages=Math.max(1,Math.ceil(a.orders.length/10));
  return <div className="ks-paper" hidden={!visible}>
    <section>
      <header><h3>ETHUSDT 永续 · 低风险恢复</h3>
        <div className="ks-tabs">
          <button aria-pressed={!practice} onClick={()=>{setPractice(false);setPage(0)}}>实时模拟</button>
          <button aria-pressed={practice} onClick={enterDemo}>历史演练</button>
        </div>
      </header>
      <p>研究回测　2024-01-01 至 2026-11-30 零点 UTC　·　年化 20.37%　·　最大回撤 14.14%　·　Calmar 1.44　·　221 笔</p>
      <small>研究期按季度训练，2024 年未计资金费。下方账户单独记账，历史收益不代表模拟收益。</small>
    </section>
    <section>
      {practice?<><header><h3>历史演练 · {time(a.last)} UTC</h3>
        <div className="ks-tabs">
          <button disabled={finished} onClick={()=>step('hour')}>推进 1 小时</button>
          <button disabled={finished} aria-pressed="true" onClick={()=>step('order')}>下一笔成交</button>
          <button disabled={finished} onClick={()=>step('end')}>运行到结束</button>
          <button onClick={()=>{setDemo(historyStart(archive.current));setPage(0)}}>重新演练</button>
        </div></header>
        <p>{finished?'演练结束':'2026 年 10–11 月行情，点击「下一笔成交」查看开仓和卖出。'}　演练不影响实时模拟账户。</p>
        {active&&<p className="warn">实时账户仍在运行，切回实时模拟可管理持仓。</p>}</>:
      <><header><h3 className={error?'warn':active?'up':''}>{error?'行情或账户异常':live.enabled?'模拟运行中':active?'仅管理已有持仓':'未启动'} · ETH 1H</h3>
        <div className="ks-tabs">
          <button disabled={busy} onClick={()=>request()}>{busy?'同步中…':'刷新账户'}</button>
          {live.enabled?<button onClick={()=>action('stop')}>停止新开仓</button>:
          <button aria-pressed="true" disabled={!canTrade} onClick={()=>action('start')}>启动模拟下单</button>}
          <button disabled={(!p&&!theory?.position)||!canTrade} onClick={()=>action('flat')}>模拟平仓</button>
        </div></header>
        {(notice||error)&&<p className="warn" role="alert">{notice||error}</p>}
        <p>服务器共享模拟账户 · 仅使用币安公开行情 · 最近报价 {time(tick?.at)} UTC</p>
        <p>买一 {fmt(tick?.bid)}　卖一 {fmt(tick?.ask)}　模型 {live.model||'—'}　错过开仓 {live.missed??0} 次</p>
        <p className="warn">后台运行时可关闭浏览器。实际模拟买入取卖一，卖出取买一，未模拟深度及真实成交。不会发送交易所订单。</p>
        {legacy&&<p>旧浏览器账户已停用，未自动合并。 <button onClick={backup}>导出旧记录</button></p>}
        {theory&&<div className="ks-row">
          <span>理论权益 <b>{fmt(eq)}</b> USDT · {theory.position?'持多':'空仓'}</span>
          <span>报价模拟与理论差额 <b className={tone(value-eq)}>{fmt(value-eq)}</b> USDT</span>
          <span>理论成交 {theory.orders.length} 笔</span>
        </div>}
        <details><summary>最近信号与漏单核对</summary>
          <small>显示触发、持仓或超时的小时，时间为 UTC。两本账分别维护止损，成交价不同可能导致持仓差异。</small>
          {(live.audit||[]).slice(0,24).map(x=><div className="ks-row" key={x.time}>
            <span>{time(x.time)} · 开盘 {fmt(x.opening)}</span><span>{x.missed?'漏单':x.ok?'突破':'未触发'} {x.late?'· 延迟':''}</span>
            <span>报价 {x.actual?'持仓':'空仓'} / 理论 {x.theory?'持仓':'空仓'}</span>
          </div>)}
        </details>
        <details><summary>初始资金与重置</summary><div className="ks-tools">
          <label>初始 USDT　<input type="number" min="10" max="1000000000" value={amount} onChange={e=>setAmount(e.target.value)}/></label>
          <button disabled={active} onClick={()=>action('reset')}>重置模拟账户</button>
        </div></details></>}
    </section>
    <div className="ks-metrics">{[
      ['ETH 价格',fmt(price),'USDT'],['账户权益',fmt(value),'初始 '+fmt(a.initial)],
      ['模拟收益',pct(value/a.initial-1),'已扣成交费及资金费',tone(value-a.initial)],
      ['多头持仓',fmt(p?.qty??0,5),p?'入场 '+fmt(p.entry):'ETH · 空仓'],
      ['跟踪止损',fmt(p?.stop),p?'到期 '+time(p.time+48*H):'按小时收盘确认']
    ].map(([k,v,h,c])=><section key={k}>{k}<b className={c}>{v}</b><small>{h}</small></section>)}</div>
    <section>
      <header><h3>最近收盘信号</h3><span>{time(s?.time)} UTC</span></header>
      {s?<><div className="ks-row"><b className={s.ok?'up':''}>{s.ok?'满足突破条件':'未满足入场条件'}</b>
        <span>风险分位 {pct(s.rank)}　仓位倍率 {pct(s.scale)}　共振 {s.align}/3</span></div>
        <div className="ks-row">{[['6h 振幅',s.width,'≤ 2.5 ATR',s.width<=2.5],['突破幅度',s.depth,'> 0.1 ATR',s.depth>.1],['成交量比',s.volume,'≥ 1.5',s.volume>=1.5]].map(([label,v,target,pass])=>
          <span key={label}>{label}　<b className={pass?'up':''}>{fmt(v,3)}</b>　{target}</span>)}</div></>:<p>等待完整行情，暂不撮合。</p>}
      <details><summary>执行规则与模型版本</summary>
        <p>仅做多。启动后从下次整点起，理论账按开盘价，报价账仅在整点后两分钟内开仓，超时不追单。掉线期间的退出按恢复后报价模拟。正滑点表示成交更差。每边 5 bp，按结算开盘价估算资金费。演练按开盘价成交。</p>
        <p>1h、4h、日线同时收于上升 EMA20 上方时用标准仓位，其余减半。风险分位低于 20% 恢复标准仓位，达到 80% 再减半。初始风险预算 1%，名义金额不超过净值，初始止损 1.5 ATR，最高收盘回撤 3 ATR 或满 48 小时退出。</p>
        <p>冻结 2026 年第四季度 ETH 梯度提升树和历史分位，不自动重训。实时使用最近约 100 天小时线预热，可能与全历史指标略有差异。实时账户保存在后台 SQLite。历史演练仅在浏览器内运行。</p>
      </details>
    </section>
    {visible&&<StructureChart key={String(practice)} coin="ETH" orders={a.orders} position={p} archive={practice?archive.current?.filter(row=>row[0]<=a.last):null} label={practice?'历史演练':'旧版模拟'}/>}
    <section><header><h3>模拟成交 · {a.orders.length} 笔</h3><span>UTC · USDT</span></header>
      {!a.orders.length?<p>暂无成交。可切换到历史演练，逐笔验证相同策略。</p>:
      <><div className="ks-scroll"><table><thead><tr>{['时间','方向','价格','理论价','滑点 bp','信号 UTC','ETH 数量','手续费','资金费','净盈亏','风险分位','仓位倍率','原因'].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{a.orders.slice(page*10,page*10+10).map(o=><tr key={o.time+o.side}><td>{time(o.time)}</td><td className={o.side==='买入'?'up':'loss'}>{o.side}</td><td>{fmt(o.price)}</td><td>{fmt(o.reference??o.price)}</td><td>{fmt(o.slippage)}</td><td>{time(o.signalTime??o.time)}</td><td>{fmt(o.qty,5)}</td><td>{fmt(o.fee)}</td><td>{fmt(o.funding)}</td><td className={tone(o.net)}>{fmt(o.net)}</td><td>{pct(o.rank)}</td><td>{pct(o.scale)}</td><td>{o.reason}</td></tr>)}</tbody></table></div>
      <footer><small>平仓净盈亏含双边手续费和资金费。</small><div><button disabled={!page} onClick={()=>setPage(page-1)}>上一页</button>　{page+1}/{pages}　<button disabled={page+1>=pages} onClick={()=>setPage(page+1)}>下一页</button></div></footer></>}
    </section>
  </div>;
}
