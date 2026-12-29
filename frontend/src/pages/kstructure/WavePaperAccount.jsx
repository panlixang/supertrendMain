import React, { useEffect, useRef, useState } from 'react';

const url = '/api/eth-wave/paper';
const money = value => value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const price = value => value.toLocaleString('en-US', { maximumSignificantDigits: 8 });
const pct = value => `${(value * 100).toFixed(2)}%`;
const stamp = value => new Date(value).toISOString().slice(0, 16).replace('T', ' ');

function Comparison({ comparison }) {
  const { baseline, filtered, confirmed, confirmationBaseline, minimum, excluded } = comparison;
  const first = (Math.floor(baseline.started / 900000) + 1) * 900000;
  const rows = [['原规则', baseline], [`目标空间 ≥ ${pct(minimum)}`, filtered]];
  if (confirmationBaseline) rows.push(['原规则（确认柱同期）', confirmationBaseline]);
  if (confirmed) rows.push(['确认柱实体 ≥ 50%', confirmed]);
  return <details open style={{ marginTop: 12 }}>
    <summary>并行对照 · {stamp(first)} UTC 起跟踪 · 同起始资金</summary>
    <div className="ks-scroll"><table>
      <thead><tr>{['规则', '跟踪起点 UTC', '净值 (USDT)', '净收益率', '最大回撤', '平仓笔数', '胜率', '手续费 (USDT)', '当前持仓'].map(label => <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{rows.map(([label, book]) => <tr key={label}>
        <td>{label}</td><td>{stamp((Math.floor(book.started / 900000) + 1) * 900000)}</td><td>{money(book.equity)}</td><td>{pct(book.equity / book.initial - 1)}</td>
        <td>{pct(book.maxDrawdown)}</td><td>{book.closed}</td><td>{book.closed ? pct(book.wins / book.closed) : '—'}</td>
        <td>{money(book.fees)}</td><td>{book.position ? book.position.side > 0 ? '多' : '空' : '空仓'}</td>
      </tr>)}</tbody>
    </table></div>
    <small>原规则已平仓的低目标空间交易 · {excluded.count} 笔 · 盈 {excluded.wins} / 亏 {excluded.losses} · 合计净盈亏 {money(excluded.pnl)} USDT</small>
    {rows.filter(([, book]) => book.error).map(([label, book]) => <small key={label} role="alert">{label} · {book.error}</small>)}
  </details>;
}

async function accountRequest(symbol, options) {
  const response = await fetch(`${url}?${new URLSearchParams({ symbol })}`, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '模拟账户请求失败');
  return data;
}

export default function WavePaperAccount({ symbol }) {
  const [account, setAccount] = useState(null);
  const [amount, setAmount] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [offline, setOffline] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const request = useRef(null);
  const mutating = useRef(false);

  useEffect(() => {
    let active = true;
    async function refresh() {
      if (mutating.current || request.current) return;
      const controller = new AbortController();
      request.current = controller;
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const next = await accountRequest(symbol, { cache: 'no-store', signal: controller.signal });
        if (active && !mutating.current) {
          setAccount(next);
          setOffline(false);
        }
      } catch {
        if (active && !mutating.current) setOffline(true);
      } finally {
        clearTimeout(timeout);
        if (request.current === controller) request.current = null;
      }
    }
    refresh();
    const timer = setInterval(refresh, 5000);
    return () => { active = false; clearInterval(timer); request.current?.abort(); request.current = null; };
  }, [symbol]);

  async function command(action) {
    if (!account || mutating.current) return;
    mutating.current = true;
    request.current?.abort();
    setPending(true);
    setError('');
    try {
      const next = await accountRequest(symbol, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        signal: AbortSignal.timeout(15000),
        body: JSON.stringify({ action, revision: account.revision, symbol,
          amount: account.started && action !== 'reset' ? account.initial : Number(inputAmount) }),
      });
      setAccount(next);
      setAmount(null);
      setOffline(false);
      setConfirmReset(false);
    } catch (cause) {
      setError(cause.message);
    } finally {
      mutating.current = false;
      setPending(false);
    }
  }

  const p = account?.position;
  const started = account?.started != null;
  const status = account?.enabled ? '运行中' : account?.anyPosition ? '停止开仓，继续管理持仓' : started ? '已停止' : '未启动';
  const inputAmount = amount ?? String(account?.initial ?? 10000);
  const validAmount = Number(inputAmount) >= 1 && Number(inputAmount) <= 100_000_000;
  return <section>
    <header><div className="ks-title"><h3>独立模拟账户</h3><strong>{status}</strong></div>
      <span>{symbol} · 15 分钟 E 点{started && ` · ${stamp(account.started)} UTC 启动`}</span>
    </header>
    {offline && <p role="alert">模拟账户暂时无法读取，页面会自动重试。</p>}
    {error && <p role="alert">{error}</p>}
    {account?.error && <p role="alert">{account.error}</p>}
    {account && <>
      <div className="ks-tools" style={{ margin: '12px 0' }}>
        {(!started || confirmReset) && <label>起始资金（USDT） <input aria-label="模拟起始资金" type="number" min="1" max="100000000"
          value={inputAmount} onChange={event => setAmount(event.target.value)} disabled={pending}
          style={{ width: 125, padding: '7px 9px', background: '#191b1e', color: 'var(--text)', border: '1px solid #303338', borderRadius: 6 }} /></label>}
        <button disabled={pending || offline || account.enabled || (!started && !validAmount)} onClick={() => command('start')}>{started ? '继续模拟' : '启动模拟'}</button>
        <button disabled={pending || offline || !account.enabled} onClick={() => command('stop')}>停止新开仓</button>
        <button disabled={pending || offline || !account.anyPosition} onClick={() => command('flat')}>模拟平仓并停止</button>
        {account.enabled && !account.comparison && <button disabled={pending || offline} onClick={() => command('compare')}>启动并行对照</button>}
        {account.enabled && account.comparison && !account.comparison.confirmed && <button disabled={pending || offline}
          onClick={() => command('confirm_compare')}>启动 50% 确认柱对照</button>}
        {started && !confirmReset && <button disabled={pending || offline || account.enabled || account.anyPosition} onClick={() => setConfirmReset(true)}>重置账户</button>}
        {confirmReset && <>
          <button disabled={pending || offline || !validAmount || account.enabled || account.anyPosition} onClick={() => command('reset')}>确认清空记录并重置为 {symbol}</button>
          <button disabled={pending} onClick={() => setConfirmReset(false)}>取消</button>
        </>}
      </div>
      <div className="ks-scroll"><table>
        <thead><tr>{['起始资金', '当前净值', '累计收益率', '最大回撤', '平仓笔数', '胜率', '已付手续费'].map(label => <th key={label}>{label}</th>)}</tr></thead>
        <tbody><tr><td>{money(account.initial)}</td><td>{money(account.equity)}</td>
          <td>{pct(account.equity / account.initial - 1)}</td><td>{pct(account.maxDrawdown)}</td>
          <td>{account.closed}</td><td>{account.closed ? pct(account.wins / account.closed) : '—'}</td><td>{money(account.fees)}</td></tr></tbody>
      </table></div>
      {started && <small style={{ marginTop: 10 }}>{p
        ? `持仓 ${p.side > 0 ? '多' : '空'} · ${stamp(p.entryTime)} UTC · 入场 ${price(p.entry)} · 止损 ${price(p.stop)} · 等幅目标 ${price(p.target)}`
        : '当前空仓'}{account.lastClosed != null && ` · 已检查至 ${stamp(account.lastClosed + 900000)} UTC 收盘`}</small>}
      {account.comparison && <Comparison comparison={account.comparison} />}
      {account.trades.length > 0 && <details style={{ marginTop: 12 }} open>
        <summary>模拟成交记录 · 最近 {account.trades.length} 笔</summary>
        <div className="ks-scroll"><table>
          <thead><tr>{['方向', '开仓 UTC', '开仓价', '平仓 UTC', '平仓价', '净盈亏', '手续费', '原因'].map(label => <th key={label}>{label}</th>)}</tr></thead>
          <tbody>{account.trades.map(trade => <tr key={trade.entryTime}>
            <td>{trade.side > 0 ? '多' : '空'}</td><td>{stamp(trade.entryTime)}</td><td>{price(trade.entry)}</td>
            <td>{stamp(trade.exitTime)}</td><td>{price(trade.exit)}</td><td className={trade.pnl < 0 ? 'loss' : 'up'}>{money(trade.pnl)}</td>
            <td>{money(trade.fee)}</td><td>{trade.reason}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
      <small style={{ marginTop: 10 }}>启动后从下一根 15 分钟 K 线跟踪新信号。单边手续费 5 bp、滑点 2 bp，未计资金费。切换品种后，已启动的账户继续在后台运行。</small>
    </>}
  </section>;
}
