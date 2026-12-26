import React,{useEffect,useState} from 'react';

const date = t => t ? new Date(t).toLocaleString('zh-CN',{hour12:false}) : '—';
export default function StrategyStorage({arb=false}) {
 const [state,set] = useState(null);
 useEffect(()=>{
  let active=true;
  async function load(){
   try{
    const r=await fetch('/api/strategy/storage',{cache:'no-store',signal:AbortSignal.timeout(8000)});
    if(!r.ok)throw Error();
    const data=await r.json();
    if(active)set(data);
   }catch{if(active)set({error:true})}
  }
  load();
  const id=setInterval(load,60000);
  return ()=>{active=false;clearInterval(id)}
 },[]);
 if(!state)return null;
 if(state.error)return <small role="alert">无法读取归档状态，请检查后端连接。</small>;
 const rows=state.files.filter(x=>/^(A|套利)/.test(x.name)===arb);
 const low=state.free<Math.max(5*1024**3,...state.files.map(x=>x.size+256*1024**2));
 const warn=rows.some(x=>x.error||(x.backup&&Date.now()-x.backup>14*3600000));
 return <section>
  <details>
   <summary style={{cursor:'pointer',color:low||warn?'#ff828e':'#9cc5db'}}>记录与备份　·　可用空间 {(state.free/1024**3).toFixed(1)} GB {low?'　磁盘空间偏低':''}{warn?'　请核对备份':''}</summary>
   <p>主服务约每 12 小时轮换两份本地备份。文件更新时间包含状态写入，不能说明行情正常或已有成交。</p>
   <div style={{overflowX:'auto'}}><table style={{whiteSpace:'nowrap',width:'100%'}}>
    <thead><tr>{['策略','主库 MB','文件更新','最近备份'].map(t=><th key={t}>{t}</th>)}</tr></thead>
    <tbody>{rows.map(r=><tr key={r.name}><td>{r.name}</td><td>{r.updated?(r.size/1024**2).toFixed(2):'未建库'}</td>
     <td>{date(r.updated)}</td><td>{r.error||date(r.backup)}</td></tr>)}</tbody>
   </table></div>
   <small>历史明细保存在后端。运行 python backend/strategy_storage.py --export 验证记录 可导出到新目录。</small>
  </details>
 </section>
}
