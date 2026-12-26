import React,{useState,useEffect} from 'react';

const fmt=(v,d=4)=>v==null?'—':Number(v).toFixed(d);
const date=t=>new Date(t).toLocaleString('zh-CN',{hour12:false});
const venue={okx:'OKX',bitget:'Bitget'};
const direction=l=>venue[l.exchange]+' '+l.coin+(l.d>0?' 多':' 空');
const profit=v=><b className={v>=0?'ab-green':'ab-red'}>{fmt(v)}</b>;

export default function PairLocal({n,Signal,request}){
 const pair=n==='A1';
 const [exchange,choose]=useState('okx'),[period,change]=useState('15m'),[coin,pick]=useState('BTC');
 const [data,set]=useState(null),[error,fail]=useState('');
 const query=new URLSearchParams({name:n,exchange,period,coin}).toString();
 useEffect(()=>{
  let active=true,timer;
  async function poll(){
   try{
    const result=await request('local?'+query,{signal:AbortSignal.timeout(8000)});
    if(active){set({query,result});fail('')}
   }catch{if(active)fail('本地模拟读取失败，请检查后端版本和连接。')}
   if(active)timer=setTimeout(poll,10000)
  }
  poll();return ()=>{active=false;clearTimeout(timer)}
 },[query,request]);
 const x=data?.query===query?data.result:null;
 const p=x?.position,m=x?.mark,c=x?.config;
 return <>
  <section>
   <div className="ab-row"><h3>{pair?'ETH / BTC 配对':'OKX / Bitget 资金费'} · 本地模拟</h3>
    <div className="ab-actions">{pair?<><select aria-label="模拟交易所" value={exchange} onChange={e=>choose(e.target.value)}><option value="okx">OKX</option><option value="bitget">Bitget</option></select>
    <select aria-label="模拟周期" value={period} onChange={e=>change(e.target.value)}>{['5m','15m','1h'].map(k=><option key={k}>{k}</option>)}</select></>:
    <select aria-label="模拟币种" value={coin} onChange={e=>pick(e.target.value)}><option>BTC</option><option>ETH</option></select>}</div>
   </div>
   <small>后台独立模拟 {pair?6:2} 组，切换仅查看对应账本。无需 API Key，不向交易所下单。</small>
   {(error||x?.error)&&<p className="ab-red" role="alert">{error||x.error}</p>}
   {c?<><Signal s={x.signal} pair={pair} config={c}/>
    <small>双腿总名义 {c.cap} U · 单边手续费 {c.fee} bp · 滑点 {c.slip} bp · 最低净优势 {c.edge} bp · 止损 {c.loss}%。按买一卖一估算，未模拟合约取整、深度、延迟或强平。{pair?'首次启动后等下一根收盘信号，不计资金费。':'资金费以结算前一分钟内最后一次费率与中间价估算，缺失时暂计零。'}</small></>:!error&&!x?.error&&<p>等待后台首次采样…</p>}
  </section>
  {c&&<>
   <section>
    <div className="ab-row"><h3>本地持仓与盈亏 · USDT</h3><small>开始于 {date(x.started)}</small></div>
    <div className="ab-grid">
     <div className="ab-stat"><small>平仓 / 胜率</small><strong>{x.count} / {x.count?fmt(100*x.wins/x.count,1)+'%':'—'}</strong></div>
     <div className="ab-stat"><small>已实现净收益</small><strong>{profit(x.net)}</strong></div>
     <div className="ab-stat"><small>当前平仓估算净收益</small><strong>{m?profit(m.net):'—'}</strong></div>
    </div>
    {p?<><small>开仓 {date(p.opened)}　{!pair&&('结算 '+date(p.settle)+' · '+(p.settled?'已计资金费 '+(p.missing?'缺失暂记 0':fmt(p.funding)):'预计资金费 '+fmt(p.estimate)+'（未计入浮盈）'))}</small>
    <div className="ab-legs">{p.legs.map((l,i)=><div className="ab-leg" key={i}><b>{direction(l)}</b><p>数量 {fmt(l.qty,8)}　开仓价 {l.entry}　估算平仓价 {m.exits[i]}</p></div>)}</div></>:<small>本组模拟空仓</small>}
    {!!x.missing&&<small>有 {x.missing} 笔平仓缺少资金费估值。</small>}
   </section>
   <section><h3>最近模拟平仓</h3>
    {!x.trades.length?<small>暂无平仓记录</small>:<div className="ab-scroll"><table>
     <thead><tr>{['开仓','平仓','双腿','价差收益','估算资金费','手续费','滑点','净收益','原因'].map(h=><th key={h}>{h}</th>)}</tr></thead>
     <tbody>{x.trades.map(r=><tr key={r.closed}><td>{date(r.opened)}</td><td>{date(r.closed)}</td><td>{r.legs.map(direction).join(' / ')}</td><td>{fmt(r.gross)}</td><td>{pair?'未计':r.missing?'缺失':fmt(r.funding)}</td><td>{fmt(r.fee)}</td><td>{fmt(r.slip)}</td><td>{profit(r.net)}</td><td>{r.reason}</td></tr>)}</tbody>
    </table></div>}
   </section>
  </>}
 </>
}
