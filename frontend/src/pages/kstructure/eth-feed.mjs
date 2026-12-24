import {H,validate} from './eth-paper.mjs';

async function read(path,signal){
  const response=await fetch('https://fapi.binance.com/fapi/v1/'+path,{signal,cache:'no-store',credentials:'omit'});
  if(!response.ok)throw Error('币安公开行情 HTTP '+response.status);
  const data=await response.json();
  if(!Array.isArray(data))throw Error('币安行情响应异常');
  return data;
}

// Warm up 100 days of UTC hourly bars, then refresh only recent hours.
export async function fetchETH(previous,signal){
  const map=new Map(previous.map(r=>[r[0],r]));
  const warm=!map.size||Date.now()-previous.at(-1)[0]>70*H;
  let before='';
  for(let page=0;page<(warm?3:1);page++){
    const data=await read('klines?symbol=ETHUSDT&interval=1h&limit='+(warm?1000:80)+before,signal);
    if(!data.length)throw Error('没有 ETH 行情');
    for(const [ts,o,h,l,c,v] of data)map.set(ts,[ts,+o,+h,+l,+c,+v,0]);
    before='&endTime='+(data[0][0]-1);
  }
  const rows=[...map.values()].sort((a,b)=>a[0]-b[0]).slice(-2401);
  const rates=await read('fundingRate?symbol=ETHUSDT&limit=100',signal);
  if(!rates.length)throw Error('缺少 ETH 资金费率');
  for(const r of rates){
    const bar=map.get(Math.round(r.fundingTime/H)*H);
    if(bar)bar[6]=Number(r.fundingRate);
  }
  const last=rows.at(-1)[0];
  if(last-Math.round(rates.at(-1).fundingTime/H)*H>=8*H)
    throw Error('等待资金费结算数据更新');
  validate(rows);
  return rows;
}