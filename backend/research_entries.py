"""Entry-only filters. All ST flips remain available to close existing positions."""
from statistics import mean

from backtest_engine import run_backtest
from research_exits import FEE

FILTERS = {
    "A": (), "B": ("range",), "C": ("weak",), "D": ("late",),
    "E": ("range", "weak"), "F": ("range", "late"), "G": ("range", "weak", "late"),
    "H": ("inside",), "I": ("frequent",), "J": ("late", "inside"),
    "K": ("late", "frequent"), "L": ("inside", "frequent"),
    "M": ("late", "inside", "frequent"),
}


def trade_returns(trades):
    # Match equity sizing: the engine deducts the opening fee before sizing.
    results = {}
    for trade in trades:
        if trade.get("open"):
            continue
        side = 1 if trade["side"] == "long" else -1
        ratio = trade["exit"] / trade["entry"]
        results[trade["entry_ts"]] = (1-FEE) * (side*(ratio-1) - FEE*ratio) - FEE
    return results


def entry_comparison(bars, rows, st):
    sample = bars[-len(rows):]
    signals = [r for r in rows if r["flip"]]
    rejected = {
        "inside": {r["ts"] for r in signals if r["breakout"] == 0},
        "frequent": {r["ts"] for r in signals if r["priorFlips"] >= 2},
        "range": {r["ts"] for r in signals if r["state"] in ("tight", "wide")},
        "weak": {r["ts"] for r in signals if r["momentum"] == "weakening"},
        "late": {r["ts"] for r in signals if r["legHours"] > 12 and r["distance"] == "far"},
    }
    result = {}
    for mode, side in (("close", 0), ("reopen", 0), ("long", 1), ("short", -1)):
        opposite = {r["ts"] for r in signals if side and r["side"] != side}
        baseline = {}
        result[mode] = []
        for name, filters in FILTERS.items():
            blocked = opposite.union(*(rejected[key] for key in filters))
            test = run_backtest(sample, st, signals=signals, exit_rules=None, fee_rate=FEE,
                                block_if=blocked.__contains__, full_trades=True,
                                flip_mode="reopen" if mode == "reopen" else "close_only")
            if "error" in test:
                if signals:
                    raise ValueError(test["error"])
                break
            trades = test["trades_list"]
            returns = trade_returns(trades)
            if name == "A":
                baseline = returns
            missed = [baseline[ts] for ts in baseline.keys() - returns.keys()]
            winners = [r for r in returns.values() if r > 0]
            losses = [-r for r in returns.values() if r < 0]
            longs = sum(t["side"] == "long" for t in trades)
            result[mode].append(dict(
                name=name, longs=longs, shorts=len(trades)-longs, closed=len(returns),
                monthly=len(trades)*720/len(sample), net=test["return_pct"], dd=test["max_dd_pct"],
                win=len(winners)/len(returns) if returns else None,
                payoff=mean(winners)/mean(losses) if winners and losses else None,
                avoided=sum(r < 0 for r in missed), missedWins=sum(r > 0 for r in missed),
                missed=sum(r >= .03 for r in missed),
                added=len(returns.keys() - baseline.keys())))
    return result
