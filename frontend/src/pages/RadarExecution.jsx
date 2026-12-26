import React,{useState} from 'react';

const labels={bn:'币安',ok:'OKX',bg:'Bitget'};
const names={binance:'币安',okx:'OKX',bitget:'Bitget'};
const fields=e=>e==='bn'?['key','secret']:['key','secret','passphrase'];
const money=v=>v==null?'—':Number(v).toFixed(4);
const modeName={local:'本地模拟',demo:'官方模拟盘',live:'实盘'};
const coinsFrom=text=>[...new Set(text.toUpperCase().split(/[,，\s]+/).filter(Boolean))];

export default function RadarExecution({x,token,refresh,request,authorized}){
 const [choice,choose]=useState('local'),[selected,setSelected]=useState(['ok','bg']);
 const [budget,changeBudget]=useState('100'),[symbols,changeSymbols]=useState('');
 const [keys,edit]=useState({}),[busy,setBusy]=useState(false),[error,fail]=useState('');
 const tracked=!!(x?.pending?.length||x?.position?.length);
 const locked=tracked||x?.connected;
 const mode=locked?x.paper?'demo':'live':choice;
 const exchanges=locked?Object.keys(x.hints):selected;
 const cap=locked?x.config.cap:Number(budget);
 const coins=locked?x.config.coins:coinsFrom(symbols);
 const insecure=!window.isSecureContext;
 const ready=exchanges.length>=2&&exchanges.every(e=>fields(e).every(k=>keys[e]?.[k]?.trim()));
 const scope=exchanges.map(e=>labels[e]).join(' / ')+' · 每腿 '+cap+' U · '+(coins.join('、')||'全部符合条件的币种');
 async function act(action){
  const confirm=(action==='clear'?'已核对空仓':mode==='live'?'实盘':'模拟')+'A5';
  if(['start','flat','clear'].includes(action)){
   const msg={start:'开启自动交易',flat:'市价平掉两腿并停止',clear:'已在两边清空仓位和全部普通单、条件单，解除跟踪'}[action];
   if(window.prompt(modeName[mode]+' · '+scope+'\n'+msg+'，输入「'+confirm+'」确认')!==confirm)return;
  }
  setBusy(true);fail('');
  try{
   const body={name:'A5',action,session:x?.session,paper:mode==='demo',confirm};
   if(action==='connect')Object.assign(body,{cap,coins,keys:Object.fromEntries(exchanges.map(e=>[e,keys[e]]))});
   await request('account',{method:'POST',headers:{'Content-Type':'application/json','X-Structure-Token':token},body:JSON.stringify(body)});
   edit({});
   if(action==='disconnect')choose('local');
  }catch(e){fail(e.message)}
  finally{await refresh();setBusy(false)}
 }
 return <section>
  <div className="ab-row"><h3>A5 执行开关</h3>
   <strong className={mode==='live'?'ab-red':'ab-green'}>{modeName[mode]} · {!authorized?'账户状态未知':mode==='local'?'仅本地':x?.running?x.enabled?'自动执行中':'仅管理仓位':tracked?'待核对':x?.connected?'已连接，未启动':'未连接'}</strong>
  </div>
  <div className="ab-actions">{Object.keys(modeName).map(k=><button key={k} aria-pressed={mode===k} disabled={busy||locked||insecure&&k!=='local'} onClick={()=>{choose(k);edit({});fail('')}}>{modeName[k]}</button>)}</div>
  <small>本地模拟持续独立运行。交易所执行需连接后单独启动，切换页面不停止。切换环境前请平仓、停止并断开。</small>
  {insecure&&<p className="ab-red">公网 HTTP 仅支持查看雷达。账户连接请使用 HTTPS 或本机 localhost。</p>}
  {mode!=='local'&&<>
   {mode==='live'&&<p className="ab-red">实盘动用真实资金。双腿并发市价单可能滑点或单腿成交。建议先验证官方模拟盘并限定币种。</p>}
   <fieldset disabled={busy||!authorized}>
    {!x?.connected?<><fieldset disabled={locked}>
     <div className="ab-actions">{Object.keys(labels).map(e=><button key={e} aria-pressed={exchanges.includes(e)} onClick={()=>{
      setSelected(selected.includes(e)?selected.filter(v=>v!==e):[...selected,e]);edit({...keys,[e]:{}});
     }}>{exchanges.includes(e)?'✓ ':''}{labels[e]}</button>)}</div>
     <div className="ab-grid">
      <label>单腿预算 · USDT<input type="number" min="10" max="1000000" value={locked?cap:budget} onChange={e=>changeBudget(e.target.value)}/></label>
      <label>币种白名单 · 留空允许全市场<input value={locked?coins.join(','):symbols} placeholder="例如 BTC,ETH,O" onChange={e=>changeSymbols(e.target.value)}/></label>
     </div>
    </fieldset>
    {exchanges.map(e=><div key={e} className="ab-keys"><b>{labels[e]}</b>
     {fields(e).map(k=><input key={k} type="password" autoComplete="new-password" aria-label={labels[e]+' '+k} placeholder={k==='key'?'API Key':k==='secret'?'Secret':'Passphrase'} value={keys[e]?.[k]||''} onChange={ev=>edit({...keys,[e]:{...keys[e],[k]:ev.target.value}})}/>)}
    </div>)}
    <button disabled={!ready||cap<10||cap>1000000} onClick={()=>act('connect')}>验证并连接{modeName[mode]}</button>
    <small>至少选择两家。币安使用 HMAC 密钥，OKX 和 Bitget 需 Passphrase。仅授权读取及合约交易，关闭提币。重启后须重连原账户。</small>
    </>:<>
     <b>{scope}</b>
     {exchanges.map(e=><div key={e}>{labels[e]} · {x.hints[e]}　可用 {money(x.balances[e].available)} U　权益 {money(x.balances[e].equity)} U</div>)}
     <div className="ab-actions">
      <button onClick={()=>act('balance')}>刷新余额</button>
      <button className={mode==='live'?'ab-red':'ab-go'} disabled={x.running||!!x.pending.length} onClick={()=>act('start')}>{x.position.length?'恢复管理并启动':'启动'}{modeName[mode]}</button>
      <button disabled={!x.running||!x.enabled} onClick={()=>act('stop')}>停止新开仓</button>
      <button disabled={!x.position.length||!!x.pending.length} onClick={()=>act('flat')}>平双腿并停止</button>
      <button disabled={x.running||tracked} onClick={()=>act('disconnect')}>断开并清除密钥</button>
      {tracked&&!x.running&&<button onClick={()=>act('clear')}>已清仓，解除跟踪</button>}
     </div>
    </>}
   </fieldset>
   <small>专用子账户，单向全仓 USDT 永续。每次一组、一次双腿，按执行环境复核。杠杆沿用交易所设置。8% 单腿应急止损须在交易所核实，币安在成交后另发保护单。</small>
   {busy&&<p>正在核对，请勿重复操作…</p>}
   {x?.note&&<p>{x.note}</p>}
   {(error||x?.error)&&<p role="alert" className="ab-red">{error||x.error}</p>}
   {x?.pending?.map(p=><p className="ab-red" key={p.client}>待核对 {names[p.exchange]} {p.coin} {p.client} {p.rescue}</p>)}
   {x?.position?.map(p=><p key={p.exchange}>{names[p.exchange]} · {p.coin} {p.d>0?'多':'空'} {p.qty} @ {p.entry} · 保护价 {p.stop}</p>)}
   {(x?.mark||x?.lastResult)&&<p>{x.mark?'持仓':'上次平仓'}价差损益 {money((x.mark||x.lastResult).net)} U（扣估算费用，未计实际资金费，以交易所账单为准）</p>}
   {!!x?.orders?.length&&<div className="ab-scroll"><table><thead><tr>{['成交时间','环境','交易所','币种','方向','数量','均价','原因','订单号'].map(t=><th key={t}>{t}</th>)}</tr></thead>
   <tbody>{x.orders.map(o=><tr key={o.client}><td>{new Date(o.time).toLocaleString()}</td><td>{o.paper?'官方模拟':'实盘'}</td><td>{names[o.exchange]}</td><td>{o.coin}</td><td>{o.side}</td><td>{o.qty}</td><td>{o.price}</td><td>{o.reason}</td><td>{o.id}</td></tr>)}</tbody></table></div>}
  </>}
 </section>
}
