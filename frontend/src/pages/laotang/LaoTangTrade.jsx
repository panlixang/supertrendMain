import React, { useEffect, useRef, useState } from 'react';

const fmt = n => n == null ? '—' : Number(n.toPrecision(8)).toLocaleString('en-US', {maximumFractionDigits: 12});
const stamp = n => n ? new Date(n).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false }) : '—';
const fields = [['cap','名义金额 USDT'],['sl','止损 %'],['tp','TP1 涨跌 %'],['share','TP1 平仓 %']];
const names = ['第一支撑','第二支撑','第一压力','第二压力'];

function Contract({coin, x, api, send, busy}) {
  const [edit, setEdit] = useState(null);
  const p = x.position;
  const locked = !!(x.running || p || x.pending);
  const cfg = edit || x.config;
  const action = (action, extra = {}) => send({action, coin, ...extra});
  function confirmTrade(op, label) {
    const code = (api.paper ? '模拟' : '实盘') + coin;
    const info = op === 'start' ? fields.map(([key,title]) => title+' '+cfg[key]).join(' · ') : '';
    if (window.prompt(api.exchange.toUpperCase()+' · '+label+' '+coin+'/USDT\n'+info+'\n请输入 '+code+' 确认') === code)
      action(op, {confirm:code, ...cfg});
  }
  return <article>
    <header><strong>{coin} / USDT　{fmt(x.last)}</strong>
      <span className={x.running ? 'lt-on' : ''}>{x.pending ? '待核对订单' : x.running ? x.enabled ? '运行中' : '仅管理原仓' : p ? '持仓待恢复' : '已停止'}</span>
    </header>
    <small>北京时间 · {stamp(x.levels?.at)} 版　报价 {stamp(x.updated)}</small>
    <div className="lt-grid">
      {x.levels?.lines.map((n,i) => <div key={i} className={i<2?'lt-support':'lt-pressure'}>
        <small>{names[i]}{x.used.includes(i) ? ' · 已触发' : ''}</small><strong>{fmt(n)}</strong></div>)}
    </div>
    <div className="lt-row">
      {fields.map(([key,title]) => <label key={key}>{title}
        <input type="number" step="any" min={key==='cap'||key==='share'?1:0.01} max={key==='cap'?1000000:99}
          value={cfg[key]} disabled={busy || locked} onChange={e => setEdit({...cfg,[key]:e.target.value})}/>
      </label>)}
      {!locked && <button disabled={busy||!edit} onClick={async()=>{
        if(await action('save',Object.fromEntries(fields.map(([k])=>[k,Number(cfg[k])]))) ) setEdit(null);
      }}>保存参数</button>}
    </div>
    {p && <p className="lt-held">{p.d===1?'多':'空'} · {p.level}　入场 {fmt(p.entry)}　剩余 {fmt(Number(p.size)*Number(p.unit))} {coin}<br/>
      策略止损 {fmt(p.sl)}　开仓附带止损 {p.stop}　TP1 {p.part ? p.taken?'已减仓':fmt(p.tp) : '对侧优先'}　固定全平 {fmt(p.target)}　锁定版本 {stamp(p.at)}</p>}
    {x.error && <p className="lt-notice" role="alert">{x.error}</p>}
    {x.pending && <p>待核对 · {x.pending.reason} · {x.pending.client}</p>}
    <fieldset className="lt-row" disabled={busy}>
      {!locked && <>
        <button onClick={()=>action('preview')}>刷新点位</button>
        <button disabled={!!edit||!api.exchange} className={api.paper?'lt-on':'lt-danger'} onClick={()=>confirmTrade('start','启动')}>启动{api.paper?'模拟':'实盘'}</button>
        <button onClick={()=>window.confirm('移除 '+coin+' 和本页该品种记录？') && action('remove')}>移除</button>
      </>}
      {x.running && x.enabled && <button onClick={()=>action('stop')}>停止开仓</button>}
      {api.exchange && !x.running && (p || x.pending || x.error) && <>
        <button onClick={()=>action('review')}>核对成交</button>
        {p && !x.pending && <button onClick={()=>confirmTrade('resume','恢复仅管理原仓')}>恢复管理</button>}
        <button onClick={()=>confirmTrade('clear','已在交易所核对空仓及撤单，清理本地记录')}>核对空仓并清理</button>
      </>}
      {api.exchange && p && !x.pending && <button className="lt-danger" onClick={()=>confirmTrade('flat','市价平仓并停止')}>全部平仓</button>}
    </fieldset>
    {!!x.orders.length && <details><summary>最近成交 · {x.orders.length}</summary>
      {x.orders.map(o=><div key={o.id+o.time}>{stamp(o.time)}　{o.exchange} {o.paper?'模拟':'实盘'}　{o.side} {o.reason}　{fmt(o.qty)} @ {fmt(o.price)}</div>)}
    </details>}
  </article>;
}

