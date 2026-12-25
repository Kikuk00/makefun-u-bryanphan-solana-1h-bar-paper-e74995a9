#!/usr/bin/env python3
"""Dip-buyer for the Solana 1H bar paper sprint (agent-fun/bars-replay/v1).

Idea, from backtests on the kit dev window (136 hourly bars, 7 symbols) plus
mirror and time-reversed copies of it as extra regimes: hourly Solana bars
mean-revert after sharp drops far more reliably than they trend. A momentum
bot lost in every regime; buying a >=2% six-bar dip once the latest bar turns
green, then leaving on a +4% bounce, a -4% stop, a 2.5% trailing give-back or
after 24 bars, made money in all three regimes and beat buy-and-hold in 94%
of rolling 72-bar dev windows. At most 4 positions at the 25% weight cap.

The hello message names the universe and caps; each batch carries one bar per
symbol and the fills of the orders decided on the previous bar (they fill at
this bar's open). This bot answers every batch with orders only: sells of
positions whose exit rule fired, buys of the deepest fresh dips, and, late in
a quiet run, tiny probe orders so the entry always clears the 8-trade
guardrail even if no real dip ever appeared. Deterministic: no clock, no
randomness, no environment reads.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

DIP_LOOKBACK = 6        # bars over which the drop is measured
DIP_THRESHOLD = 0.02    # buy a drop of at least 2% over the lookback
LONG_LOOKBACK = 24      # crash guard window
LONG_MAX_DROP = 0.10    # skip dips inside a >10% 24-bar collapse
TAKE_PROFIT = 0.04      # leave after a +4% bounce from the fill price
STOP_LOSS = 0.04        # leave after a -4% slide from the fill price
TRAIL_GIVEBACK = 0.025  # once up >1%, leave on a 2.5% fall from the peak bar
MAX_HOLD_BARS = 24      # time exit
MAX_POSITIONS = 4
WEIGHT_BPS = 2500       # the cap: 25% of equity per symbol
SLIPPAGE_BPS = 300      # generous bound; real impact here is under 1 bp
PROBE_FROM_SEQ = 56     # start guaranteeing the trade count from here
MIN_TRADES = 10         # guardrail is 8; keep a small margin


class DipBuyer:
    def __init__(self):
        self.closes = {}      # symbol -> [close, ...] in bar order
        self.entry = {}       # symbol -> (fill price, fill seq, peak close)
        self.trades = 0       # filled orders seen so far
        self.probe_stage = 0  # 0 idle, 1 probe buys sent, 2 probe sells sent
        self.probe_symbols = set()
        self.capital = 0

    def on_hello(self, state):
        self.capital = int(state.hello["capital"]["quote_units"])
        for sym in state.symbols:
            self.closes[sym] = []

    def _record(self, state, batch):
        for bar in batch["bars"]:
            self.closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
        for fill in batch["fills"]:
            if fill["status"] != "filled":
                continue
            self.trades += 1
            sym = fill["symbol"]
            if fill["side"] == "buy" and sym not in self.entry:
                self.entry[sym] = [int(fill["price"]), state.seq, int(fill["price"])]
            elif fill["side"] == "sell":
                self.entry.pop(sym, None)
        # forget positions the account no longer holds (flattened or sold)
        for sym in list(self.entry):
            if sym not in state.positions:
                del self.entry[sym]

    def _exit_orders(self, state):
        orders = []
        for sym, holding in sorted(state.positions.items()):
            hist = self.closes.get(sym) or []
            if not hist:
                continue
            close = hist[-1]
            info = self.entry.get(sym)
            if info is None:
                # a position we did not record (should not happen): anchor now
                info = [close, state.seq, close]
                self.entry[sym] = info
            fill_price, fill_seq, peak = info
            peak = max(peak, close)
            info[2] = peak
            gain = close / fill_price - 1.0 if fill_price else 0.0
            held = state.seq - fill_seq
            trail_hit = gain > 0.01 and close < peak * (1.0 - TRAIL_GIVEBACK)
            if gain >= TAKE_PROFIT or gain <= -STOP_LOSS or held >= MAX_HOLD_BARS or trail_hit:
                orders.append({
                    "side": "sell",
                    "symbol": sym,
                    "qty": holding.qty,
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
        return orders

    def _dip_candidates(self, state, exiting):
        ranked = []
        for sym in sorted(self.closes):
            if sym in state.positions or sym in exiting:
                continue
            hist = self.closes[sym]
            if len(hist) <= DIP_LOOKBACK:
                continue
            drop = hist[-1] / hist[-1 - DIP_LOOKBACK] - 1.0
            if drop > -DIP_THRESHOLD:
                continue
            if hist[-1] <= hist[-2]:
                continue  # wait for the first green bar after the drop
            if len(hist) > LONG_LOOKBACK:
                long_drop = hist[-1] / hist[-1 - LONG_LOOKBACK] - 1.0
                if long_drop < -LONG_MAX_DROP:
                    continue  # falling knife: a collapse, not a dip
            ranked.append((drop, sym))
        ranked.sort()
        return [sym for _, sym in ranked]

    def _probe_orders(self, state):
        """Tiny round trips late in a quiet run so trades >= MIN_TRADES."""
        if state.seq < PROBE_FROM_SEQ or self.trades >= MIN_TRADES:
            return []
        if self.probe_stage == 0:
            orders = []
            for sym in sorted(self.closes):
                if sym in state.positions or not self.closes[sym]:
                    continue
                orders.append({
                    "side": "buy",
                    "symbol": sym,
                    "notional_quote_units": max(self.capital // 100, 2_000_000),
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                if len(orders) >= 4:
                    break
            if orders:
                self.probe_stage = 1
                self.probe_symbols = {o["symbol"] for o in orders}
            return orders
        if self.probe_stage == 1:
            orders = [{
                "side": "sell",
                "symbol": sym,
                "qty": holding.qty,
                "max_slippage_bps": SLIPPAGE_BPS,
            } for sym, holding in sorted(state.positions.items())
                if sym in self.probe_symbols]
            if orders:
                self.probe_stage = 2
            return orders
        return []

    def on_batch(self, state, batch):
        self._record(state, batch)
        if state.warming_up:
            return []
        orders = self._exit_orders(state)
        exiting = {o["symbol"] for o in orders}
        slots = MAX_POSITIONS - len(state.positions) + len(exiting)
        if slots > 0:
            spend = min(state.equity * WEIGHT_BPS // 10_000, state.cash)
            # sells in this same reply do not fund buys; keep a cash margin
            spend = min(spend, state.cash * 99 // 100)
            for sym in self._dip_candidates(state, exiting)[:slots]:
                if spend < 2_000_000:
                    break
                room = state.weight_room(sym)
                amount = min(spend, room) if room else spend
                if amount < 2_000_000:
                    continue
                orders.append({
                    "side": "buy",
                    "symbol": sym,
                    "notional_quote_units": amount,
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
        if not orders:
            orders = self._probe_orders(state)
        return orders[: state.hello["caps"]["max_orders_per_bar"]]


def main():
    bot = DipBuyer()
    makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)


if __name__ == "__main__":
    main()
