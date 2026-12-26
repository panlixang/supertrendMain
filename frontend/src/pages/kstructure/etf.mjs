export const versions={SPY:'V14-B',QQQ:'V14-F'};
const ny=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York',dateStyle:'short',timeStyle:'short',hourCycle:'h23'});
export const localTime=ms=>ny.format(ms).replace(',', '');
export function signals(sym,rows){
 let bounce=-1,defense=false;
 const mean=(i,n)=>rows.slice(i+1-n,i+1).reduce((s,r)=>s+r[4],0)/n;
 const high=(i,n)=>Math.max(...rows.slice(i+1-n,i+1).map(r=>r[2]));
 return rows.map((r,i)=>{
  if(i<59)return null;
  const c=r[4],ma=mean(i,50),bear=c<ma&&ma<mean(i-10,50);
  if(bounce>=0){
   if(c>=mean(i,5)||i-bounce>=5)bounce=-1;
  }else if(c<mean(i,5)&&[0,1,2].every(k=>rows[i-k][4]<rows[i-k-1][4]))bounce=i;
  if(c>=mean(i,20))defense=false;
  else if(high(i,5)===high(i,20)&&c<Math.min(...rows.slice(i-5,i).map(r=>r[3])))defense=true;
  const guard=sym==='QQQ'&&defense;
  return {long:bounce>=0||(!bear&&!guard),reason:bounce>=0?'三连跌反弹':bear?'弱势防御':guard?'高位破低防御':'趋势持有'};
 });
}

// Daily adjusted-price simulation. The optional sixth field is intraday
// non-dominated running high / subsequent low pairs from five-minute bars.
export function simulate(sym,rows,money,started=null,hold=false){
 const s=signals(sym,rows),orders=[];
 let cash=money,q=0,peak=money,dd=0,first;
 const mark=p=>{const v=cash+q*p;peak=Math.max(peak,v);dd=Math.max(dd,1-v/peak)};
 function fill(date,p,long,reason){
  if(!!q===long)return;
  const qty=long?Math.floor(cash/(1.0005*p)*1000+1e-9)/1000:-q;
  if(long&&qty*p<1)return;
  const fee=Math.abs(qty)*p*.0005;
  cash-=qty*p+fee;q+=qty;mark(p);
  orders.push({time:Date.parse(date),side:long?'买入':'卖出',price:p,qty,fee,reason});
 }
 rows.forEach(([date,o,h,l,c,intraday],i)=>{
  if(!s[i-1]||(started?date+' 09:30'<=started:date<'2020-07-01'))return;
  first??=date;
  mark(o);
  fill(date,o,hold||s[i-1].long,s[i-1].reason);
  if(intraday!=null){
   for(const [top,bottom] of intraday){mark(top);mark(bottom)}
  }else{mark(h);mark(l)}
  mark(c);
  if(!started&&i===rows.length-1)fill(date,c,false,'回测期末收盘');
 });
 const end=rows.at(-1),nav=cash+q*end[4],years=((Date.parse(end[0])-Date.parse(first))/86400000+1)/365.25;
 return {orders,cash,q,nav,dd,cagr:first?(nav/money)**(1/years)-1:null,signal:s.at(-1)};
}
