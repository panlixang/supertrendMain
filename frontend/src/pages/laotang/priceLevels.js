const DAY = 86400;

// 日线按 UTC 开盘。调用时既排除未收盘日，也排除超出回看期的数据。
export function priceLevels(history, time) {
  const end = Math.floor(time / DAY) * DAY;
  const bars = history.filter(b => b.time < end).slice(-70);
  if (bars.length !== 70 || bars.some((b,i) => b.time !== end-(70-i)*DAY)) return null;
  const result = [];
  function add(name, price, anchors, ratio = '') {
    if (price > 0) result.push({ name, price, ratio, anchors: anchors.map(b=>b.time) });
  }
  const monday = end - (end/DAY+3)%7*DAY;
  const now = new Date(end*1000);
  const month = offset => Date.UTC(now.getUTCFullYear(),now.getUTCMonth()+offset,1)/1000;
  for (const [label,start,until] of [['上周',monday-7*DAY,monday],['上月',month(-1),month(0)]]) {
    const subset = bars.filter(b=>b.time>=start && b.time<until);
    const high = subset.reduce((a,b)=>a.high>=b.high?a:b);
    const low = subset.reduce((a,b)=>a.low<=b.low?a:b);
    for (const ratio of [.25,.5,.75]) {
      add(label+'分位',high.high-ratio*(high.high-low.low),[high,low],ratio);
    }
  }
  const turns = [];
  for (let i=2; i<bars.length-2; i++) {
    const b = bars[i], window = bars.slice(i-2,i+3);
    const high = window.every(x=>x.high<=b.high);
    const low = window.every(x=>x.low>=b.low);
    if (high===low) continue;
    const price = high?b.high:b.low;
    const last = turns.at(-1);
    if (last?.high===high) {
      if (high?price<=last.price:price>=last.price) continue;
      turns.pop();
    }
    turns.push({time:b.time,high,price});
  }
  for (const up of [true,false]) {
    const j = turns.findLastIndex((t,i)=>i>0 && t.high===up);
    if (j<1) continue;
    const a=turns[j-1], b=turns[j];
    if ((b.price-a.price)*(up?1:-1)<=0) continue;
    for (const ratio of [.382,.5,.618,.786]) {
      add(up?'上涨回撤':'下跌反弹',b.price+(a.price-b.price)*ratio,[a,b],ratio);
    }
  }
  const [a,b,c]=turns.slice(-3);
  if (c && (b.price-a.price)*(c.price-b.price)<0) {
    add(b.high?'上涨等幅':'下跌等幅',c.price+b.price-a.price,[a,b,c]);
  }
  for (const up of [true,false]) {
    for (let i=69; i>=21; i--) {
      const bar=bars[i], open=bars[i-1].close;
      const range=bars.slice(i-20,i).reduce((s,x)=>s+x.high-x.low,0)/20;
      if ((bar.close-open)*(up?1:-1)<range || range<=0) continue;
      add(up?'大阳中点':'大阴中点',(open+bar.close)/2,[bar]);
      add(up?'大阳起点':'大阴起点',open,[bar]);
      break;
    }
  }
  return result;
}

export function nearestSupport(levels, center, half, first, base) {
  return levels.filter(x=>x.price+half<first && Math.abs(x.price-center)<=base*.025)
    .sort((a,b)=>Math.abs(a.price-center)-Math.abs(b.price-center))[0];
}