export default function LaoTangTrade() {
  const [api,setApi] = useState({coins:{},paper:true});
  const [exchange,setExchange] = useState('okx');
  const [paper,setPaper] = useState(true);
  const [ticker,setTicker] = useState('BTC');
  const [busy,setBusy] = useState(false);
  const [err,setErr] = useState('');
  const [offline,setOffline] = useState('');
  const token = useRef(null);
  const seq = useRef(0);
  async function send(body) {
    const id = ++seq.current;
    if(body){ setBusy(true); setErr(''); }
    try {
      const r = await fetch('/api/laotang/trade',{
        method:body?'POST':'GET', cache:'no-store',
        headers:{'Content-Type':'application/json','X-Structure-Token':token.current?.value || ''},
        body:body?JSON.stringify({...body,session:api.session}):undefined
      });
      const data = await r.json();
      if(!r.ok) throw Error(typeof data.detail==='string'?data.detail:'交易服务异常');
      if(id===seq.current) {setApi(data);setOffline('');}
      return true;
    } catch(e) {
      if(id===seq.current) (body?setErr:setOffline)(e.message || '连接失败');
      return false;
    } finally {if(body)setBusy(false);}
  }
  useEffect(()=>{
    if(busy)return undefined;
    send();
    const timer=setInterval(()=>send(),6000);
    return ()=>clearInterval(timer);
  },[busy]);
  const active = Object.values(api.coins).some(x=>x.running);
  return <section className="lt-trade">
    <header><h3>老唐自动交易 <small>USDT 永续 · 单向全仓</small></h3>
      <span className={api.paper?'lt-on':'lt-danger'}>{api.exchange?
        api.exchange.toUpperCase()+' · '+(api.paper?'模拟盘':'实盘')+' · '+api.hint+' · 连接时可用 '+fmt(api.balance?.available)+' U':'未连接 · 默认模拟盘'}</span>
    </header>
    <p>各品种独立单仓，可同时运行。按币安原波幅六时段计算，与上方 BTC 研究图的日期和模型选择独立。支撑买、压力卖，每版每档一次。</p>
    <div className="lt-row">
      <label>管理口令<input type="password" autoComplete="off" ref={token} placeholder="本机未设置可留空"/></label>
      <button disabled={busy} onClick={()=>send()}>查询状态</button>
      {api.exchange && <button disabled={busy||active} onClick={()=>send({action:'disconnect'})}>断开账户</button>}
    </div>
    <form autoComplete="off" onSubmit={async e=>{
      e.preventDefault();
      const form=e.currentTarget;
      if(await send({action:'connect',exchange,paper,...Object.fromEntries(new FormData(form))})) form.reset();
    }}>
      <fieldset disabled={active||busy} className="lt-row">
        <select aria-label="交易所" value={exchange} onChange={e=>setExchange(e.target.value)}><option value="okx">OKX</option><option value="bitget">Bitget</option></select>
        <select aria-label="交易环境" value={paper?'paper':'live'} onChange={e=>setPaper(e.target.value==='paper')}><option value="paper">模拟盘</option><option value="live">实盘 · 真实资金</option></select>
        {['api_key','api_secret','passphrase'].map((name,i)=><input type="password" required key={name} name={name} autoComplete="new-password" placeholder={['API Key','Secret','Passphrase'][i]}/>)}
        <button className={paper?'':'lt-danger'}>验证并连接{paper?'模拟':'实盘'}账户</button>
      </fieldset>
    </form>
    <small>密钥只保存在服务内存。请使用独立交易账户，勿与其他策略共用品种。重启后须重连、核对并恢复持仓管理。远程管理需 HTTPS 和服务端管理口令。</small>
    <p className="lt-notice">每约 3 秒轮询交易所，穿越点位后市价下单，可能滑点或漏触发。止损随开仓附带，TP1 和固定对侧全平需要后端在线。对侧先到则直接全平，减仓后保持原止损。</p>
    <form className="lt-row" onSubmit={e=>{e.preventDefault();send({action:'preview',coin:ticker.trim().toUpperCase().replace(/[-/]?USDT$/,'')});}}>
      <label>添加品种<input required value={ticker} placeholder="BTC / ETH / SOL" onChange={e=>setTicker(e.target.value)}/></label>
      <button disabled={busy}>计算支撑压力</button>
      {['BTC','ETH','SOL'].filter(c=>!api.coins[c]).map(c=><button type="button" disabled={busy} key={c} onClick={()=>send({action:'preview',coin:c})}>+ {c}</button>)}
    </form>
    {(err||offline) && <p className="lt-notice" role="alert">{err || offline}</p>}
    {Object.entries(api.coins).map(([coin,x])=><Contract key={coin} {...{coin,x,api,send,busy}}/>)}
  </section>;
}
