"""形态识别页 · 独立自动下单（配置 / 凭据 / 持仓 / 执行循环全部独立于首页）。

与首页刻意「各自一套」：
- 配置文件 pattern_trade.json、凭据文件 pattern_credentials.json，都不进 settings.json
- 下单通过 creds 的 ContextVar 覆盖 —— Task 级隔离，两页可跑不同交易所 / 不同子账户
- 信号用基础周期的「原始 SuperTrend」（ATR 10 / factor 3.0），与首页 15/9.1 无关
- 过滤：ATR ratio 过滤 + 波动高潮闸门（ATR高分位翻转拦截）+ ATR14/ATR50、ER20 双区间闸门 + ER方向过滤（上升/下降/不选，品种独立）
- 出场用 position.ExitRules 默认档 = 回测验证过的 TP1 1.5% 平 70% + 保本 + 跟随 ST 跟踪

同一品种两页都可能下单时不校验冲突（用户用不同子账户各自管理）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time

import numpy as np
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

import creds
import history
import trade
from executor import Executor, should_close_on_reverse
from indicators import ma, super_trend, ta_adx, ta_atr, ta_ema, ta_sma
from position import ExitRules
from position_enhanced import EnhancedExitRules
from regime import TradeConfig, efficiency_ratio
from state import SymbolStore, SymbolTradeConfig

logger = logging.getLogger(__name__)

_DIR = os.path.dirname(os.path.abspath(__file__))
# 出厂默认（git 跟踪）：git pull 更新只动它，绝不碰用户态
DEFAULT_CONFIG_FILE = os.path.join(_DIR, "pattern_trade.default.json")
# 用户运行时配置（gitignore）：前端改配置只写它，git pull 不会覆盖
CONFIG_FILE = os.path.join(_DIR, "pattern_trade.json")
CRED_FILE = os.path.join(_DIR, "pattern_credentials.json")

EXCHANGES = ("okx", "bitget")
ALL_TFS = ["15m", "30m", "1h", "4h", "1d"]

# 各周期 K 线时长（秒），用于"收盘确认"判断
TF_SEC = {"15m": 900, "30m": 1800, "1h": 3600, "4h": 14400, "1d": 86400}
SYMBOL_POLL_CONCURRENCY = 4

# ER20 = 最近 20 段价格变化；efficiency_ratio 的 window 是收盘根数（段数 + 1）
ER20_WINDOW = 21

# 指标区间闸门默认区间（面板可逐品种手填）
DEF_ATR_RATIO_MIN = 1.10
DEF_ATR_RATIO_MAX = 1.30
DEF_ATR2_RATIO_MIN = 1.30
DEF_ATR2_RATIO_MAX = 1.50
DEF_ER20_MIN = 0.08
DEF_ER20_MAX = 0.30


def _cfg_float(v, default: float) -> float:
    """配置值转 float；None / 空串 / 非法值回落默认（允许显式 0）。"""
    if v is None or v == "":
        return float(default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def _cfg_int(v, default: int) -> int:
    """配置值转 int；None / 空串 / 非法值回落默认（允许显式 0）。"""
    if v is None or v == "":
        return int(default)
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return int(default)


def _cfg_er_dir(row: dict) -> str:
    """ER方向过滤：none / rise / fall；兼容旧 er_rise_gate 布尔。"""
    v = row.get("er_dir_filter")
    if v is not None:
        s = str(v).strip().lower()
        if s in ("上升", "rise", "up"):
            return "rise"
        if s in ("下降", "fall", "down"):
            return "fall"
        if s in ("", "不选", "none", "off"):
            return "none"
    return "rise" if bool(row.get("er_rise_gate", False)) else "none"


def atr_ratio_14_50(candles: list[dict]) -> float | None:
    """当前根的 ATR14 / ATR50（均为 RMA 口径）；数据不足返回 None。"""
    if len(candles) < 50:
        return None
    h = [c["h"] for c in candles]
    l = [c["l"] for c in candles]
    c = [c["c"] for c in candles]
    a14 = ta_atr(h, l, c, 14)[-1]
    a50 = ta_atr(h, l, c, 50)[-1]
    if a14 is None or a50 is None or a50 <= 0:
        return None
    return round(a14 / a50, 4)


# 形态识别页基础信号的 SuperTrend 参数（必须和 /api/pattern 一致）
ST_PERIODS = 10
ST_MULTIPLIER = 3.0

# 按品种可覆盖的默认值（None = 用上面全局默认）
DEF_ST_PERIODS = ST_PERIODS
DEF_ST_MULTIPLIER = ST_MULTIPLIER
DEF_ATR_RATIO_THRESHOLD = 1.05
DEF_ATR_RATIO_WINDOW = 50
# 波动高潮闸门默认值（面板可逐品种手填）
DEF_ATR_PCTILE_MAX = 0.90
DEF_ATR_PCTILE_WINDOW = 8760


def st_params_for(sc) -> tuple[int, float]:
    """每品种 ST 参数；品种没配就用形态识别页全局默认。"""
    if sc is None:
        return DEF_ST_PERIODS, DEF_ST_MULTIPLIER
    periods = _cfg_int(getattr(sc, "st_periods", None), DEF_ST_PERIODS)
    mult = _cfg_float(getattr(sc, "st_multiplier", None), DEF_ST_MULTIPLIER)
    return max(1, periods), max(0.1, mult)


def atr_ratio_cur_avg(candles: list[dict], periods: int = ST_PERIODS,
                      window: int = DEF_ATR_RATIO_WINDOW) -> float | None:
    """当前 ATR(periods) / 过去 window 根 ATR 均值（均不含当前根之前的必要暖机）。

    与回测实验口径一致：窗口使用信号根之前的 window 根 ATR，当前根 ATR 作分子。
    数据不足返回 None。
    """
    if not candles or periods <= 0 or window <= 0:
        return None
    if len(candles) < periods + window:
        return None
    h = [c["h"] for c in candles]
    l = [c["l"] for c in candles]
    c = [c["c"] for c in candles]
    atr = ta_atr(h, l, c, periods)
    cur = atr[-1]
    base = [x for x in atr[-window - 1:-1] if x is not None]
    if cur is None or not base:
        return None
    mean = sum(base) / len(base)
    if mean <= 0:
        return None
    return round(cur / mean, 4)


def atr_percentile_at(candles: list[dict], periods: int = ST_PERIODS,
                      window: int = DEF_ATR_PCTILE_WINDOW,
                      upto_ts: int | None = None) -> float | None:
    """信号根 ATR(periods) 在含自身的前 window 根 ATR 中的分位（0~1）。

    与回测口径一致：pandas rolling(window).rank(pct=True) —— 窗口含当前根。
    upto_ts 给定时，截取到该时间戳所在 K 线为止（信号根），避免用收盘确认后
    才拉到的新 K 线污染分位。数据不足 / 指标缺失返回 None。
    """
    if not candles or periods <= 0 or window <= 0:
        return None
    cs = candles
    if upto_ts is not None:
        cut = next((i for i, k in enumerate(cs) if k["ts"] == upto_ts), None)
        if cut is None:   # 信号根不在本次拉取里：退而取 ts<=信号时间的最后一根
            cut = -1
            for i, k in enumerate(cs):
                if k["ts"] <= upto_ts:
                    cut = i
                else:
                    break
            if cut < 0:
                return None
        cs = cs[:cut + 1]
    if len(cs) < periods + window:
        return None
    h = [c["h"] for c in cs]
    l = [c["l"] for c in cs]
    c = [c["c"] for c in cs]
    atr = ta_atr(h, l, c, periods)
    win = [x for x in atr[-window:] if x is not None]
    cur = atr[-1]
    if cur is None or not win:
        return None
    return round(sum(1 for x in win if x <= cur) / len(win), 4)


def _okx_symbol(s: str) -> str:
    """BTCUSDT / btc-usdt → BTC-USDT（前端两种写法都收）。"""
    s = (s or "").upper().strip()
    if "-" in s:
        return s
    for q in ("USDT", "USDC"):
        if s.endswith(q):
            return f"{s[:-len(q)]}-{q}"
    return s


@dataclass
class PatternConfig:
    """形态识别页交易的全局配置。"""
    enabled:      bool  = False    # 总开关
    paper:        bool  = True     # 模拟盘（默认模拟，切实盘必须显式改）
    category:     str   = "SWAP"
    margin_mode:  str   = "cross"
    price_offset: float = 0.05
    exchange:     str   = "okx"
    confirm_close: bool = True     # True = 只在信号那根 K 收盘后才下单（对齐回测：用收盘数据确认 flip，避免未收盘 K 的 ST 重绘假信号）
    signal_max_age_sec: int = 300  # 信号过期护栏：翻转那根 K 收盘超过这么久就不再补单（防幽灵仓/掉线后旧信号被当新信号成交）
    position_recheck_sec: int = 60  # 本地有仓时，每隔这么久去交易所对账一次真实持仓（用于发现手动平仓/幽灵仓）

    cooldown_sec: int   = 300      # 同一品种同一周期两次下单最小间隔
    poll_sec:     int   = 20       # 轮询间隔
    # 出场参数：三档止盈（回测验证档，面板可按品种覆盖）
    tp1_pct:         float = 1.0     # 第一档触发涨幅 %；触发后止损移到开仓价（保本）
    tp1_ratio:       float = 30.0    # 第一档平掉的仓位 %
    tp2_pct:         float = 2.0     # 第二档触发涨幅 %（需 TP1 已完成）
    tp2_ratio:       float = 40.0    # 第二档平掉的仓位 %
    tp3_pct:         float = 3.5     # 第三档触发涨幅 %；**设为 0 = 反向信号平仓**
    tp3_ratio:       float = 100.0   # 第三档：剩余全平
    tp3_mode:        str   = "pct"   # pct=按幅度 | reverse_signal=同周期反向可下单信号全平剩余
    exit_mode:       str   = "multi" # 出场档位：multi=三挡(EnhancedExitRules) | single=单档(ExitRules：TP1 平一部分+保本，剩余靠跟踪/反向信号平)
    sl_pct:          float = 2.0     # 初始止损幅度 %（sl_mode=pct 时=真实硬止损；sl_mode=st 时仅轨道无效兜底）
    sl_mode:         str   = "st"    # 止损方式：st=超趋线（约3ATR宽，sl_pct 仅兜底）| pct=固定百分比「真实硬止损」
    move_sl_to_entry: bool  = True   # TP1 后止损移到开仓价保本
    trail_with_st:    bool  = True   # 剩余仓位跟随 SuperTrend 跟踪
    reverse_close:    bool  = False  # 反向平仓：True=只按同周期反向信号平仓，TP1/保本/跟踪/硬止损全失效
    # 翻转处理（品种可覆盖）：
    #   "reopen"     = 翻转当根平旧仓 + 条件满足即反手开新仓（线上现行语义，对齐回测 reopen）
    #   "close_only" = 盘中反向先平，原信号 K 收盘确认后再开
    flip_mode:        str   = "reopen"


class PatternStateProxy:
    """给 Executor 用的状态代理：读形态识别页自己的配置，不碰首页 AppState。"""

    def __init__(self, trader: "PatternTrader"):
        self.trader = trader

    def _base(self) -> TradeConfig:
        c = self.trader.cfg
        return TradeConfig(
            enabled=c.enabled, paper=c.paper, category=c.category,
            margin_mode=c.margin_mode, price_offset=c.price_offset,
        )

    def cfg_for(self, symbol: str) -> TradeConfig:
        """全局 + 品种的合并视图（字段语义同 AppState.cfg_for）。"""
        from dataclasses import replace
        t = self.trader
        sc = t.symbols.get(symbol)
        if sc is None:
            return TradeConfig(enabled=False)
        return replace(
            self._base(),
            enabled=t.cfg.enabled and sc.enabled,
            leverage=sc.leverage,
            amount_usdt=sc.margin_usdt,
            allow_tfs=list(sc.allow_tfs),
            cooldown_sec=t.cfg.cooldown_sec,
        )

    def rules_for(self, profile: str, symbol: str):
        return self.trader.rules_for_symbol(symbol) if symbol else self.trader.rules

    def add_order(self, o: dict):
        self.trader.orders.append(o)
        self.trader.orders = self.trader.orders[-300:]

    async def broadcast(self, payload: dict):
        self.trader.events.append({**payload, "ts": int(time.time() * 1000)})


class PatternTrader:
    """形态识别页的自动交易：后台常驻任务，自己的配置 / 凭据 / 持仓状态。"""

    def __init__(self):
        self.cfg = PatternConfig()
        self.symbols: dict[str, SymbolTradeConfig] = {}
        self.stores: dict[str, SymbolStore] = {}
        self.executors: dict[str, Executor] = {}
        self.proxy = PatternStateProxy(self)
        self.orders: list[dict] = []
        self.events: deque = deque(maxlen=200)
        self._keys: dict = {"exchange": "okx", "okx": {}, "bitget": {}}
        self._last_flip: dict[tuple, int] = {}      # (sym, tf) -> 已处理的翻转 ts
        self._last_er20: dict[tuple, float] = {}    # (sym, tf) -> 上一笔 ST 翻转的 ER20
        self._last_order_at: dict[tuple, float] = {}
        self._pos_check: dict[str, float] = {}       # sym -> 上次与交易所对账真实持仓的时间
        self._pending_flip: dict[str, dict] = {}  # 盘中已平仓，等待该根 K 收盘重新验方向
        self._running = False
        self._load_rows = 0       # 上一次加载时 json 里的品种行数
        self._load_bad_rows = 0   # 其中解析失败（被跳过）的行数
        self._load()

    # ── 配置持久化（与首页 settings.json 完全分开）─────────────
    # 分层：DEFAULT_CONFIG_FILE 出厂默认（git 跟踪），CONFIG_FILE 用户运行时配置
    # （gitignore，前端只写它）。启动 default 为底、用户态覆盖；用户态不存在则从
    # default 复制生成。git pull 更新 default 永远碰不到用户态 → 线上配置不被覆盖。
    def _read_json(self, path):
        if not os.path.exists(path):
            return None
        try:
            with open(path) as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"[形态下单] 读取配置失败 {path}: {e}")
            return None

    def _merge_config(self, base, over):
        """default 为底，user 覆盖；symbols 按 symbol 对齐（并集，user 优先）。"""
        if not base:
            return over or {}
        if not over:
            return base
        cfg = {**base.get("cfg", {}), **over.get("cfg", {})}
        base_syms = {s.get("symbol"): s for s in base.get("symbols", []) if s.get("symbol")}
        over_syms = {s.get("symbol"): s for s in over.get("symbols", []) if s.get("symbol")}
        syms = []
        for sym, s in base_syms.items():
            syms.append({**s, **over_syms[sym]} if sym in over_syms else s)
        for sym, s in over_syms.items():
            if sym not in base_syms:
                syms.append(s)
        return {"cfg": cfg, "symbols": syms}

    def _apply_config(self, data):
        for k, v in (data.get("cfg") or {}).items():
            if hasattr(self.cfg, k):
                setattr(self.cfg, k, v)
        rows = data.get("symbols") or []
        for row in rows:
            # 逐行容错：坏行只跳过它自己，绝不牵连其余品种
            # （历史坑：整段共用一个 try，一行数据异常 → symbols 全丢 →
            #   后续 save() 把空清单写回磁盘，原配置永久销毁）
            try:
                sym = _okx_symbol(row.get("symbol") or "")
                if not sym:
                    continue
                self.symbols[sym] = SymbolTradeConfig(
                    symbol=sym,
                    enabled=bool(row.get("enabled")),
                    margin_usdt=float(row.get("margin_usdt") or 10.0),
                    leverage=int(float(row.get("leverage") or 3)),
                    allow_tfs=list(row.get("allow_tfs") or ["1h"]),
                    sizing_mode=row.get("sizing_mode") or "fixed",
                    equity_pct=float(row.get("equity_pct") or 10.0),
                    tp1_pct=row.get("tp1_pct"),
                    tp1_ratio=row.get("tp1_ratio"),
                    tp2_pct=row.get("tp2_pct"),
                    tp2_ratio=row.get("tp2_ratio"),
                    tp3_pct=row.get("tp3_pct"),
                    tp3_ratio=row.get("tp3_ratio"),
                    tp3_mode=row.get("tp3_mode"),
                    exit_mode=row.get("exit_mode"),
                    sl_pct=row.get("sl_pct"),
                    sl_mode=row.get("sl_mode"),
                    move_sl_to_entry=row.get("move_sl_to_entry"),
                    trail_with_st=row.get("trail_with_st"),
                    reverse_close=row.get("reverse_close"),
                    flip_mode=row.get("flip_mode"),
                    st_periods=(_cfg_int(row.get("st_periods"), DEF_ST_PERIODS)
                                if row.get("st_periods") is not None else None),
                    st_multiplier=(_cfg_float(row.get("st_multiplier"), DEF_ST_MULTIPLIER)
                                   if row.get("st_multiplier") is not None else None),
                    atr_ratio_enabled=bool(row.get("atr_ratio_enabled", False)),
                    atr_ratio_threshold=_cfg_float(row.get("atr_ratio_threshold"),
                                                   DEF_ATR_RATIO_THRESHOLD),
                    atr_ratio_window=_cfg_int(row.get("atr_ratio_window"),
                                              DEF_ATR_RATIO_WINDOW),
                    atr_pctile_gate=bool(row.get("atr_pctile_gate", False)),
                    atr_pctile_max=_cfg_float(row.get("atr_pctile_max"),
                                              DEF_ATR_PCTILE_MAX),
                    atr_pctile_window=_cfg_int(row.get("atr_pctile_window"),
                                               DEF_ATR_PCTILE_WINDOW),
                    range_gate=bool(row.get("range_gate", False)),
                    atr_ratio_min=_cfg_float(row.get("atr_ratio_min"), DEF_ATR_RATIO_MIN),
                    atr_ratio_max=_cfg_float(row.get("atr_ratio_max"), DEF_ATR_RATIO_MAX),
                    atr_ratio2_enabled=bool(row.get("atr_ratio2_enabled", False)),
                    atr_ratio2_min=_cfg_float(row.get("atr_ratio2_min"), DEF_ATR2_RATIO_MIN),
                    atr_ratio2_max=_cfg_float(row.get("atr_ratio2_max"), DEF_ATR2_RATIO_MAX),
                    er20_min=_cfg_float(row.get("er20_min"), DEF_ER20_MIN),
                    er20_max=_cfg_float(row.get("er20_max"), DEF_ER20_MAX),
                    er_dir_filter=_cfg_er_dir(row),
                )
            except Exception as e2:
                self._load_bad_rows += 1
                logger.warning(f"[形态下单] 品种配置行读取失败已跳过: {row.get('symbol')!r} err={e2!r}")

    def _load(self):
        # 凭据（不变）
        if os.path.exists(CRED_FILE):
            try:
                with open(CRED_FILE) as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self._keys["exchange"] = (data.get("exchange") or "okx").lower()
                    for ex in ("okx", "bitget"):
                        if isinstance(data.get(ex), dict):
                            self._keys[ex] = dict(data[ex])
            except Exception as e:
                logger.warning(f"[形态下单] 读取凭据失败: {e}")

        default_data = self._read_json(DEFAULT_CONFIG_FILE)
        user_data = self._read_json(CONFIG_FILE)

        # 首次启动：用户态不存在则从 default 复制生成
        if user_data is None and default_data is not None:
            try:
                tmp = CONFIG_FILE + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(default_data, f, ensure_ascii=False, indent=2)
                os.replace(tmp, CONFIG_FILE)
                user_data = default_data
                logger.info(f"[形态下单] 已从默认配置生成用户配置 {CONFIG_FILE}")
            except Exception as e:
                logger.warning(f"[形态下单] 生成用户配置失败: {e}")

        if default_data is None and user_data is None:
            return  # 都没有，保持初始空（与旧行为一致）

        merged = self._merge_config(default_data, user_data)
        self._apply_config(merged)
        self._load_rows = len(merged.get("symbols") or [])
        if merged.get("symbols") and not self.symbols:
            logger.error(f"[形态下单] json 里 {len(merged['symbols'])} 个品种全部加载失败，清单已为空；"
                         f"已阻止回写，请检查 {CONFIG_FILE}")
        self._sync()

    def save(self):
        # 保险：本轮加载若有品种行解析失败（清单可能已残缺），首次回写前留一份备份，
        # 避免磁盘上的原始配置被残缺清单静默覆盖 —— 原配置还能从 .bak 找回
        if getattr(self, "_load_bad_rows", 0) and not os.path.exists(CONFIG_FILE + ".bak"):
            try:
                import shutil
                shutil.copy2(CONFIG_FILE, CONFIG_FILE + ".bak")
                logger.warning(f"[形态下单] 有 {self._load_bad_rows} 个品种行解析失败，"
                               f"已备份原始配置到 {CONFIG_FILE}.bak")
            except Exception:
                pass
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({
                "cfg": asdict(self.cfg),
                "symbols": [asdict(s) for s in self.symbols.values()],
            }, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_FILE)

    def _save_keys(self):
        tmp = CRED_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self._keys, f)
        os.replace(tmp, CRED_FILE)
        try:
            os.chmod(CRED_FILE, 0o600)
        except Exception:
            pass

    # ── 品种管理 ──────────────────────────────────────────────
    def _sync(self):
        """按 symbols 建好 store / executor，并刷新每个品种的出场规则。"""
        for sym in list(self.stores):
            if sym not in self.symbols:
                self._pending_flip.pop(sym, None)
                self.stores.pop(sym, None)
                self.executors.pop(sym, None)
        for sym, sc in self.symbols.items():
            st = self.stores.get(sym)
            if st is None:
                st = SymbolStore(sym, cfg=sc)
                self.stores[sym] = st
                self.executors[sym] = Executor(self.proxy, st)
            st.cfg = sc
            # 品种独立出场：本品种设了就用本品种，没设回落全局默认
            st.exit_rules = self.rules_for_symbol(sym)

    def add_symbol(self, symbol: str, **kw) -> dict:
        sym = _okx_symbol(symbol)
        if not sym:
            return {"ok": False, "error": "品种为空"}
        self.symbols[sym] = SymbolTradeConfig(
            symbol=sym,
            enabled=bool(kw.get("enabled", False)),
            margin_usdt=float(kw.get("margin_usdt") or 10.0),
            leverage=int(float(kw.get("leverage") or 3)),
            allow_tfs=list(kw.get("allow_tfs") or ["1h"]),
            sizing_mode=str(kw.get("sizing_mode") or "fixed"),
            equity_pct=float(kw.get("equity_pct") or 10.0),
            tp1_pct=kw.get("tp1_pct"),
            tp1_ratio=kw.get("tp1_ratio"),
            tp2_pct=kw.get("tp2_pct"),
            tp2_ratio=kw.get("tp2_ratio"),
            tp3_pct=kw.get("tp3_pct"),
            tp3_ratio=kw.get("tp3_ratio"),
            tp3_mode=kw.get("tp3_mode"),
            exit_mode=kw.get("exit_mode"),
            sl_pct=kw.get("sl_pct"),
            sl_mode=kw.get("sl_mode"),
            move_sl_to_entry=kw.get("move_sl_to_entry"),
            trail_with_st=kw.get("trail_with_st"),
            reverse_close=kw.get("reverse_close"),
            flip_mode=kw.get("flip_mode"),
            st_periods=(_cfg_int(kw.get("st_periods"), DEF_ST_PERIODS)
                        if kw.get("st_periods") is not None else None),
            st_multiplier=(_cfg_float(kw.get("st_multiplier"), DEF_ST_MULTIPLIER)
                           if kw.get("st_multiplier") is not None else None),
            atr_ratio_enabled=bool(kw.get("atr_ratio_enabled", False)),
            atr_ratio_threshold=_cfg_float(kw.get("atr_ratio_threshold"),
                                           DEF_ATR_RATIO_THRESHOLD),
            atr_ratio_window=_cfg_int(kw.get("atr_ratio_window"),
                                      DEF_ATR_RATIO_WINDOW),
            atr_pctile_gate=bool(kw.get("atr_pctile_gate", False)),
            atr_pctile_max=_cfg_float(kw.get("atr_pctile_max"),
                                      DEF_ATR_PCTILE_MAX),
            atr_pctile_window=_cfg_int(kw.get("atr_pctile_window"),
                                       DEF_ATR_PCTILE_WINDOW),
            range_gate=bool(kw.get("range_gate", False)),
            atr_ratio_min=_cfg_float(kw.get("atr_ratio_min"), DEF_ATR_RATIO_MIN),
            atr_ratio_max=_cfg_float(kw.get("atr_ratio_max"), DEF_ATR_RATIO_MAX),
            atr_ratio2_enabled=bool(kw.get("atr_ratio2_enabled", False)),
            atr_ratio2_min=_cfg_float(kw.get("atr_ratio2_min"), DEF_ATR2_RATIO_MIN),
            atr_ratio2_max=_cfg_float(kw.get("atr_ratio2_max"), DEF_ATR2_RATIO_MAX),
            er20_min=_cfg_float(kw.get("er20_min"), DEF_ER20_MIN),
            er20_max=_cfg_float(kw.get("er20_max"), DEF_ER20_MAX),
            er_dir_filter=_cfg_er_dir(kw),
        )
        self._sync()
        self.save()
        return {"ok": True, "symbol": sym}

    def remove_symbol(self, symbol: str) -> dict:
        sym = _okx_symbol(symbol)
        if self.stores.get(sym) and self.stores[sym].position:
            return {"ok": False, "error": "该品种仍有持仓，先平仓再移除"}
        self.symbols.pop(sym, None)
        self._sync()
        self.save()
        return {"ok": True}

    def update_symbol(self, symbol: str, **kw) -> dict:
        sym = _okx_symbol(symbol)
        sc = self.symbols.get(sym)
        if not sc:
            return {"ok": False, "error": "品种不存在"}
        xr_keys = ("enabled", "margin_usdt", "leverage", "allow_tfs",
                   "sizing_mode", "equity_pct",
                   "tp1_pct", "tp1_ratio", "tp2_pct", "tp2_ratio",
                   "tp3_pct", "tp3_ratio", "tp3_mode", "exit_mode",
                   "sl_pct", "sl_mode",
                   "move_sl_to_entry", "trail_with_st", "reverse_close", "flip_mode",
                   "st_periods", "st_multiplier",
                   "atr_ratio_enabled", "atr_ratio_threshold", "atr_ratio_window",
                   "atr_pctile_gate", "atr_pctile_max", "atr_pctile_window",
                   "range_gate", "atr_ratio_min", "atr_ratio_max",
                   "atr_ratio2_enabled", "atr_ratio2_min", "atr_ratio2_max",
                   "er20_min", "er20_max", "er_dir_filter")
        for k in xr_keys:
            if k in kw and kw[k] is not None:
                v = kw[k]
                # 存盘前规范类型：leverage 必须是 int、金额必须是 float。
                # 否则一旦被写成 "10.0" 这种浮点/字符串，下次 _load 的 int() 会直接
                # 抛错 → 整个品种清单加载失败（该事故形态见 _load 里的逐行容错说明）。
                if k == "leverage":
                    v = int(float(v))
                elif k in ("st_periods", "atr_ratio_window", "atr_pctile_window"):
                    v = int(float(v))
                elif k in ("margin_usdt", "equity_pct",
                           "st_multiplier", "atr_ratio_threshold",
                           "atr_pctile_max",
                           "atr_ratio_min", "atr_ratio_max",
                           "atr_ratio2_min", "atr_ratio2_max",
                           "er20_min", "er20_max"):
                    v = float(v)
                setattr(sc, k, v)
        self.save()
        self._sync()
        return {"ok": True}

    def update_cfg(self, **kw) -> dict:
        for k, v in kw.items():
            if v is not None and hasattr(self.cfg, k):
                setattr(self.cfg, k, v)
        if "exchange" in kw and kw["exchange"]:
            self._keys["exchange"] = str(kw["exchange"]).lower()
            self._save_keys()
        self.save()
        self._sync()
        return {"ok": True}

    # ── 凭据（独立的 Key 文件）─────────────────────────────────
    def set_keys(self, exchange_id: str, api_key="", api_secret="", passphrase="") -> dict:
        ex = (exchange_id or self._keys.get("exchange") or "okx").lower()
        if ex not in EXCHANGES:
            return {"ok": False, "error": f"不支持的交易所: {ex}"}
        b = dict(self._keys.get(ex) or {})
        if api_key:
            b["api_key"] = api_key.strip()
        if api_secret:
            b["api_secret"] = api_secret.strip()
        if passphrase:
            b["passphrase"] = passphrase.strip()
        self._keys[ex] = b
        self._keys["exchange"] = ex
        self.cfg.exchange = ex
        self._save_keys()
        self.save()
        return self.keys_public()

    def keys_public(self) -> dict:
        ex = (self.cfg.exchange or "okx").lower()
        b = dict(self._keys.get(ex) or {})
        ak = (b.get("api_key") or "").strip()
        masked = ""
        if ak:
            masked = "****" if len(ak) <= 8 else f"{ak[:4]}****{ak[-4:]}"
        return {
            "exchange": ex,
            "exchanges": list(EXCHANGES),
            "configured": bool(ak and b.get("api_secret") and b.get("passphrase")),
            "key_hint": masked,
            "has_secret": bool(b.get("api_secret")),
            "has_passphrase": bool(b.get("passphrase")),
            "paper": self.cfg.paper,
        }

    async def ping(self) -> dict:
        """连通性 + 密钥有效性自检（用本页独立凭据，与首页账户隔离）。"""
        c = self.current_creds()
        if not c.configured:
            return {"ok": False, "error": "未配置形态页 API 密钥"}
        try:
            with creds.use(c):
                r = await trade.ping(sim=self.cfg.paper)
            return r
        except Exception as e:
            return {"ok": False, "error": f"连通性检查失败: {e}"}

    async def test_order(self, symbol: str) -> dict:
        """手动挂一笔测试单，验证本页密钥 / 杠杆 / 下单链路是否通。

        挂在盘口 -3%（LimitPriceRatio 上限 5%），正常不成交，可撤单。
        不进入持仓状态机 —— 只验证链路，不参与止盈止损。
        """
        c = self.current_creds()
        if not c.configured:
            return {"ok": False, "error": "未配置形态页 API 密钥"}
        sym = _okx_symbol(symbol) or (symbol or "")
        if not sym:
            return {"ok": False, "error": "未指定测试品种"}
        price = await self._price(sym)
        if not price:
            return {"ok": False, "error": f"{sym} 暂无最新价"}
        paper = self.cfg.paper
        # 杠杆是品种级字段（存在 SymbolTradeConfig 上），全局 PatternConfig 没有 leverage，
        # 必须从品种配置取，不能用 self.cfg.leverage；未加入列表的品种默认 3 与 add_symbol 一致。
        sc = self.symbols.get(sym)
        lev = int(sc.leverage or 3) if sc else 3
        try:
            with creds.use(c):
                if self.cfg.category != "SPOT":
                    await trade.set_leverage(sym, lev,
                                             self.cfg.margin_mode, sim=paper)
                px = price * 0.97
                r = await trade.place_order(
                    sym, "buy", px,
                    margin_usdt=10.0,
                    leverage=lev,
                    category=self.cfg.category,
                    mgn_mode=self.cfg.margin_mode,
                    client_oid=f"ptest{int(time.time())}",
                    sim=paper,
                    ref_price=price,
                )
            r["note"] = "形态页测试单挂在盘口 -3%，正常不成交，可撤单；不进入持仓管理"
            if r.get("ok"):
                self.orders.append({**r, "kind": "test", "tf": "test",
                                    "sig_type": "buy", "sym": sym})
                self.orders = self.orders[-300:]
            return r
        except Exception as e:
            logger.exception(f"[形态测试单] {sym} 下单异常")
            return {"ok": False, "error": f"测试单失败: {e}"}

    def current_creds(self) -> creds.Creds:
        ex = (self.cfg.exchange or "okx").lower()
        b = dict(self._keys.get(ex) or {})
        return creds.Creds(
            exchange=ex,
            api_key=(b.get("api_key") or "").strip(),
            api_secret=(b.get("api_secret") or "").strip(),
            passphrase=(b.get("passphrase") or "").strip(),
            paper=self.cfg.paper,
            label="pattern",
        )

    @property
    def rules(self):
        """全局默认档出场规则。
        exit_mode=single → 原版单档 ExitRules（TP1 平一部分 + 保本，剩余靠跟踪/反向信号平）；
        multi（默认）    → 三挡 EnhancedExitRules（三档止盈 + TP1 保本 + 跟随 ST）。"""
        c = self.cfg
        if c.exit_mode == "single":
            return ExitRules(
                tp1_pct=c.tp1_pct, tp1_ratio=c.tp1_ratio,
                sl_mode=c.sl_mode, sl_pct=c.sl_pct,
                move_sl_to_entry=c.move_sl_to_entry,
                trail_with_st=c.trail_with_st,
                reverse_close=c.reverse_close,
            )
        return EnhancedExitRules(
            tp1_pct=c.tp1_pct, tp1_ratio=c.tp1_ratio,
            tp2_pct=c.tp2_pct, tp2_ratio=c.tp2_ratio,
            tp3_pct=c.tp3_pct, tp3_ratio=c.tp3_ratio, tp3_mode=c.tp3_mode,
            sl_mode=c.sl_mode,
            sl_pct=c.sl_pct,
            move_sl_to_entry=c.move_sl_to_entry,
            trail_with_st=c.trail_with_st,
            reverse_close=c.reverse_close,
        )

    def rules_for_symbol(self, symbol: str):
        """该品种出场规则：品种独立覆盖优先，未设置则回落全局默认档。

        exit_mode:
          single → 原版单档 ExitRules（只有 TP1 一档 + 保本；剩余仓位由
                   跟踪止损 / 同周期反向信号平掉，没有 TP2/TP3）
          multi  → 三挡 EnhancedExitRules。其中 tp3_pct=0 为「反向信号平仓」：
                   check_enhanced 首行即 return None，所有价格止盈止损失效，
                   由 executor 在同周期反向信号时全平剩余。

        两者都会被 executor._exit_action / 回测引擎按 isinstance 正确分派。
        """
        sc = self.symbols.get(symbol)
        c = self.cfg

        def _v(sym_v, def_v):
            return sym_v if sym_v is not None else def_v

        if _v(sc.exit_mode if sc else None, c.exit_mode) == "single":
            return ExitRules(
                tp1_pct=_v(sc.tp1_pct if sc else None, c.tp1_pct),
                tp1_ratio=_v(sc.tp1_ratio if sc else None, c.tp1_ratio),
                sl_mode=_v(sc.sl_mode if sc else None, c.sl_mode),
                sl_pct=_v(sc.sl_pct if sc else None, c.sl_pct),
                move_sl_to_entry=_v(sc.move_sl_to_entry if sc else None, c.move_sl_to_entry),
                trail_with_st=_v(sc.trail_with_st if sc else None, c.trail_with_st),
                reverse_close=_v(sc.reverse_close if sc else None, c.reverse_close),
            )

        return EnhancedExitRules(
            tp1_pct=_v(sc.tp1_pct if sc else None, c.tp1_pct),
            tp1_ratio=_v(sc.tp1_ratio if sc else None, c.tp1_ratio),
            tp2_pct=_v(sc.tp2_pct if sc else None, c.tp2_pct),
            tp2_ratio=_v(sc.tp2_ratio if sc else None, c.tp2_ratio),
            tp3_pct=_v(sc.tp3_pct if sc else None, c.tp3_pct),
            tp3_ratio=_v(sc.tp3_ratio if sc else None, c.tp3_ratio),
            tp3_mode=_v(sc.tp3_mode if sc else None, c.tp3_mode),
            sl_mode=_v(sc.sl_mode if sc else None, c.sl_mode),
            sl_pct=_v(sc.sl_pct if sc else None, c.sl_pct),
            move_sl_to_entry=_v(sc.move_sl_to_entry if sc else None, c.move_sl_to_entry),
            trail_with_st=_v(sc.trail_with_st if sc else None, c.trail_with_st),
            reverse_close=_v(sc.reverse_close if sc else None, c.reverse_close),
        )

    async def close_symbol(self, symbol: str, reason: str = "手动平仓") -> dict:
        """页面手动平仓。请求来自别的 Task，必须显式包成本页凭据再下单。"""
        sym = _okx_symbol(symbol)
        st = self.stores.get(sym)
        if not st or not st.position:
            return {"ok": False, "error": "无持仓"}
        ex = self.executors.get(sym)
        if ex is None:
            return {"ok": False, "error": "执行器未初始化"}
        px = await self._price(sym)
        with creds.use(self.current_creds()):
            result = await ex.close_manual(reason, px)
        self.save()
        return result

    # ── 后台循环 ──────────────────────────────────────────────
    async def run(self):
        """常驻任务。开头绑一次凭据，本 Task 的每次下单都用它，与首页互不影响。"""
        creds.bind(self.current_creds())
        self._running = True
        logger.info("[形态下单] 后台循环已启动（paper=%s，品种 %d 个）",
                    self.cfg.paper, len(self.symbols))
        # 启动接管：重建交易所已有持仓的本地状态机（避免重启后幽灵仓）
        try:
            await self._adopt_existing_positions()
        except Exception as e:
            logger.error(f"[形态接管] 启动接管异常: {e}")
        while self._running:
            started = time.monotonic()
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[形态下单] 轮询异常: {e}")
            await asyncio.sleep(max(0, max(5, self.cfg.poll_sec) - (time.monotonic() - started)))

    def stop(self):
        self._running = False

    async def _adopt_existing_positions(self):
        """启动接管：交易所有真实持仓但本地状态机为空时，重建持仓接管管理。

        避免重启后交易所旧仓变幽灵仓（无止损/止盈）。逻辑复用首页的
        adopt_exchange_position，形态识别页与首页各自独立凭据/状态，互不干扰。
        仅实盘（非 paper）执行——模拟盘无持久交易所持仓，无需接管。
        """
        if self.cfg.paper:
            return
        c = self.current_creds()
        if not c.configured:
            return
        from adopt import adopt_exchange_position
        for sym, st in list(self.stores.items()):
            ex = self.executors.get(sym)
            if not ex or not st:
                continue
            if st.position and st.position.qty > 0:
                continue  # 本地已有持仓，无需接管
            try:
                with creds.use(c):
                    # 清掉交易所残留挂单，避免事后成交成没人管的仓
                    try:
                        await trade.cancel_pending(sym, self.cfg.category, sim=self.cfg.paper)
                    except Exception as e:
                        logger.warning(f"[形态接管] 清理挂单失败 [{sym}]: {e}")
                    posr = await trade.get_positions(sym, self.cfg.category, sim=self.cfg.paper)
                if not isinstance(posr, dict) or not posr.get("ok"):
                    continue
                for row in (posr.get("data") or []):
                    try:
                        await adopt_exchange_position(self.proxy, ex, st, row)
                    except Exception as e:
                        logger.warning(f"[形态接管] 接管失败 [{sym}]: {e}")
            except Exception as e:
                logger.warning(f"[形态接管] 查询失败 [{sym}]: {e}")

    async def _tick(self):
        if not self.cfg.enabled:
            return
        c = self.current_creds()
        creds.bind(c)  # 配置可能被改过，每次轮询刷新一次
        if not c.configured:
            return
        slots = asyncio.Semaphore(SYMBOL_POLL_CONCURRENCY)

        async def poll(sym, sc):
            async with slots:
                if not self.cfg.enabled or not sc.enabled or self.symbols.get(sym) is not sc:
                    return
                try:
                    await self._tick_symbol(sym, sc)
                except Exception as e:
                    logger.error(f"[形态下单] {sym} 处理失败: {e}")

        await asyncio.gather(*(poll(sym, sc) for sym, sc in self.symbols.items() if sc.enabled))

    async def _reconcile_position(self, sym: str) -> bool:
        """本地有仓时与交易所真实持仓对账 —— 用户可能已手动平仓。

        返回 True  = 本地持仓仍有效（交易所真有仓 / 查不清 / 还没到对账间隔）→ 按有仓处理
        返回 False = 交易所已无此仓，本地持仓已作废 → 调用方应正常评估新信号

        按 position_recheck_sec 节流，不是每轮都打 API。
        """
        ex = self.executors.get(sym)
        if ex is None or self.cfg.paper:
            return True
        now = time.time()
        if now - self._pos_check.get(sym, 0.0) < self.cfg.position_recheck_sec:
            return True                      # 未到间隔：本轮仍按有仓处理，不打 API
        self._pos_check[sym] = now
        try:
            return await ex.reconcile_position()
        except Exception as e:
            logger.warning(f"[持仓对账失败] {sym} {e}")
            return True                      # 异常一律按有仓处理，避免误判后重复开仓

    def _flip_mode(self, sc) -> str:
        """该品种的翻转处理口径（品种字段优先，回落全局默认）。

        "reopen"     = 翻转当根平旧仓 + 条件满足即反手开新仓（线上现行语义）
        "close_only" = 盘中反向先平，原信号 K 收盘确认后再开
        """
        v = (getattr(sc, "flip_mode", None) or getattr(self.cfg, "flip_mode", None)
             or "reopen")
        v = str(v).strip().lower()
        return v if v in ("reopen", "close_only") else "reopen"

    async def _close_on_flip(self, sym: str, sc, pos, mode: str) -> bool:
        """按翻转模式平旧仓，保留原信号供收盘后确认入场。"""
        tf = pos.tf
        key = (sym, tf)
        store, executor = self.stores[sym], self.executors[sym]
        if mode == "close_only":
            sig = await self._latest_signal(sym, tf, sc, position=pos)
        else:
            sig = await self._latest_signal(sym, tf, sc, confirmed=True)
        if store.position is not pos or self.symbols.get(sym) is not sc:
            return True
        if not sig or not should_close_on_reverse(pos, sig):
            return False
        if sig["ts"] <= self._last_flip.get(key, 0):
            return False
        # entry_ts 是下单时刻，信号时间是 K 线起点，开仓所在 K 也可能反向。
        if sig["ts"] + TF_SEC[tf] * 1000 <= (pos.entry_ts or 0):
            return False
        if not self.cfg.enabled or not sc.enabled:
            return True
        result = await executor.close_manual(
            f"{tf} ST 反向平仓", sig["price"], expected_position=pos,
        )
        if result.get("ok") and store.position is None:
            self._pending_flip[sym] = {**sig, "mode": mode}
        return True

    async def _confirmed_flip(self, sym, sc, pending):
        """返回待确认的已收盘翻转。缺数据时保留等待，信号撤回时消耗该根。"""
        tf, ts = pending["tf"], pending["ts"]
        end = ts + TF_SEC[tf] * 1000
        now = time.time() * 1000
        if now < end:
            return None
        key = (sym, tf)
        max_age = self.cfg.signal_max_age_sec
        if max_age and max_age > 0 and now > end + max_age * 1000:
            self._last_flip[key] = ts
            self._pending_flip.pop(sym, None)
            return None
        bars = await self._kline(sym, tf, 500)
        closed = [bar for bar in bars if bar["ts"] <= ts]
        if len(closed) < 50 or closed[-1]["ts"] != ts or not closed[-1].get("confirm", True):
            return None
        sig = self._signal_from_bars(sym, tf, sc, closed)
        if not sig or sig["ts"] != ts or sig["type"] != pending["type"]:
            self._last_flip[key] = ts
            self._pending_flip.pop(sym, None)
            return None
        real = await trade.get_positions(sym, self.cfg.category, sim=self.cfg.paper)
        if not real.get("ok") or not isinstance(real.get("data"), list):
            return None
        instrument = trade.to_swap(sym) if self.cfg.category == "SWAP" else trade.to_spot(sym)
        if self.executors[sym]._exchange_qty(real["data"], instrument) > 0:
            return None
        self._pending_flip.pop(sym, None)
        return sig

    async def _tick_symbol(self, sym: str, sc: SymbolTradeConfig):
        store, ex = self.stores[sym], self.executors[sym]
        price = await self._price(sym)
        if price:
            store.ticker.last = price
        # 1) 有持仓：先和交易所对账真实持仓。
        #    用户手动平仓后本地还挂着仓，或本地留着幽灵仓（开仓没真成交），
        #    这两种情况交易所都已无仓，清掉本地状态后本轮继续往下走信号判定，
        #    不再让"本地假持仓"一直挡住新信号（SKHYNIX 曾被这样挡了 33 小时）。
        if store.position and await self._reconcile_position(sym):
            mode = self._flip_mode(sc)
            if mode == "reopen" and price:
                await ex.on_price(price)
            pos = store.position
            if pos:
                closing = await self._close_on_flip(sym, sc, pos, mode)
                if not closing and mode == "close_only":
                    if price:
                        await ex.on_price(price)
                    return
                if store.position or (closing and sym not in self._pending_flip):
                    return
        pending = self._pending_flip.get(sym)
        if pending and (self._flip_mode(sc) != pending["mode"] or pending["tf"] not in sc.allow_tfs):
            self._last_flip[sym, pending["tf"]] = pending["ts"]
            self._pending_flip.pop(sym)
            return
        # 等待期间只有原周期的同一根 K 能触发反向入场。
        for tf in ([pending["tf"]] if pending else sc.allow_tfs):
            if pending:
                sig = await self._confirmed_flip(sym, sc, pending)
            else:
                sig = await self._latest_signal(sym, tf, sc)
            if not sig:
                continue
            # 收盘确认：只有信号所在那根 K 已收盘才认。
            # 未收盘 K 的 ST 会随实时价重绘（盘中假翻转，事后可能消失），
            # 与回测"用收盘数据确认 flip"的口径不一致，故等收盘后再下单。
            if self.cfg.confirm_close and \
                    time.time() * 1000 < sig["ts"] + TF_SEC.get(tf, 3600) * 1000:
                continue
            key = (sym, tf)
            if sig["ts"] <= self._last_flip.get(key, 0):
                continue
            # 信号过期护栏：翻转那根 K 收盘太久就作废，只记不补。
            # 幽灵持仓/掉线期间 _last_flip 长时间不更新（持仓非空时本函数在上面就
            # return 了，根本不看新信号），等幽灵清掉后，这根几十小时前的旧翻转会被
            # 当成"新信号"成交 —— 2026-10-06 SKHYNIX 就是这样在 08:49 补了一笔
            # 10-05 12:00 的旧信号。这里拦掉并标记为已处理，避免每轮重复判定。
            max_age = self.cfg.signal_max_age_sec
            if max_age and max_age > 0 and \
                    time.time() * 1000 - sig["ts"] > (TF_SEC.get(tf, 3600) + max_age) * 1000:
                self._last_flip[key] = sig["ts"]
                if sig.get("er20") is not None:
                    self._last_er20[key] = sig["er20"]
                logger.info(
                    f"[过期信号] {sym} {tf} {sig['type']} 信号 K 已收盘 "
                    f"{(time.time() * 1000 - sig['ts']) / 3600000:.1f}h > 上限，不补单")
                continue
            if not pending and self._last_flip.get(key) is None:
                self._last_flip[key] = sig["ts"]   # 首次仅记录，不给历史信号补单
                if sig.get("er20") is not None:
                    self._last_er20[key] = sig["er20"]
                continue
            prev_er = self._last_er20.get(key)
            self._last_flip[key] = sig["ts"]
            if sig.get("er20") is not None:
                self._last_er20[key] = sig["er20"]
            if self.cfg.cooldown_sec > 0:
                last = self._last_order_at.get(key, 0)
                if time.time() - last < self.cfg.cooldown_sec:
                    continue
            # 3) 过滤器：ATR ratio + ATR14/ATR50、ER20 双区间闸门 + ER方向过滤（品种独立开关）
            if not await self._allow_by_range(sym, sc, sig):
                continue
            if not await self._allow_by_atr_ratio(sym, sc, sig):
                continue
            if not await self._allow_by_atr_pctile(sym, sc, sig):
                continue
            if not self._allow_by_er_dir(sc, sig, prev_er):
                continue
            if (store.position or self.symbols.get(sym) is not sc
                    or not sc.enabled or not self.cfg.enabled):
                return
            self._last_order_at[key] = time.time()
            await ex.on_signal(sig, {"trade": True, "profile": "normal"})
            if store.position:
                return

    # ── 数据 ──────────────────────────────────────────────────
    async def _kline(self, sym: str, tf: str, limit: int = 500) -> list[dict]:
        kl = await asyncio.to_thread(history.fetch_candles, tf, limit, sym)
        return [{"ts": c.ts, "o": c.o, "h": c.h, "l": c.l, "c": c.c, "vol": c.vol,
                 "confirm": c.confirm} for c in (kl or [])]

    async def _price(self, sym: str) -> float:
        try:
            kl = await self._kline(sym, "1m", 2)
            return float(kl[-1]["c"]) if kl else 0.0
        except Exception as e:
            logger.warning(f"[形态下单] {sym} 取价失败: {e}")
            return 0.0

    async def _latest_signal(self, sym: str, tf: str, sc: "SymbolTradeConfig | None" = None,
                             *, position=None, confirmed: bool = False) -> dict | None:
        try:
            cs = await self._kline(sym, tf, 500)
            if position is not None:
                # 跨收盘轮询时，新 K 的临时翻转可能遮住上一根已确认的反向信号。
                sig = self._signal_from_bars(sym, tf, sc, cs)
                if not sig or should_close_on_reverse(position, sig):
                    return sig
                if sig["ts"] + TF_SEC[tf] * 1000 <= time.time() * 1000:
                    return None
            if confirmed or self.cfg.confirm_close or self._flip_mode(sc) == "close_only":
                cutoff = time.time() * 1000 - TF_SEC[tf] * 1000
                cs = [bar for bar in cs if bar["ts"] <= cutoff and bar.get("confirm", True)]
            return self._signal_from_bars(sym, tf, sc, cs)
        except Exception as e:
            logger.warning(f"[形态下单] {sym} {tf} 信号计算失败: {e}")
            return None

    def _signal_from_bars(self, sym, tf, sc, cs):
        if len(cs) < 50:
            return None
        periods, multiplier = st_params_for(sc)
        st = super_trend(
            [c["o"] for c in cs], [c["h"] for c in cs],
            [c["l"] for c in cs], [c["c"] for c in cs],
            periods=periods, multiplier=multiplier, change_atr=True,
        )
        flips = st.get("flips") or []
        if not flips:
            return None
        f = flips[-1]
        i = f["i"]
        if i >= len(cs):
            return None
        c = cs[i]
        typ = f["type"]
        return {
            "symbol": sym, "tf": tf, "type": typ, "ts": c["ts"],
            "price": c["c"],
            "line": (st["up_plot"][i] if typ == "buy" else st["dn_plot"][i]),
            "er20": efficiency_ratio(cs[:i + 1], ER20_WINDOW),
        }

    async def _allow_by_range(self, sym: str, sc: "SymbolTradeConfig", sig: dict) -> bool:
        """True=放行。ATR14/ATR50（可两段）+ ER20 区间闸门（品种独立，默认关）。

        开启后，当前 ATR14/ATR50 必须落在第一段或第二段（第二段可单独开关），
        且 ER20 落在配置闭区间内才下单；否则拦截（仅提醒不下单）。
        数字均可在面板手填。

        计算取信号所在周期 K 线，窗口末尾即最新/信号根。
        取数失败 / 数据不足 / 指标算不出 → 一律放行（不因缺数据误杀）。
        """
        if not getattr(sc, "range_gate", False):
            return True
        tf = sig.get("tf") or "1h"
        try:
            cs = await self._kline(sym, tf, 500)
        except Exception as e:
            logger.warning("[形态下单] %s 区间闸门取K线失败，放行: %s", sym, e)
            return True
        if len(cs) < 60:
            return True
        try:
            atr_r = atr_ratio_14_50(cs)
            er20 = efficiency_ratio(cs, ER20_WINDOW)
        except Exception as e:
            logger.warning("[形态下单] %s 区间闸门指标计算失败，放行: %s", sym, e)
            return True
        if atr_r is None or er20 is None:
            return True

        a_min = _cfg_float(getattr(sc, "atr_ratio_min", None), DEF_ATR_RATIO_MIN)
        a_max = _cfg_float(getattr(sc, "atr_ratio_max", None), DEF_ATR_RATIO_MAX)
        a2_en = bool(getattr(sc, "atr_ratio2_enabled", False))
        a2_min = _cfg_float(getattr(sc, "atr_ratio2_min", None), DEF_ATR2_RATIO_MIN)
        a2_max = _cfg_float(getattr(sc, "atr_ratio2_max", None), DEF_ATR2_RATIO_MAX)
        e_min = _cfg_float(getattr(sc, "er20_min", None), DEF_ER20_MIN)
        e_max = _cfg_float(getattr(sc, "er20_max", None), DEF_ER20_MAX)
        if a_min > a_max:
            a_min, a_max = a_max, a_min
        if a2_min > a2_max:
            a2_min, a2_max = a2_max, a2_min
        if e_min > e_max:
            e_min, e_max = e_max, e_min

        atr_ok = (a_min <= atr_r <= a_max) or (a2_en and a2_min <= atr_r <= a2_max)
        if not (atr_ok and e_min <= er20 <= e_max):
            logger.info(
                "[形态下单] %s %s 区间闸门拦截: ATR14/50=%.3f 段1[%.3f,%.3f] "
                "段2(开=%s)[%.3f,%.3f] ER20=%.3f 区间[%.3f,%.3f]",
                sym, tf, atr_r, a_min, a_max, a2_en, a2_min, a2_max, er20, e_min, e_max)
            return False
        return True

    async def _allow_by_atr_ratio(self, sym: str, sc: "SymbolTradeConfig", sig: dict) -> bool:
        """True=放行。ATR ratio 下限过滤（品种独立，默认关）。

        规则：当前 ATR(ST周期) >= threshold × 过去 atr_ratio_window 根 ATR 均值。
        过滤的是「波动收缩期的 SuperTrend 假翻转」；数据不足一律放行。
        """
        if not getattr(sc, "atr_ratio_enabled", False):
            return True
        tf = sig.get("tf") or "1h"
        periods, _ = st_params_for(sc)
        window = _cfg_int(getattr(sc, "atr_ratio_window", None), DEF_ATR_RATIO_WINDOW)
        threshold = _cfg_float(getattr(sc, "atr_ratio_threshold", None),
                               DEF_ATR_RATIO_THRESHOLD)
        try:
            cs = await self._kline(sym, tf, max(500, window + periods + 50))
            ratio = atr_ratio_cur_avg(cs, periods=periods, window=window)
        except Exception as e:
            logger.warning("[形态下单] %s ATR ratio 取数/计算失败，放行: %s", sym, e)
            return True
        if ratio is None:
            return True
        if ratio < threshold:
            logger.info("[形态下单] %s %s ATR ratio 拦截: %.3f < %.3f (period=%d window=%d)",
                        sym, tf, ratio, threshold, periods, window)
            return False
        return True

    async def _allow_by_atr_pctile(self, sym: str, sc: "SymbolTradeConfig", sig: dict) -> bool:
        """True=放行。波动高潮闸门（品种独立，默认关）。

        规则（F2/F3 研究结论）：翻转根 ATR(ST周期) 在含自身的前 window 根 ATR 中的
        分位 >= atr_pctile_max → 拦截（高潮反转陷阱：抛物线末端翻转后大概率均值回归）。
        低分位翻转（压缩突破起点）不拦。数据不足 / 计算失败一律放行。
        """
        if not getattr(sc, "atr_pctile_gate", False):
            return True
        tf = sig.get("tf") or "1h"
        periods, _ = st_params_for(sc)
        window = _cfg_int(getattr(sc, "atr_pctile_window", None), DEF_ATR_PCTILE_WINDOW)
        pmax = _cfg_float(getattr(sc, "atr_pctile_max", None), DEF_ATR_PCTILE_MAX)
        try:
            cs = await self._kline(sym, tf, periods + window + 60)
            pct = atr_percentile_at(cs, periods=periods, window=window,
                                    upto_ts=sig.get("ts"))
        except Exception as e:
            logger.warning("[形态下单] %s 波动高潮闸门取数/计算失败，放行: %s", sym, e)
            return True
        if pct is None:
            return True
        if pct >= pmax:
            logger.info("[形态下单] %s %s 波动高潮拦截: ATR分位=%.2f >= %.2f "
                        "(period=%d window=%d)", sym, tf, pct, pmax, periods, window)
            return False
        return True

    def _allow_by_er_dir(self, sc: "SymbolTradeConfig", sig: dict, prev_er) -> bool:
        """True=放行。ER方向过滤（品种独立）：none / rise / fall。

        rise=当前ER20>上一笔；fall=当前ER20<上一笔；none=不过滤。
        上一笔取的是「信号」而非「成交」，与回测口径一致；无上一笔 / 指标缺失 → 放行。
        """
        mode = str(getattr(sc, "er_dir_filter", "none") or "none").strip().lower()
        if mode in ("上升", "rise", "up"):
            mode = "rise"
        elif mode in ("下降", "fall", "down"):
            mode = "fall"
        else:
            mode = "none"
        if mode == "none":
            return True
        cur = sig.get("er20")
        if cur is None or prev_er is None:
            return True
        ok = (cur > prev_er) if mode == "rise" else (cur < prev_er)
        if ok:
            return True
        logger.info(
            "[形态下单] %s %s ER方向过滤拦截(%s): 当前ER20=%.3f 上一笔=%.3f",
            sig.get("symbol") or "?", sig.get("tf") or "?", mode, cur, prev_er)
        return False

def pattern_score_detail(closes, highs, lows, opens, vols, h4_closes=None, h4_highs=None,
                          h4_lows=None, sd=1, break_price=None) -> dict:
    """形态识别页综合评分明细，规则见 趋势形态识别.md（评分规则 2026-09 修订版，5 维度）。

    返回 dict：m1=4H趋势环境(≤30), m2=突破爆发力(≤25), m3=动量量能(≤25),
               m4=空间(≤20), pen=反转风险扣分(≤−30),
               total=m1+m2+m3+m4+pen（区间 [−30, 100]）。
    模块规则与 pattern_score 完全一致，此处额外返回各分项以便逐笔审计。
    """
    if len(closes) < 30:
        return {"m1": 0.0, "m2": 0.0, "m3": 0.0, "m4": 0.0, "pen": 0.0, "total": 0.0}
    atr = ta_atr(highs, lows, closes, 14)
    atr_v = atr[-1] or 0.0
    if atr_v <= 0:
        return {"m1": 0.0, "m2": 0.0, "m3": 0.0, "m4": 0.0, "pen": 0.0, "total": 0.0}

    N = 20
    win_h = highs[-N - 1:-1]          # 信号根前 N=20 根箱体（不含突破根本身）
    win_l = lows[-N - 1:-1]
    if not win_h or not win_l:
        return {"m1": 0.0, "m2": 0.0, "m3": 0.0, "m4": 0.0, "pen": 0.0, "total": 0.0}
    rng_h, rng_l = max(win_h), min(win_l)
    rng = rng_h - rng_l
    c = closes[-1]
    o = opens[-1]
    v = vols[-1] if vols else 0.0
    pos = (c - rng_l) / rng if rng > 0 else 0.5

    # ── 维度一：4H 趋势环境（30）──
    # 30：1H ST 与 4H ST 同向 且 价在 4H EMA20 同侧
    # 15：同向但价在 4H EMA20 异侧（回调突破）
    #  0：1H ST 与 4H ST 逆势（逆大势，归零）
    m1 = 0.0
    if h4_closes and len(h4_closes) >= 5:
        st4 = super_trend(h4_closes, h4_highs, h4_lows, h4_closes,
                          periods=ST_PERIODS, multiplier=ST_MULTIPLIER, change_atr=True)
        t4 = st4.get("trend") or []
        if t4:
            sd4 = 1 if t4[-1] > 0 else -1
            ema20_4h = ta_ema(h4_closes, 20)[-1] or 0.0
            if sd == sd4:
                same_side = (c > ema20_4h) if sd > 0 else (c < ema20_4h)
                m1 = 30.0 if same_side else 15.0
            else:
                m1 = 0.0
        else:
            m1 = 15.0
    else:
        m1 = 15.0   # 4H 数据不足，无法确认环境，给中性分

    # ── 维度二：突破爆发力与穿透（25）──
    # 25（绝对脱离）：突破箱体 且 实体幅度 ≥ 0.8×ATR
    # 15（温和脱离）：突破箱体 但实体幅度较小
    #  5（箱体边缘）：未完全突破但处箱体前 20% 区域（edge>0.8）
    #  0（箱体中轴）：0.3 ≤ Pos ≤ 0.7
    body = abs(c - o)
    body_atr = body / atr_v if atr_v > 0 else 0.0
    if sd > 0:
        breakout = c > rng_h
        edge = pos
    else:
        breakout = c < rng_l
        edge = 1 - pos
    if breakout:
        m2 = 25.0 if body_atr >= 0.8 else 15.0
    elif edge > 0.8:
        m2 = 5.0
    else:
        m2 = 0.0

    # ── 维度三：短线动量与量能（25）──
    # 方向对齐的「顺势动量」（严禁 abs 方向中性，否则会把下跌途中接飞刀误判为多头动量）：
    #   buy : Mom12_Signed = (C−C12)/C×100%； ≥+1.2%→15； +0.5%≤·<+1.2%→8； <+0.5%→0
    #   sell: Mom12_Signed ≤−1.2%→15； −1.2%<·≤−0.5%→8； >−0.5%→0
    # 强爆发豁免（顺向）：buy Mom12_Signed≥+2.0% 或 sell≤−2.0% → 本项直接满分 25
    # 量能配合（独立，与方向无关）：突破K成交量 Vol ≥ 1.3×MA(Vol,20) → +10
    mom12_signed = ((c - closes[-13]) / closes[-13] * 100.0
                    if len(closes) >= 14 and closes[-13] else 0.0)
    if sd > 0:
        exempt = mom12_signed >= 2.0
        m31 = 15.0 if mom12_signed >= 1.2 else (8.0 if mom12_signed >= 0.5 else 0.0)
    else:
        exempt = mom12_signed <= -2.0
        m31 = 15.0 if mom12_signed <= -1.2 else (8.0 if mom12_signed <= -0.5 else 0.0)
    if exempt:
        m3 = 25.0
    else:
        vol_ma20 = ta_sma(vols, 20)[-1] if vols else 0.0
        m32 = 10.0 if (vol_ma20 > 0 and v >= vol_ma20 * 1.3) else 0.0
        m3 = min(25.0, m31 + m32)

    # ── 维度四：盈亏比与空间（20）──
    # 20：距前方 24H 强阻力/支撑 > 2.5×ATR
    # 10：1.0 ~ 2.5×ATR
    #  0：< 1.0×ATR（空间极小）
    # 前方强阻力/支撑取最近摆动高低点（最近 48 根≈2 日, k=5；24H 近似）
    PN = min(len(highs), 48)
    ph_sub = highs[-PN:]
    pl_sub = lows[-PN:]
    phs = [ph_sub[i] for i in range(5, len(ph_sub) - 5)
           if ph_sub[i] == max(ph_sub[i - 5:i + 6])]
    pls = [pl_sub[i] for i in range(5, len(pl_sub) - 5)
           if pl_sub[i] == min(pl_sub[i - 5:i + 6])]
    if sd > 0:
        above = [p for p in phs if p > c]           # 上方最近压力位
        space_atr = (min(above) - c) / atr_v if above else 99.0
    else:
        below = [p for p in pls if p < c]           # 下方最近支撑
        space_atr = (c - max(below)) / atr_v if below else 99.0
    if space_atr > 2.5:
        m4 = 20.0
    elif space_atr >= 1.0:
        m4 = 10.0
    else:
        m4 = 0.0

    # ── 维度五：反转与追高风险扣分（≤−30）──
    # −15（追高/杀跌）：|Close − EMA20| > 2.0×ATR（严重偏离结构，开在极端位）
    # −15（缩量伪突破）：Vol < 0.7×MA(Vol,20)（无量拉升/砸盘）
    pen = 0.0
    ema20_1h = ta_ema(closes, 20)[-1] or 0.0
    if ema20_1h and abs(c - ema20_1h) > 2.0 * atr_v:
        pen -= 15
    vol_ma20 = ta_sma(vols, 20)[-1] if vols else 0.0
    if vol_ma20 > 0 and v < vol_ma20 * 0.7:
        pen -= 15
    pen = max(-30.0, pen)

    total = m1 + m2 + m3 + m4 + pen
    total = max(-30.0, min(100.0, total))
    return {"m1": round(m1, 1), "m2": round(m2, 1), "m3": round(m3, 1),
            "m4": round(m4, 1), "pen": round(pen, 1), "total": round(total, 1)}


def pattern_score(closes, highs, lows, opens, vols, h4_closes=None, h4_highs=None,
                 h4_lows=None, sd=1, break_price=None) -> float:
    """形态识别页综合评分（区间 [−30, 100]），规则见 趋势形态识别.md（评分规则 2026-09 修订版）。

    Score = 4H趋势环境(≤30) + 突破爆发力(≤25) + 动量量能(≤25) + 空间(≤20) − 反转风险(≤−30)
      维度一 4H趋势环境(30)：1H ST 与 4H ST 同向 且 价在 4H EMA20 同侧→30；
                            同向异侧(回调突破)→15；逆势→0
      维度二 突破爆发力(25)：突破箱体(Cross>RangeHigh/Low)且实体≥0.8ATR→25；温和突破→15；
                            edge>0.8(箱体前20%)→5；中轴(0.3≤Pos≤0.7)→0
      维度三 动量量能(25)：buy Mom12_Signed≥+1.2%→15，+0.5%≤·<+1.2%→8，<+0.5%→0（sell 对称取负）；
                             Vol≥1.3×MA20(带量)→10；buy Mom12_Signed≥+2.0%(或sell≤−2.0%)触发【强爆发豁免】直接 25
      维度四 空间(20)：前方摆动高低点距离 >2.5ATR→20；1.0~2.5ATR→10；<1.0ATR→0
      维度五 反转风险(≤−30)：|C−EMA20|>2.0ATR(追高/杀跌) −15；Vol<0.7×MA20(缩量) −15
    逐笔模块明细见 pattern_score_detail（返回 m1/m2/m3/m4/pen/total 字典）。
    """
    return pattern_score_detail(closes, highs, lows, opens, vols, h4_closes, h4_highs,
                                 h4_lows, sd, break_price)["total"]


# 全局单例
trader = PatternTrader()
