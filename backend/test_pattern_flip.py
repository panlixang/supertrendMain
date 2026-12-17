import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from creds import Creds
from pattern_trade import PatternTrader, SymbolTradeConfig
from position import Position


class PatternFlipTest(unittest.IsolatedAsyncioTestCase):
    symbol = "SNDK-USDT-SWAP"
    interval = 1_800_000
    start = 1_800_000_000_000

    def setUp(self):
        with patch.object(PatternTrader, "_load"):
            self.trader = PatternTrader()
        self.trader.cfg.enabled = True
        self.sc = SymbolTradeConfig(symbol=self.symbol, enabled=True, allow_tfs=["30m"],
                                    flip_mode="close_only", st_periods=10, st_multiplier=3)
        self.trader.symbols[self.symbol] = self.sc
        self.trader._sync()
        self.store = self.trader.stores[self.symbol]
        self.ex = self.trader.executors[self.symbol]
        self.store.position = Position(self.symbol, "long", "30m", 100, 1, 1, 97, 1,
                                       self.start + 1000)
        self.bars = [self.bar(i, 100) for i in range(-60, 0)] + [self.bar(0, 90, False)]
        self.trader._price = AsyncMock(return_value=90)
        self.trader._kline = AsyncMock(return_value=self.bars)
        self.ex.on_signal = AsyncMock()
        self.ex.on_price = AsyncMock()
        self.ex.close_manual = AsyncMock(side_effect=self.close)
        positions = patch("pattern_trade.trade.get_positions", new_callable=AsyncMock)
        self.positions = positions.start()
        self.addCleanup(positions.stop)
        self.positions.return_value = {"ok": True, "data": []}

    def bar(self, index, price, confirmed=True):
        return dict(ts=self.start + index * self.interval, o=price, h=price+1, l=price-1,
                    c=price, vol=1, confirm=confirmed)

    async def tick(self, seconds):
        with patch("pattern_trade.time.time", return_value=self.start / 1000 + seconds):
            await self.trader._tick_symbol(self.symbol, self.sc)

    async def close(self, reason, price, *, expected_position):
        self.assertIs(self.store.position, expected_position)
        self.store.position = None
        return {"ok": True}

    async def test_same_bar_confirmation_once(self):
        await self.tick(60)
        await self.tick(120)
        self.ex.close_manual.assert_awaited_once()
        self.ex.on_signal.assert_not_awaited()
        await self.tick(1801)
        self.ex.on_signal.assert_not_awaited()
        self.bars[-1] = self.bar(0, 89)
        self.bars.append(self.bar(1, 110, False))
        await self.tick(1802)
        await self.tick(1820)
        self.ex.on_signal.assert_awaited_once()
        sig = self.ex.on_signal.await_args.args[0]
        self.assertEqual((sig["ts"], sig["type"], sig["price"]), (self.start, "sell", 89))

    async def test_repaint_leaves_account_flat(self):
        await self.tick(60)
        self.bars[-1] = self.bar(0, 100)
        await self.tick(1801)
        self.assertIsNone(self.store.position)
        self.assertNotIn(self.symbol, self.trader._pending_flip)
        self.ex.on_signal.assert_not_awaited()

    async def test_poll_crossing_close_uses_confirmed_signal(self):
        self.bars[-1]["confirm"] = True
        self.bars.append(self.bar(1, 110, False))
        await self.tick(1802)
        self.ex.close_manual.assert_awaited_once()
        self.assertEqual(self.ex.on_signal.await_args.args[0]["type"], "sell")

    async def test_short_to_long_requires_flat_exchange(self):
        self.store.position.side = "short"
        self.bars[-2:] = [self.bar(-1, 90), self.bar(0, 110, False)]
        await self.tick(30)
        self.bars[-1]["confirm"] = True
        self.positions.side_effect = [
            {"ok": False}, {"ok": True, "data": [{"instId": self.symbol, "pos": "-1"}]},
            {"ok": True, "data": []},
        ]
        await self.tick(1801)
        await self.tick(1821)
        self.ex.on_signal.assert_not_awaited()
        await self.tick(1841)
        self.assertEqual(self.ex.on_signal.await_args.args[0]["type"], "buy")

    async def test_partial_close_and_entry_filter(self):
        self.ex.close_manual.side_effect = None
        self.ex.close_manual.return_value = {"ok": False}
        await self.tick(30)
        self.assertNotIn(self.symbol, self.trader._pending_flip)
        self.ex.close_manual.side_effect = self.close
        await self.tick(60)
        self.bars[-1]["confirm"] = True
        self.trader._allow_by_range = AsyncMock(return_value=False)
        await self.tick(1801)
        await self.tick(1821)
        self.trader._allow_by_range.assert_awaited_once()
        self.ex.on_signal.assert_not_awaited()

    async def test_stop_does_not_skip_next_signal(self):
        self.store.position = None
        self.trader._last_flip[self.symbol, "30m"] = self.start - self.interval
        await self.tick(60)
        self.ex.on_signal.assert_not_awaited()
        self.bars[-1]["confirm"] = True
        await self.tick(1801)
        self.ex.on_signal.assert_awaited_once()

    async def test_reopen_waits_for_close_and_flat_position(self):
        self.sc.flip_mode = "reopen"
        self.trader.cfg.confirm_close = False
        await self.tick(60)
        self.ex.close_manual.assert_not_awaited()
        self.bars[-1]["confirm"] = True
        self.bars.append(self.bar(1, 110, False))
        self.positions.side_effect = [
            {"ok": True, "data": [{"instId": self.symbol, "pos": "1"}]},
            {"ok": True, "data": []},
        ]
        await self.tick(1801)
        self.ex.close_manual.assert_awaited_once()
        self.ex.on_signal.assert_not_awaited()
        await self.tick(1820)
        await self.tick(1840)
        self.ex.on_signal.assert_awaited_once()
        self.assertEqual(self.ex.on_signal.await_args.args[0]["type"], "sell")

    async def test_fifteen_symbols_can_submit_orders_on_the_same_bar(self):
        symbols = [f"MOCK{i}-USDT-SWAP" for i in range(15)]
        self.trader.symbols = {
            sym: SymbolTradeConfig(symbol=sym, enabled=True, exit_mode="single",
                                   allow_tfs=["30m"])
            for sym in symbols
        }
        self.trader._sync()
        self.trader.current_creds = lambda: Creds(api_key="test", api_secret="test",
                                                  passphrase="test")
        self.bars[-1]["confirm"] = True
        for sym in symbols:
            self.trader._last_flip[sym, "30m"] = self.start - self.interval
            ex = self.trader.executors[sym]
            ex._ensure_leverage = AsyncMock()
            ex._record = AsyncMock(side_effect=lambda result, extra: result)
            ex._push_position = AsyncMock()
            ex._verify_open_fill = AsyncMock()

        active = peak = 0
        order_ids = set()

        async def place_order(symbol, side, price, *, client_oid, **kwargs):
            nonlocal active, peak
            self.assertNotIn(client_oid, order_ids)
            self.assertLessEqual(len(client_oid), 32)
            order_ids.add(client_oid)
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            active -= 1
            return {"ok": True, "symbol": symbol, "qty": 1, "price": price,
                    "ts": self.start + self.interval}

        with patch("pattern_trade.time.time", return_value=(self.start+self.interval)/1000+1), \
             patch("pattern_trade.trade.cancel_pending", new=AsyncMock(return_value={})), \
             patch("pattern_trade.trade.place_order", side_effect=place_order):
            await self.trader._tick()
            await self.trader._tick()
        self.assertEqual(len(order_ids), 15)
        self.assertEqual(peak, 4)
        self.assertTrue(all(self.trader.stores[sym].position for sym in symbols))
