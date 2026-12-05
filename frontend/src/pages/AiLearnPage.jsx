/**
 * AI 学习策略页（v3 方案·试验一）
 *
 * 流程：拉 K 线（ST 固定 10×3.0，不取寻优参数）→ 展示翻转点
 *      → 点「开始训练」：后端对每个翻转点做 triple-barrier 标注
 *        （先碰 TP 还是先碰 SL，LightGBM 二分类）→ 基线 vs AI 过滤对比
 * 训练完成后：AI 放行的翻转（p ≥ 阈值）绿箭头 ✓，拦截的红箭头 ✗。
 *
 * 本页自包含（不依赖全局 store），与形态识别页同款取数链路 /api/pattern。
 */
import { useEffect, useRef, useState } from "react";
import { createChart, CrosshairMode } from "lightweight-charts";

const C = {
  text: "#6c7480", grid: "#1a1a1a", border: "#262626",
  up: "#00c9a7", down: "#e05263", aiPass: "#00c9a7", aiBlock: "#c2185b",
  accent: "#4e8aff", warn: "#f5a623",
};

const toT = (ms) => Math.floor(ms / 1000) + 8 * 3600;
const pad = (n) => String(n).padStart(2, "0");
const fmtBJ = (t) => {
  const d = new Date(t * 1000);
  return `${d.getUTCFullYear()}/${d.getUTCMonth() + 1}/${d.getUTCDate()} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
};
const fmtBJDate = (t) => {
  const d = new Date(t * 1000);
  return `${d.getUTCFullYear()}/${d.getUTCDate()}`;
};

const TFS = ["15m", "30m", "1h", "1d"];   // 1d/4h 供 QQQ 等本地文件品种（图表仍需 OKX 数据）

const P = {
  wrap: { display: "flex", flexDirection: "column", height: "100%", padding: 10, gap: 8, overflow: "auto" },
  bar: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" },
  input: { background: "#111418", border: "1px solid #262626", borderRadius: 4, color: "#e8eaed", padding: "4px 8px", fontSize: 12, width: 90 },
  select: { background: "#111418", border: "1px solid #262626", borderRadius: 4, color: "#e8eaed", padding: "4px 6px", fontSize: 12 },
  label: { fontSize: 11, color: C.text },
  btn: { background: "#00c9a7", color: "#04110d", border: "none", borderRadius: 4, padding: "6px 14px", fontSize: 12, fontWeight: 700, cursor: "pointer" },
  btnGhost: { background: "transparent", color: C.accent, border: "1px solid #26364a", borderRadius: 4, padding: "5px 12px", fontSize: 12, cursor: "pointer" },
  chartBox: { flex: 1, minHeight: 380, position: "relative", border: "1px solid #1f242b", borderRadius: 6 },
  panel: { display: "flex", gap: 8, flexWrap: "wrap" },
  card: { background: "#0d1014", border: "1px solid #1f242b", borderRadius: 6, padding: "10px 12px", minWidth: 170 },
  cardTitle: { fontSize: 11, color: C.text, marginBottom: 6, letterSpacing: 0.5 },
  kv: { fontSize: 12, color: "#c5c9cf", display: "flex", justifyContent: "space-between", gap: 12, padding: "1px 0" },
  good: { color: C.up }, bad: { color: "#e05263" },
  table: { width: "100%", borderCollapse: "collapse", fontSize: 11.5, color: "#c5c9cf" },
  th: { textAlign: "left", padding: "3px 8px", borderBottom: "1px solid #262626", color: C.text, fontWeight: 600 },
  td: { padding: "3px 8px", borderBottom: "1px solid #1a1a1a" },
  impRow: { display: "flex", alignItems: "center", gap: 6, fontSize: 11, padding: "1px 0" },
  impBar: { height: 8, borderRadius: 2, background: C.accent },
  err: { color: "#e05263", fontSize: 12 },
  note: { fontSize: 11, color: "#6c7480", lineHeight: 1.6 },
};

export default function AiLearnPage() {
  const [symbol, setSymbol] = useState("BTC-USDT");
  const [tf, setTf] = useState("15m");
  const [limit, setLimit] = useState(3000);
  const [source, setSource] = useState("local");   // local=本地6年文件 / rest=OKX REST
  const [tp, setTp] = useState(0.5);
  const [sl, setSl] = useState(0.5);
  const [horizon, setHorizon] = useState(24);

  const [data, setData] = useState(null);        // /api/pattern 返回（图表数据）
  const [result, setResult] = useState(null);    // /api/ai/train 返回
  const [loading, setLoading] = useState(false);
  const [training, setTraining] = useState(false);
  const [error, setError] = useState(null);
  const [trainError, setTrainError] = useState(null);

  const boxRef = useRef(null);
  const chartRef = useRef(null);
  const candleRef = useRef(null);
  const reqId = useRef(0);

  // ── 图表数据：/api/pattern 显式 ST 10×3 ───────────────────────
  const load = async () => {
    setLoading(true);
    setError(null);
    const id = ++reqId.current;
    try {
      const qs = `symbol=${encodeURIComponent(symbol)}&base_tf=${tf}&limit=${limit}&st_periods=10&st_multiplier=3`;
      const r = await fetch(`/api/pattern?${qs}`);
      const j = await r.json().catch(() => null);
      if (id !== reqId.current) return;
      if (!r.ok || !j) { setError(`接口不可用（HTTP ${r.status}）— 请确认后端已启动`); setData(null); return; }
      if (j.error || !j.base?.candles?.length) {
        setError(j.error === "no_base_candles" ? `无 ${tf} 历史 K 线（未持久化或尚未采集）` : `${symbol} / ${tf} 暂无数据`);
        setData(null); return;
      }
      setData(j);
    } catch (e) {
      if (id === reqId.current) { setError("请求失败：" + String(e)); setData(null); }
    } finally {
      if (id === reqId.current) setLoading(false);
    }
  };

  useEffect(() => { load(); setResult(null); /* eslint-disable-next-line */ }, [symbol, tf, limit]);

  // ── 建图 ─────────────────────────────────────────────────────
  useEffect(() => {
    if (!data?.base || !boxRef.current) return;
    if (chartRef.current) { chartRef.current.remove(); chartRef.current = null; }

    const chart = createChart(boxRef.current, {
      width: boxRef.current.clientWidth || 800,
      height: boxRef.current.clientHeight || 400,
      layout: { background: { color: "transparent" }, textColor: C.text, fontSize: 11 },
      grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
      crosshair: { mode: CrosshairMode.Normal },
      rightPriceScale: { borderColor: C.border, scaleMargins: { top: 0.08, bottom: 0.24 } },
      timeScale: { borderColor: C.border, timeVisible: true, secondsVisible: false },
      localization: { timeFormatter: fmtBJ, dateFormatter: fmtBJDate },
    });
    const candle = chart.addCandlestickSeries({
      upColor: C.up, downColor: C.down, borderUpColor: C.up, borderDownColor: C.down,
      wickUpColor: C.up, wickDownColor: C.down, priceLineColor: "#ffffff44",
    });
    const vol = chart.addHistogramSeries({ priceScaleId: "vol" });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.86, bottom: 0 } });
    const up = chart.addLineSeries({ color: C.up, lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    const dn = chart.addLineSeries({ color: C.down, lineWidth: 2, priceLineVisible: false, lastValueVisible: false });

    const base = data.base;
    candle.setData(base.candles.map((c) => ({ time: toT(c.ts), open: c.o, high: c.h, low: c.l, close: c.c })));
    vol.setData(base.candles.map((c) => ({ time: toT(c.ts), value: c.vol || 0, color: c.c >= c.o ? "#00c9a733" : "#e0526333" })));
    const times = base.candles.map((c) => toT(c.ts));
    up.setData(base.candles.map((c, i) => base.st.up_plot[i] == null ? { time: times[i] } : { time: times[i], value: base.st.up_plot[i] }));
    dn.setData(base.candles.map((c, i) => base.st.dn_plot[i] == null ? { time: times[i] } : { time: times[i], value: base.st.dn_plot[i] }));

    chartRef.current = chart;
    candleRef.current = candle;
    chart.timeScale().fitContent();

    const ro = new ResizeObserver(() => {
      if (boxRef.current) chart.applyOptions({ width: boxRef.current.clientWidth, height: boxRef.current.clientHeight });
    });
    ro.observe(boxRef.current);
    return () => ro.disconnect();
  }, [data]);

  // ── 翻转点标记：训练前灰买/卖，训练后按 AI 概率着色 ──────────
  useEffect(() => {
    const candle = candleRef.current;
    if (!candle || !data?.base) return;
    const signals = data.base.signals || [];
    const probByTs = {};
    if (result?.flips) for (const f of result.flips) probByTs[f.ts] = f;
    const thr = result?.chosen_threshold ?? 999;

    const mk = signals.map((s) => {
      const isBuy = s.type === "buy";
      const ai = probByTs[s.ts];
      if (!ai) {
        return {
          time: toT(s.ts), position: isBuy ? "belowBar" : "aboveBar",
          color: "#6c7480", shape: isBuy ? "arrowUp" : "arrowDown", text: isBuy ? "买" : "卖", size: 1,
        };
      }
      const pass = ai.p >= thr;
      const col = pass ? C.aiPass : C.aiBlock;
      return {
        time: toT(s.ts), position: isBuy ? "belowBar" : "aboveBar",
        color: col, shape: isBuy ? "arrowUp" : "arrowDown",
        text: `${pass ? "✓" : "✗"} ${ai.p.toFixed(2)}`,
        size: pass ? 2 : 1,
      };
    }).sort((a, b) => a.time - b.time);
    candle.setMarkers(mk);
  }, [data, result]);

  // ── 训练 ─────────────────────────────────────────────────────
  const train = async () => {
    setTraining(true);
    setTrainError(null);
    try {
      const r = await fetch("/api/ai/train", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, base_tf: tf, source,
                               limit: source === "local" ? 0 : Number(limit),
                               tp_pct: Number(tp), sl_pct: Number(sl), horizon: Number(horizon) }),
      });
      const j = await r.json().catch(() => null);
      if (!r.ok || !j) { setTrainError(`训练接口异常（HTTP ${r.status}）`); return; }
      if (!j.ok) { setTrainError(j.error || "训练失败"); return; }
      setResult(j);
    } catch (e) {
      setTrainError("训练请求失败：" + String(e));
    } finally {
      setTraining(false);
    }
  };

  const st = data?.st_params;
  const ai = result?.ai_test;
  const bl = result?.baseline_test;

  return (
    <div style={P.wrap}>
      {/* 控制条 */}
      <div style={P.bar}>
        <span style={P.label}>品种</span>
        <input style={P.input} value={symbol} onChange={(e) => setSymbol(e.target.value)} />
        <span style={P.label}>周期</span>
        <select style={P.select} value={tf} onChange={(e) => setTf(e.target.value)}>
          {TFS.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <span style={P.label}>数据源</span>
        <select style={P.select} value={source} onChange={(e) => setSource(e.target.value)}>
          <option value="local">本地6年(2020~2026)</option>
          <option value="rest">在线REST(最近N根)</option>
        </select>
        {source === "rest" && (
          <>
            <span style={P.label}>K线数</span>
            <input style={P.input} type="number" value={limit} onChange={(e) => setLimit(Number(e.target.value))} />
          </>
        )}
        <span style={{ ...P.label, color: C.accent }}>ST {st ? `${st.periods}×${st.multiplier}` : "10×3"}</span>
        <button style={P.btnGhost} onClick={load}>{loading ? "加载中…" : "刷新数据"}</button>
        <span style={{ flex: 1 }} />
        <span style={P.label}>TP%</span>
        <input style={P.input} type="number" step="0.1" value={tp} onChange={(e) => setTp(Number(e.target.value))} />
        <span style={P.label}>SL%</span>
        <input style={P.input} type="number" step="0.1" value={sl} onChange={(e) => setSl(Number(e.target.value))} />
        <span style={P.label}>窗口(根)</span>
        <input style={P.input} type="number" value={horizon} onChange={(e) => setHorizon(Number(e.target.value))} />
        <button style={{ ...P.btn, opacity: training ? 0.6 : 1 }} onClick={train} disabled={training}>
          {training ? "训练中…" : "开始训练"}
        </button>
      </div>

      {error && <div style={P.err}>{error}</div>}
      {trainError && <div style={P.err}>{trainError}</div>}

      {/* 主图 */}
      <div style={P.chartBox} ref={boxRef} />

      {/* 结果区 */}
      {result && (
        <div style={P.panel}>
          <div style={P.card}>
            <div style={P.cardTitle}>样本与标注（triple-barrier）</div>
            <div style={P.kv}><span>翻转样本</span><b>{result.n_flips}</b></div>
            <div style={P.kv}><span>训练 / 测试</span><b>{result.n_train} / {result.n_test}</b></div>
            <div style={{ ...P.kv, fontSize: 10.5, color: "#6c7480" }}>
              <span>数据</span><span>{result.source_note || result.source}</span></div>
            <div style={P.kv}><span>先碰TP / 先碰SL / 超时</span>
              <b>{result.label_stats.tp} / {result.label_stats.sl} / {result.label_stats.timeout}</b></div>
            <div style={P.kv}><span>测试集准确率</span><b>{result.accuracy}</b></div>
            <div style={P.kv}><span>AUC</span><b>{result.auc ?? "-"}</b></div>
            <div style={P.kv}><span>AI 阈值（训练段选出）</span><b>{result.chosen_threshold}</b></div>
          </div>

          <div style={P.card}>
            <div style={P.cardTitle}>测试集：基线 vs AI 过滤</div>
            <div style={P.kv}><span>基线 全部翻转</span><span /></div>
            <div style={P.kv}><span>　笔数 / 胜率</span><b>{bl?.n} / {bl?.win_rate}</b></div>
            <div style={P.kv}><span>　PF / 累计收益</span>
              <b style={(bl?.pf ?? 0) >= (ai?.pf ?? 0) ? P.good : {}}>{bl?.pf ?? "-"} / {bl?.ret_sum_pct}%</b></div>
            <div style={{ height: 6 }} />
            <div style={P.kv}><span>AI 过滤（p≥{result.chosen_threshold}）</span><span /></div>
            <div style={P.kv}><span>　笔数 / 胜率</span><b>{ai?.n} / {ai?.win_rate}</b></div>
            <div style={P.kv}><span>　PF / 累计收益</span>
              <b style={(ai?.pf ?? 0) > (bl?.pf ?? 0) ? P.good : P.bad}>{ai?.pf ?? "-"} / {ai?.ret_sum_pct}%</b></div>
            <div style={{ ...P.note, marginTop: 6 }}>
              判定：AI 组 PF 更高或收益更高 → 对 ST 有正影响
            </div>
          </div>

          <div style={P.card}>
            <div style={P.cardTitle}>不同阈值下的测试集表现</div>
            <table style={P.table}>
              <thead><tr><th style={P.th}>阈值</th><th style={P.th}>笔数</th><th style={P.th}>胜率</th><th style={P.th}>PF</th><th style={P.th}>累计%</th></tr></thead>
              <tbody>
                {result.threshold_table.map((r) => (
                  <tr key={r.threshold} style={r.threshold === result.chosen_threshold ? { background: "#00c9a710" } : undefined}>
                    <td style={P.td}>{r.threshold}</td>
                    <td style={P.td}>{r.n}</td>
                    <td style={P.td}>{r.win_rate ?? "-"}</td>
                    <td style={P.td}>{r.pf ?? "-"}</td>
                    <td style={P.td}>{r.ret_sum_pct ?? "-"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div style={{ ...P.card, minWidth: 260 }}>
            <div style={P.cardTitle}>特征重要性（gain 占比）</div>
            {result.feature_importance.slice(0, 10).map((f) => (
              <div key={f.name} style={P.impRow}>
                <span style={{ width: 108, color: "#9aa3ad" }}>{f.cn || f.name}</span>
                <div style={{ flex: 1, background: "#1a1f26", borderRadius: 2 }}>
                  <div style={{ ...P.impBar, width: `${Math.max(2, f.gain * 100)}%` }} />
                </div>
                <span style={{ width: 40, textAlign: "right" }}>{(f.gain * 100).toFixed(1)}%</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div style={P.note}>
        试验一口径：ST 固定 10×3.0；每个翻转点用 triple-barrier（TP {tp}% / SL {sl}% / {horizon} 根）标注，
        <b style={{ color: C.warn }}>每笔收益已扣手续费 {0.1}%/笔</b>；
        LightGBM 学习「这笔先碰 TP 还是先碰 SL」；训练/测试按时间 70/30，阈值只在训练段选出。
        绿箭头 = AI 放行（p ≥ 阈值），红箭头 = AI 拦截。训练样本会剔除最近 {horizon} 根（未来数据未定型）。
        累计收益 = 测试段逐笔净收益简单加总（非复利、非六年全期）。
      </div>
    </div>
  );
}
