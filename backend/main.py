"""
超级趋势监控台 — 后端入口
启动: uvicorn main:app --port 8000
"""

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from eth_api import router as eth_paper_router
from eth_wave_chart import router as eth_wave_chart_router
import wave_replay_paper
from etf_feed import router as etf_router
from eth_service import worker as eth_paper_worker
from v6_paper import router as v6_router
from wave_paper import router as wave_router
from v14_paper import router as v14_router, worker as structure_worker
from executor import Executor
from feed import OKXFeed
from history import load_history
from router import router
from state import state
from integration import create_enhanced_executor
from adopt import adopt_exchange_position
import trade
import structure_exchange
import arbitrage
import arb_radar
import arb_combo
import strategy_storage
import spread_paper
import pair_paper
import pattern_trade
import laotang_trade
from pattern_router import router as pattern_router
from ai_learn import router as ai_learn_router
from market_research import router as research_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 图表品种优先加载，其余交易品种随后 —— 全部就绪后才起实时行情，
    # 保证每个品种的信号判定一开始就有完整历史
    order = [state.current_symbol] + [s for s in state.stores if s != state.current_symbol]
    for sym in order:
        store = state.stores.get(sym) or state.view
        logger.info(f"拉取历史K线 [{sym}] …")
        await load_history(store)

    feed = OKXFeed(state)
    state.feed = feed
    for sym, st in state.stores.items():
        # 使用增强版执行器（支持三级止盈、智能止损、盈利保护）
        state.executors[sym] = create_enhanced_executor(state, st)
    # 重启会丢掉内存持仓，但交易所上的旧限价单还在。不撤的话事后成交就变成没人管的仓。
    # 交易所有真实持仓而本地状态机为空时，自动接管重建本地持仓（止损/止盈立即生效）。
    if trade.configured:
        for sym in list(state.stores):
            try:
                r = await trade.cancel_pending(
                    sym, state.trade_cfg.category, sim=state.trade_cfg.paper)
                n = len(r.get("cancelled") or [])
                if n:
                    logger.warning(f"启动清理：撤销 {sym} 未成交挂单 {n} 笔 {r.get('cancelled')}")
                elif not r.get("ok"):
                    logger.warning(f"启动清理挂单失败 [{sym}]: {r.get('error')}")
                posr = await trade.get_positions(sym, state.trade_cfg.category, sim=state.trade_cfg.paper)
                if posr.get("ok"):
                    st = state.stores.get(sym)
                    ex = state.executors.get(sym)
                    for row in posr.get("data") or []:
                        try:
                            q = abs(float(row.get("pos") or 0))
                        except (TypeError, ValueError):
                            q = 0
                        if q <= 0:
                            continue
                        adopted = False
                        if st and ex:
                            try:
                                adopted = await adopt_exchange_position(state, ex, st, row)
                            except Exception as e:
                                logger.warning(f"[启动接管失败] {sym}: {e}")
                        if not adopted:
                            logger.warning(
                                f"启动时交易所仍有仓 {row.get('instId')} "
                                f"pos={row.get('pos')} avgPx={row.get('avgPx')} "
                                f"— 本地持仓已空，请到交易所手动处理或点对账"
                            )
            except Exception as e:
                logger.warning(f"启动清理挂单失败 [{sym}]: {e}")
    feed.rescan_signals()      # 用历史K线先把信号表填好，前端一连上就有内容
    logger.info(f"历史加载完成（{len(order)} 个品种），启动实时行情")
    task = asyncio.create_task(feed.run())
    # 形态识别页的自动下单：独立 Task、独立凭据（与首页行情/交易互不干扰）
    ptask = asyncio.create_task(pattern_trade.trader.run())
    lt_task = asyncio.create_task(laotang_trade.worker())
    paper_task = asyncio.create_task(eth_paper_worker())
    structure_task = asyncio.create_task(structure_worker())
    wave_replay_task = asyncio.create_task(wave_replay_paper.worker())
    exchange_task = asyncio.create_task(structure_exchange.worker())
    arb_task = asyncio.create_task(arbitrage.worker())
    radar_task = asyncio.create_task(arb_radar.worker())
    combo_task = asyncio.create_task(arb_combo.worker())
    storage_task = asyncio.create_task(strategy_storage.worker())
    spread_task = asyncio.create_task(spread_paper.worker())
    pair_task = asyncio.create_task(pair_paper.worker())
    try:
        yield
    finally:
        lt_task.cancel()
        paper_task.cancel()
        structure_task.cancel()
        wave_replay_task.cancel()
        exchange_task.cancel()
        arb_task.cancel()
        radar_task.cancel()
        combo_task.cancel()
        storage_task.cancel()
        spread_task.cancel()
        pair_task.cancel()
        await asyncio.gather(lt_task, paper_task, structure_task, wave_replay_task, exchange_task, arb_task, radar_task, combo_task, storage_task, spread_task, pair_task, return_exceptions=True)
    task.cancel()
    pattern_trade.trader.stop()
    ptask.cancel()
    logger.info("行情采集已停止")


app = FastAPI(title="SuperTrend Monitor", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)
app.include_router(pattern_router)
app.include_router(laotang_trade.router)
app.include_router(ai_learn_router)
app.include_router(research_router)
app.include_router(eth_paper_router)
app.include_router(eth_wave_chart_router)
app.include_router(wave_replay_paper.router)
app.include_router(etf_router)
app.include_router(v6_router)
app.include_router(v14_router)
app.include_router(wave_router)
app.include_router(structure_exchange.router)
app.include_router(arbitrage.router)
app.include_router(arb_radar.router)
app.include_router(arb_combo.router)
app.include_router(spread_paper.router)
app.include_router(pair_paper.router)


@app.get('/api/strategy/storage')
def storage_status():
    return strategy_storage.status()

frontend_dist = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if (frontend_dist / "index.html").is_file() and (frontend_dist / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=frontend_dist / "assets"), name="frontend-assets")

    @app.get("/", include_in_schema=False)
    @app.get("/pattern", include_in_schema=False)
    @app.get("/lao-tang", include_in_schema=False)
    @app.get("/market-research", include_in_schema=False)
    @app.get("/ai-learn", include_in_schema=False)
    @app.get("/combo", include_in_schema=False)
    @app.get("/k-structure", include_in_schema=False)
    @app.get("/wave-structure", include_in_schema=False)
    @app.get("/arbitrage", include_in_schema=False)
    async def frontend_index():
        return FileResponse(frontend_dist / "index.html", headers={"Cache-Control": "no-cache"})
