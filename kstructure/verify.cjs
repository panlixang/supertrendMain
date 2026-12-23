'use strict';
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {read,aggregate,rma,indicators,supertrend,simulate}=require('../data/supertrend-backtest.cjs');
const {compute}=require('./features.cjs');
const original=read('1H',60),end=Date.UTC(2026,10,30);
const check=['15m','30m'].map((s,j)=>{
  const a=aggregate(read(s,15*(j+1)),4/(j+1)).filter(b=>b.ts<end);
  assert.equal(a.length,(end-original[0].ts)/3600000);
  return s+' 合成 1H 共 '+a.length+' 根，OHLC 不符 '+a.filter((b,i)=>['ts','o','h','l','c'].some(k=>b[k]!==original[i][k])).length+' 根';
});
const source=process.argv[2]||'1H';
assert(['15m','30m','1H'].includes(source));
const bars=source==='1H'?original:aggregate(read(source,parseInt(source)),60/parseInt(source)).map(b=>({...b,vol:0}));
const f=compute(bars),dir=supertrend(bars,rma(indicators(bars).tr,10),3);
const flips=[];
for(let i=1;i<bars.length-1 && bars[i+1].ts<end;i++){
  if(!dir[i-1] || dir[i]===dir[i-1]) continue;
  const v=f[i],s=dir[i];
  assert.equal(v.close_ts,bars[i+1].ts);
  const x=Object.entries(v).filter(([k])=>!k.endsWith('_ts')).map(([,z])=>z??0);
  x.push(s,+(v.failed!==null),s*v.htf_trend,s*v.mom10,s*v.clv);
  flips.push({ts:v.close_ts,side:s,p:bars[i+1].o,x,v});
}
const fee=.0005;
for(let i=0;i<flips.length-1;i++){
  const a=flips[i],b=flips[i+1];
  a.exit=b.ts;
  a.y=+(a.side*(b.p-a.p)>fee*(b.p+a.p));
}
const sigmoid=z=>1/(1+Math.exp(-z));
function fit(train){
  assert(train.length>100);
  const mean=train[0].x.map((_,i)=>train.reduce((s,a)=>s+a.x[i],0)/train.length);
  const sd=mean.map((m,i)=>Math.sqrt(train.reduce((s,a)=>s+(a.x[i]-m)**2,0)/train.length)||1);
  const norm=a=>[1,...a.x.map((z,i)=>(z-mean[i])/sd[i])];
  const X=train.map(norm),w=X[0].map(()=>0);
  const score=x=>sigmoid(x.reduce((s,v,i)=>s+v*w[i],0));
  for(let n=0;n<150;n++){
    const g=w.map(()=>0);
    X.forEach((x,j)=>{
      const err=score(x)-train[j].y;
      for(let k=0;k<w.length;k++) g[k]+=err*x[k];
    });
    w.forEach((v,k)=>w[k]-=.3*(g[k]/train.length+(k ? .05*v : 0)));
  }
  const base=train.reduce((s,a)=>s+a.y,0)/train.length;
  return a=>score(norm(a))>=base;
}
for(let m=0;m<60;m+=3){
  const start=Date.UTC(2022,m,1),next=Date.UTC(2022,m+3,1);
  const accept=fit(flips.filter(a=>a.ts>=Date.UTC(2020,m,1)&&a.exit<start));
  for(const a of flips) if(a.ts>=start && a.ts<next) a.ml=accept(a);
}
const rules={
  '纯 ST':()=>true,
  '效率':({v})=>v.er10>=.4,
  '摆点同向':({v,side:s})=>s*(v.hh*v.hl-v.lh*v.ll)>0,
  '破位同向':({v,side:s})=>s*(v.bos_up+v.choch_up-v.bos_down-v.choch_down)>0,
  '波动释放':({v})=>v.atr_ratio>1 && v.expansion>1.5,
  '4H 同向':({v,side:s})=>v.htf_trend===s,
  '滚动模型':a=>a.ml
};
const pct=x=>(100*x).toFixed(2)+'%';
const lines=['# BTC 1H 结构过滤历史验证（来源 '+source+'）','',...check,'',
'UTC，2020 年起预热及训练。每段独立空仓开始，至右端开盘强平。ST(10,3) 多空翻转，收盘确认，下一开盘按约 1 倍权益成交，下一次反向信号必平，过滤仅决定是否新开。单边综合成本 5 bp，压力列为同一信号单边 10 bp。未计资金费、借币、延迟及盘中强平。回撤按小时开收和成交权益计，可能低估盘中风险。',
'','效率为 ER10≥0.4，摆点为 HH+HL 或 LH+LL，破位为当根同向 BOS 或 CHoCH，波动释放要求 ATR 比率>1 且振幅>1.5 倍前 ATR，4H 只取已收盘同向摆点。过滤均单独使用。',
'','滚动逻辑回归每季用此前 24 个月且已在季初前退出的全部翻转训练，预测扣 5 bp 单边成本后盈利概率，达到训练胜率才开仓。输入 25 项、4H 方向、交易方向、事件观察标志及方向乘以 4H、动量和收盘位置，缺失补零，训练集标准化，L2 系数 0.05。胜率目标不直接优化收益。压力测试不重训。',
'','2026 年此前已用于工作区的其他研究，以下为历史分段对照，不视为全新独立盲测。累计收益已复利，各年独立重启，年度收益不可直接拼接。',''];
const signals=Object.entries(rules).map(([name,fn])=>[name,flips.map(a=>({ts:a.ts,side:fn(a)?a.side:0}))]);
for(const [y,z] of [[2022,2026],[2026,2027],[2022,2027],[2022,2023],[2023,2024],[2024,2025],[2025,2026]]){
  const start=Date.UTC(y,0,1),stop=Math.min(end,Date.UTC(z,0,1));
  lines.push('## '+y+'-01-01 至 '+new Date(stop).toISOString().slice(0,10)+'（右端不含）','',
  '|规则|笔数|胜率|累计净收益|最大回撤|持仓时间占比|双倍成本净收益|','|---|---:|---:|---:|---:|---:|---:|');
  for(const [name,events] of signals){
    const run=c=>simulate(bars,60,bars,events,start,stop,c);
    const r=run(fee),stress=run(2*fee);
    assert(Number.isFinite(r.net)&&stress.net<=r.net+1e-9);
    lines.push('|'+[name,r.trades,...[r.winRate,r.net,r.drawdown,r.exposure,stress.net].map(pct)].join('|')+'|');
  }
  lines.push('');
}
fs.writeFileSync(path.join(__dirname,'历史验证'+(source==='1H'?'':'-'+source)+'.md'),lines.join('\n'));

