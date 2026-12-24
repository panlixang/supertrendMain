const day = ms => new Date(ms).toISOString().slice(0,10);
export const criteria = ['BTC 24h 推进效率 ≥ 0.2','近 1h 上涨品种 ≥ 2/3','15m 放量品种 ≥ 1/2','同步触发达到门槛','近 1h 收益超过组内中位数','15m 正收益且超过前一根'];
export const threshold = size => Math.max(2, Math.ceil(size * 0.15));

// Frozen inputs are computed at signal close. Entry and later bars are only used for execution.
export function signal([one, three, volume, btc]) {
  return btc > 0 && volume >= 3 && (one >= 3 || three >= 5) && one > -3 && three > -5;
}

function scoreBatch(frame, pool, plan) {
  const {market, entries, er} = frame;
  const hits = entries.filter(x => pool.includes(x.n) && signal(x.values));
  if (!hits.length) return [];
  const changes = pool.map(n => market[n][0]).sort((a,b) => a-b);
  const mid = changes.length / 2;
  const median = (changes[Math.floor(mid)] + changes[Math.ceil(mid)-1])/2;
  const common = [
    er >= 0.2,
    changes.filter(x => x>0).length / pool.length >= 2/3,
    pool.filter(n => market[n][1]).length / pool.length >= 0.5,
    hits.length >= threshold(pool.length)
  ];
  return hits.map(x => {
    const flags = [...common, market[x.n][0] > median, x.accel];
    const score = flags.filter(Boolean).length;
    const hours = plan === 4 ? (score >= 5 ? 1 : score >= 3 ? 2 : 3) : plan;
    return {...x,flags,score,hours,hits:hits.length};
  });
}

export function simulate(sample, {plan=4, group=20, feeBp=5, fraction=0.5, skip=[]}={}) {
  const {T,Q,S,N,symbols,frames} = sample;
  const pool = symbols.map((_,i)=>i).filter(i=>group===20 || (group===12 ? i<12 : i>=12));
  const book = new Map(frames.map(f=>[f.i,scoreBatch(f,pool,plan)]));
  const pos = new Map(), trades = [], daily = [], costs = feeBp/10000;
  const time = i=>T+Q*i;
  let balance=1, peak=1, dd=0, last=1, yearEnd=1;
  function mark(v) {
    peak = Math.max(peak,v);
    dd = Math.max(dd,1-v/peak);
  }
  for(let i=S;i<=N;i++){
    const batch=book.get(i);
    if(!pos.size && !batch?.length && i%96!==0 && i!==N) continue;
    let eq=balance, gross=0;
    for(const p of pos.values()){
      const [open,,rate]=p.path[i-p.start];
      const funding=p.qty*open*rate;
      balance-=funding;
      p.funding+=funding;
      eq+=p.qty*(open-p.open)-funding;
    }
    mark(eq);
    for(const [n,p] of pos){
      const [open]=p.path[i-p.start];
      if(i===p.end){
        const exitFee=p.qty*open*costs;
        const realized=p.qty*(open-p.open)-exitFee;
        balance+=realized;
        eq-=exitFee;
        pos.delete(n);
        trades.push({...p,exit:time(i),close:open,gain:realized-p.entryFee-p.funding});
      }else gross+=p.qty*open;
    }
    if(i<N && batch?.length && !skip.includes(day(time(i)))){
      const picks=batch.filter(x=>!pos.has(x.n)&&i+4*x.hours<=N);
      const scale=batch.length>=threshold(group)?1:fraction;
      const unit=Math.min(eq/3,Math.max(0,eq-gross)/Math.max(1,picks.length));
      const size=unit*scale/(1+costs);
      const equity=eq;
      for(const x of picks)if(size>1e-10){
        const open=x.path[0][0],entryFee=size*costs;
        pos.set(x.n,{...x,start:i,end:i+4*x.hours,entry:time(i),symbol:symbols[x.n],
          open,qty:size/open,entryFee,funding:0,weight:size/equity});
        balance-=entryFee;
        eq-=entryFee;
      }
    }
    mark(eq);
    if(i%96===0||i===N){
      daily.push({date:day(time(i)),equity:eq,dd:1-eq/peak});
      if(time(i)===Date.UTC(2026,0)) yearEnd=eq;
    }
    last=balance;
    for(const p of pos.values())last+=p.qty*(p.path[i-p.start][1]-p.open);
    mark(last);
  }
  const cagr=last**(365.25*96/(N-S))-1;
  const profitDays=new Map();
  for(const t of trades){
    const key=day(t.entry);
    profitDays.set(key,(profitDays.get(key)||0)+t.gain);
  }
  return {trades,daily,net:last-1,cagr,dd,calmar:dd?cagr/dd:0,annual:[yearEnd-1,last/yearEnd-1],
    top:[...profitDays].sort((a,b)=>b[1]-a[1]).slice(0,3).map(x=>x[0])};
}
