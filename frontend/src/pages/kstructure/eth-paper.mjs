// Independent ETHUSDT paper ledger. No credentials or exchange order operations.
export const H = 3600000;
const cost = .0005;
export function account(initial=10000) {
  if (!Number.isFinite(initial)||initial<10||initial>1e9) throw Error('初始资金范围为 10 至 10 亿 USDT');
  return {initial,cash:initial,last:0,position:null,orders:[],enabled:false};
}
export function validate(rows) {
  if(rows.length<1441) throw Error('不足 60 天小时行情，停止撮合');
  rows.forEach(([ts,o,h,l,c,v,f],i)=>{
    if(![ts,o,h,l,c,v,f].every(Number.isFinite)||ts%H||l<=0||v<0||l>Math.min(o,c)||h<Math.max(o,c)||
       (i&&ts!==rows[i-1][0]+H))throw Error('ETH 行情异常或时间不连续，停止撮合');
  });
}
function aggregate(rows,n) {
  const out=[];
  let atr,fast,ref;
  for(let j=0;j+n<=rows.length;j+=n){
    const slice=rows.slice(j,j+n),c=slice.at(-1)[4];
    const h=Math.max(...slice.map(x=>x[2])),l=Math.min(...slice.map(x=>x[3]));
    const tr=Math.max(h,ref??c)-Math.min(l,ref??c);
    atr=j?(13*atr+tr)/14:tr;
    const old=fast??c;
    fast=old+(c-old)*2/21;
    out.push({c,h,l,atr,v:slice.reduce((s,x)=>s+x[5],0),slope:(fast-old)/atr,up:c>fast&&fast>old});
    ref=c;
  }
  return out;
}
export function signal(rows,i,model) {
  // Use only completed bars, aligned to UTC midnight.
  const first=Math.max(0,i-2400);
  const past=rows.slice(first+(24-rows[first][0]/H%24)%24,i);
  if(past.length<1200) throw Error('缺少指标预热数据');
  const h=aggregate(past,1),b=h.at(-1),p=h.at(-2),r=p.atr;
  const prev=h.slice(-21,-1),six=prev.slice(-6);
  const high=Math.max(...prev.map(x=>x.h));
  const width=(Math.max(...six.map(x=>x.h))-Math.min(...six.map(x=>x.l)))/r;
  const depth=(b.c-high)/r,volume=b.v/(prev.reduce((s,x)=>s+x.v,0)/20);
  const ok=width<=2.5&&b.c>high+.1*r&&volume>=1.5;
  const q=aggregate(past,4).at(-1),day=aggregate(past,24).at(-1);
  const align=+b.up+q.up+day.up;
  const result={ok,volume,width,depth,align,atr:b.atr,close:b.c,time:rows[i][0]};
  if(!ok)return result;
  let room=10,lowGap;
  for(let j=h.length-3;j>=2;j--){
    const around=[h[j-2],h[j-1],h[j+1],h[j+2]];
    if(lowGap===undefined&&around.every(x=>x.l>h[j].l))lowGap=(b.c-h[j].l)/r;
    if(j>=h.length-241&&h[j].h>b.c&&around.every(x=>x.h<h[j].h))room=Math.min(room,(h[j].h-b.c)/r);
    if(j<h.length-241&&lowGap!==undefined)break;
  }
  // Exact subset referenced by the frozen ETH 2026 Q4 gradient boosting trees.
  const x={direction:1,compression:1,atrRatio:r/p.c,speed:(b.c-h.at(-4).c)/r,
    displacement:(b.c-h.at(-25).c)/r,slope4:q.slope,shock:(b.c-p.c)/r,room,slopeDay:day.slope,
    touches:prev.filter(y=>Math.abs(y.h-high)<=.2*r).length,
    volRank:h.slice(-722,-2).filter(y=>y.atr/y.c<=r/p.c).length/720,
    width,lowGap,depth,slope1:b.slope};
  let score=0;
  for(let tree of model.boost){
    while(!Array.isArray(tree)){
      const value=x[model.keys[tree.f]];
      if(!Number.isFinite(value))throw Error('风险模型输入不完整');
      tree=value<=tree.threshold?tree.left:tree.right;
    }
    score+=tree[2]*.08;
  }
  const risk=Math.max(0,Math.min(1,model.avg+score*model.sd));
  const rank=model.risks.filter(y=>y<=risk).length/model.risks.length;
  const base=align===3?1:.5;
  return {...result,risk,rank,scale:rank<.2?1:rank>=.8?base/2:base};
}
export function closePosition(a,time,price,reason){
  const p=a.position;
  if(!p)return a;
  const fee=p.qty*price*cost,gross=p.qty*(price-p.entry);
  const order={time,price,qty:p.qty,fee,reason,side:'卖出',net:gross-p.fee-fee-p.funding,funding:p.funding};
  return {...a,position:null,cash:a.cash+gross-fee,orders:[order,...a.orders]};
}
export function advance(a,rows,i,model,allow=true){
  const [time,price,,,,,rate]=rows[i];
  if(time<=a.last)return a;
  if(a.last&&time!==a.last+H)throw Error('模拟时钟不连续，禁止跳过持仓行情');
  const s=signal(rows,i,model);
  let next={...a,last:time,signal:s};
  if(a.position){
    const p={...a.position},fund=p.qty*price*rate;
    p.funding+=fund;next.cash-=fund;
    p.stop=Math.max(p.stop,s.close-3*p.atr);
    next.position=p;
    if(s.close<=p.stop||time-p.time>=48*H)
      next=closePosition(next,time,price,s.close<=p.stop?'收盘止损 / 跟踪':'持满 48h');
  }
  if(allow&&s.ok&&!next.position&&next.cash>0){
    const qty=next.cash*Math.min(1/(price*(1+cost)),.01/(1.5*s.atr))*s.scale;
    const fee=qty*price*cost;
    const order={time,price,qty,fee,side:'买入',reason:'放量突破',rank:s.rank,scale:s.scale};
    next.position={...order,entry:price,atr:s.atr,stop:price-1.5*s.atr,funding:0};
    next.cash-=fee;
    next.orders=[order,...next.orders];
  }
  return next;
}
export function sync(a,rows,model,now){
  validate(rows);
  const i=rows.length-1,t=rows[i][0];
  if(now<t||now>=t+H)throw Error('行情已过期，请检查网络及设备时间');
  if(!a.last)return {...a,last:t,signal:signal(rows,i,model)};
  if(t<a.last)throw Error('行情时间早于账户进度');
  if(!a.enabled&&!a.position)return {...a,last:t,signal:signal(rows,i,model)};
  if(t-a.last>72*H&&a.position)throw Error('缺口超过 72 小时，已暂停，需人工核对持仓');
  let next=a;
  // Catch up exits only. Never invent an entry during a disconnected session.
  if(t-a.last>H&&!a.position)return {...a,last:t,signal:signal(rows,i,model)};
  for(let j=i-(t-a.last)/H+1;j<=i;j++)
    next=advance(next,rows,j,model,a.enabled&&j===i&&now-t<120000&&t-a.last===H);
  return next;
}